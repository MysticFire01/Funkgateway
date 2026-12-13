"""Portable native Mumble settings for encrypted backups."""

import json
import tempfile

from pathlib import Path
from PySide6.QtCore import QSettings

from .config_backup import BackupError


MUMBLE_SETTINGS_FILE = "native-mumble.ini"
MAX_SETTINGS_SIZE = 1024 * 1024

SETTING_TYPES = {
    "host": str,
    "port": int,
    "nickname": str,
    "master_volume": int,
    "radio_favorites_seeded_v1": bool,
    "favorites": str,
    "user_volumes": str,
    "ptt_hotkey": str,
    "ptt_hotkey_scope": str,
    "certificate_id": str,
}


def _check_status(settings):
    if settings.status() != QSettings.Status.NoError:
        raise BackupError(
            "Mumble-Einstellungen konnten nicht verarbeitet werden."
        )


def _validate_values(values):
    if "port" in values:
        if not 1 <= values["port"] <= 65535:
            raise BackupError("Ungueltiger Mumble-Port.")

    if "master_volume" in values:
        if not 0 <= values["master_volume"] <= 200:
            raise BackupError("Ungueltige Mumble-Lautstaerke.")

    if "ptt_hotkey_scope" in values:
        if values["ptt_hotkey_scope"] not in ("local", "global"):
            raise BackupError("Ungueltiger PTT-Geltungsbereich.")

    if "certificate_id" in values:
        name = values["certificate_id"]

        if (
            "/" in name
            or chr(92) in name
            or name in (".", "..")
            or any(ord(char) < 32 for char in name)
        ):
            raise BackupError("Ungueltige Zertifikatsidentitaet.")

    for key, expected in (
        ("favorites", list),
        ("user_volumes", dict),
    ):
        if key not in values:
            continue

        try:
            parsed = json.loads(values[key])
        except (ValueError, RecursionError):
            raise BackupError(
                "Ungueltige Mumble-JSON-Einstellungen."
            ) from None

        if not isinstance(parsed, expected):
            raise BackupError(
                "Ungueltiger Mumble-Einstellungstyp."
            )

        if key == "favorites":
            if any(not isinstance(item, dict) for item in parsed):
                raise BackupError("Ungueltige Mumble-Favoriten.")

        if key == "user_volumes":
            for value in parsed.values():
                if (
                    type(value) is not int
                    or not 0 <= value <= 200
                ):
                    raise BackupError(
                        "Ungueltige Teilnehmerlautstaerke."
                    )


def _read_values(settings, *, strict=False):
    _check_status(settings)

    keys = set(settings.allKeys())

    if strict and keys - set(SETTING_TYPES):
        raise BackupError(
            "Unbekannte Mumble-Einstellung im Sicherungsarchiv."
        )

    values = {}

    for key, expected in SETTING_TYPES.items():
        if key not in keys:
            continue

        try:
            value = settings.value(key, type=expected)
        except (TypeError, ValueError, OverflowError):
            raise BackupError(
                "Ungueltiger Mumble-Einstellungswert."
            ) from None

        if type(value) is not expected:
            raise BackupError(
                "Ungueltiger Mumble-Einstellungstyp."
            )

        values[key] = value

    _check_status(settings)
    _validate_values(values)

    return values


def export_mumble_settings(settings):
    """Export the supported settings as a portable INI payload."""

    settings.sync()
    values = _read_values(settings)

    with tempfile.TemporaryDirectory(
        prefix="fgw-mumble-backup-"
    ) as temp:

        path = Path(temp) / MUMBLE_SETTINGS_FILE

        portable = QSettings(
            str(path),
            QSettings.Format.IniFormat,
        )

        for key, value in values.items():
            portable.setValue(key, value)

        portable.sync()
        _check_status(portable)

        del portable

        payload = path.read_bytes() if path.exists() else b""

        if len(payload) > MAX_SETTINGS_SIZE:
            raise BackupError(
                "Mumble-Einstellungen zu gross."
            )

        return payload


def read_mumble_settings(payload):
    """Validate portable settings without modifying live QSettings."""

    if (
        not isinstance(payload, bytes)
        or len(payload) > MAX_SETTINGS_SIZE
    ):
        raise BackupError(
            "Ungueltige Mumble-Einstellungsgroesse."
        )

    if not payload:
        return {}

    with tempfile.TemporaryDirectory(
        prefix="fgw-mumble-restore-"
    ) as temp:

        path = Path(temp) / MUMBLE_SETTINGS_FILE

        path.write_bytes(payload)
        path.chmod(0o600)

        portable = QSettings(
            str(path),
            QSettings.Format.IniFormat,
        )

        portable.sync()

        values = _read_values(portable, strict=True)

        del portable

        return values


# Migration to a unified, portable configuration location.

import os
import stat

from .backup_journal import _check_root
from .backup_storage import _sync_directory


def migrate_mumble_settings(
    config_dir,
    legacy_settings=None,
    *,
    custom=False,
):
    """Prepare portable Mumble settings without overwriting existing data.

    The caller must hold the exclusive configuration lock.
    Custom configurations never import system-wide user settings.
    """

    root = _check_root(config_dir)
    destination = root / MUMBLE_SETTINGS_FILE

    try:
        info = destination.lstat()

    except FileNotFoundError:
        info = None

    if info is not None:
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or info.st_nlink != 1
        ):
            raise BackupError(
                "Unsichere lokale Mumble-Einstellungsdatei."
            )

        return "existing"

    if custom:
        return "custom"

    if legacy_settings is None:
        legacy_settings = QSettings(
            "FunkGateway",
            "LinuxNativeMumble",
        )

    payload = export_mumble_settings(
        legacy_settings
    )

    # Validate the exported representation before publishing it.
    read_mumble_settings(payload)

    temporary = None

    try:
        fd, filename = tempfile.mkstemp(
            prefix=".fgmumble-migration-",
            suffix=".tmp",
            dir=root,
        )

        temporary = Path(filename)

        with os.fdopen(fd, "wb") as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())

        # Atomic publication without replacing existing settings.
        os.link(temporary, destination)

        temporary.unlink()
        temporary = None

        _sync_directory(root)

        return "migrated"

    except OSError as exc:
        raise BackupError(
            "Mumble-Einstellungen konnten nicht "
            "sicher migriert werden."
        ) from exc

    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
