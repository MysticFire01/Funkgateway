"""Collect explicitly supported portable configuration assets."""

import hashlib
import json
import re

from pathlib import Path

from .config_backup import (
    BackupError,
    MAX_FILE_SIZE,
    MAX_TOTAL_SIZE,
    MAX_FILE_COUNT,
    _read_regular_file,
)


AUDIO_FIELDS = (
    "voip_roger_wav",
    "roger_wav",
    "id_file",
    "dtmf_auth_success_wav",
    "dtmf_auth_required_wav",
    "dtmf_auth_failed_wav",
    "dtmf_ack_parrot_wav",
    "dtmf_ack_voip_wav",
    "dtmf_ack_default_wav",
    "protect_mute_wav",
    "protect_room_wav",
    "protect_restore_wav",
    "return_lost_wav",
    "parrot_beacon_file",
)

IMAGE_FIELDS = ("banner_path",)

ASSET_FIELDS = {
    **{key: (".wav",) for key in AUDIO_FIELDS},
    **{
        key: (".png", ".jpg", ".jpeg", ".webp", ".bmp")
        for key in IMAGE_FIELDS
    },
}


def is_asset_name(name):
    """Accept only flat, content-addressed asset names."""

    if not isinstance(name, str):
        return False

    return re.fullmatch(
        r"assets/[a-f0-9]{64}[.](wav|png|jpg|jpeg|webp|bmp)",
        name,
    ) is not None


def collect_assets(config_files):
    """Return unique assets, configuration references and warnings."""

    assets = {}
    references = {}
    warnings = []

    total = sum(len(data) for data in config_files.values())

    if total > MAX_TOTAL_SIZE:
        raise BackupError("Maximale Sicherungsgroesse ueberschritten.")

    for config_name, raw in sorted(config_files.items()):

        if not (
            config_name == "config.json"
            or config_name.startswith("profiles/")
        ):
            continue

        try:
            config = json.loads(raw.decode("utf-8"))

            if not isinstance(config, dict):
                raise ValueError()

        except (UnicodeError, ValueError, RecursionError):
            raise BackupError(
                "Ungueltige Konfiguration fuer Dateisicherung."
            ) from None

        mapping = {}

        for field, suffixes in ASSET_FIELDS.items():

            value = config.get(field)

            if value is None or value == "":
                continue

            if not isinstance(value, str):
                warnings.append({
                    "config": config_name,
                    "field": field,
                    "reason": "invalid_reference",
                })
                continue

            value = value.strip()

            if not value:
                continue

            try:
                path = Path(value).expanduser()
            except (ValueError, RuntimeError, OSError):
                warnings.append({
                    "config": config_name,
                    "field": field,
                    "reason": "invalid_reference",
                })
                continue

            suffix = path.suffix.lower()

            if suffix not in suffixes:
                warnings.append({
                    "config": config_name,
                    "field": field,
                    "reason": "unsupported_type",
                })
                continue

            if not path.is_absolute():
                warnings.append({
                    "config": config_name,
                    "field": field,
                    "reason": "relative_path",
                })
                continue

            try:
                if path.is_symlink():
                    reason = "symlink"
                elif not path.exists():
                    reason = "missing"
                elif not path.is_file():
                    reason = "not_regular"
                else:
                    reason = None
            except (OSError, ValueError):
                reason = "invalid_reference"

            if reason:
                warnings.append({
                    "config": config_name,
                    "field": field,
                    "reason": reason,
                })
                continue

            data = _read_regular_file(
                path, MAX_FILE_SIZE
            )

            digest = hashlib.sha256(data).hexdigest()

            asset_name = "assets/" + digest + suffix

            if not is_asset_name(asset_name):
                raise BackupError(
                    "Ungueltiger interner Asset-Dateiname."
                )

            if asset_name not in assets:

                total += len(data)

                if total > MAX_TOTAL_SIZE:
                    raise BackupError(
                        "Maximale Sicherungsgroesse ueberschritten."
                    )

                if (
                    len(config_files) + len(assets) + 1
                    > MAX_FILE_COUNT
                ):
                    raise BackupError(
                        "Zu viele Sicherungsdateien."
                    )

                assets[asset_name] = data

            mapping[field] = asset_name

        if mapping:
            references[config_name] = mapping

    return assets, references, warnings
