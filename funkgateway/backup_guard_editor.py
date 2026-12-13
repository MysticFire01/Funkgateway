"""Validated hardware-free editing of restored settings."""

import json

from pathlib import Path
from types import MappingProxyType

from .config_backup import BackupError, MAX_FILE_SIZE
from .backup_startup_guard import (
    _require_lock,
    startup_guard_active,
)
from .backup_journal import read_journal
from .backup_transaction import _atomic_replace
from .backup_guard_dialog import read_review_configuration


class GuardEditorError(BackupError):
    """Unsafe or invalid configuration edit."""


CHOICE_FIELDS = MappingProxyType({
    "operating_mode": (
        "pc",
        "gateway",
        "radio_parrot",
        "voip_parrot",
    ),
    "ptt_method": (
        "Testmodus",
        "Serieller COM-Port",
        "CM108/CM119 GPIO",
        "Linux GPIO",
    ),
    "com_line": (
        "RTS",
        "DTR",
    ),
})


INTEGER_FIELDS = MappingProxyType({
    "gpio_line": (0, 255),
    "lead": (0, 3000),
    "tot": (10, 3600),
})


TEXT_FIELDS = frozenset({
    "com_port",
    "cm_dev",
    "gpio_chip",
    "rx_source",
    "target_sink",
    "pc_parrot_input",
    "pc_parrot_output",
    "voip_parrot_input",
    "pc_hw_port",
    "rx_hw_port",
})


BOOLEAN_FIELDS = frozenset({
    "invert",
    "pc_hw_port_enable",
    "pc_hw_port_restore",
    "pc_hw_port_watchdog",
    "rx_hw_port_enable",
    "rx_hw_port_restore",
    "rx_hw_port_watchdog",
    "voip_parrot_enabled",
    "voip_parrot_auto_route",
    "voip_parrot_expert_source",
    "parrot_enabled",
    "parrot_beacon_enabled",
    "update_check_start",
    "update_auto_install",
})


EDITABLE_FIELDS = frozenset(
    set(CHOICE_FIELDS)
    | set(INTEGER_FIELDS)
    | TEXT_FIELDS
    | BOOLEAN_FIELDS
)


def validate_setting(name, value):
    """Validate one explicitly permitted setting."""

    if name not in EDITABLE_FIELDS:
        raise GuardEditorError(
            "Dieses Konfigurationsfeld darf nicht "
            "im Sicherheitsmodus bearbeitet werden."
        )

    if name in CHOICE_FIELDS:
        if (
            not isinstance(value, str)
            or value not in CHOICE_FIELDS[name]
        ):
            raise GuardEditorError(
                "Ungueltige Auswahl."
            )

    elif name in INTEGER_FIELDS:
        minimum, maximum = INTEGER_FIELDS[name]

        if (
            type(value) is not int
            or not minimum <= value <= maximum
        ):
            raise GuardEditorError(
                "Wert ausserhalb des erlaubten Bereichs."
            )

    elif name in BOOLEAN_FIELDS:
        if type(value) is not bool:
            raise GuardEditorError(
                "Ungueltiger Schalterwert."
            )

    elif name in TEXT_FIELDS:
        if (
            not isinstance(value, str)
            or len(value) > 1024
            or any(
                not char.isprintable()
                for char in value
            )
        ):
            raise GuardEditorError(
                "Ungueltige Geraete- oder Portbezeichnung."
            )

    return value


def editable_settings(configuration):
    """Return only permitted, existing configuration fields."""

    if not isinstance(configuration, dict):
        raise GuardEditorError(
            "Ungueltige Konfiguration."
        )

    return {
        name: configuration[name]
        for name in sorted(EDITABLE_FIELDS)
        if name in configuration
    }


def apply_setting_changes(configuration, changes):
    """Apply validated changes without touching other settings."""

    if not isinstance(configuration, dict):
        raise GuardEditorError(
            "Ungueltige Konfiguration."
        )

    if not isinstance(changes, dict):
        raise GuardEditorError(
            "Ungueltige Einstellungsdaten."
        )

    result = dict(configuration)

    for name, value in changes.items():
        validate_setting(name, value)

        result[name] = value

    return result


def save_guarded_settings(
    target,
    lock,
    changes,
    *,
    confirmed=False,
):
    """Persist approved edits while keeping the startup guard."""

    root = _require_lock(target, lock)

    if confirmed is not True:
        raise GuardEditorError(
            "Speichern nicht bestaetigt."
        )

    if not startup_guard_active(root):
        raise GuardEditorError(
            "Keine aktive Startsicherung vorhanden."
        )

    if read_journal(root) is not None:
        raise GuardEditorError(
            "Wiederherstellung noch nicht abgeschlossen."
        )

    original = read_review_configuration(root)

    updated = apply_setting_changes(
        original,
        changes,
    )

    if updated == original:
        return {
            "status": "unchanged",
            "changed_fields": 0,
        }

    try:
        payload = json.dumps(
            updated,
            ensure_ascii=False,
            indent=2,
            allow_nan=False,
        ).encode("utf-8")

    except (
        ValueError,
        TypeError,
        UnicodeError,
        RecursionError,
    ):
        raise GuardEditorError(
            "Konfiguration konnte nicht sicher "
            "gespeichert werden."
        ) from None

    if len(payload) > MAX_FILE_SIZE:
        raise GuardEditorError(
            "Konfiguration zu gross."
        )

    try:
        _atomic_replace(
            root / "config.json",
            payload,
        )

        persisted = read_review_configuration(root)

        if persisted != updated:
            raise GuardEditorError(
                "Gespeicherte Einstellungen stimmen nicht."
            )

    except Exception:
        raise GuardEditorError(
            "Speicherung konnte nicht sicher "
            "bestaetigt werden. "
            "Startsicherung bleibt aktiv."
        ) from None

    return {
        "status": "saved",
        "changed_fields": sum(
            name not in original
            or original[name] != value
            for name, value in changes.items()
        ),
    }
