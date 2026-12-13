"""Prepare portable configuration restoration without disk writes."""

import json

from pathlib import Path

from .config_backup import (
    ASSET_REFERENCE_FILE,
    BackupError,
    build_manifest,
    _validate_asset_inventory,
    _validate_config_content,
    _unique_json_object,
)


def prepare_restore_files(files, target_dir):
    """Validate and relocate archived configuration references."""

    target = Path(target_dir).expanduser()

    if not target.is_absolute():
        raise BackupError(
            "Wiederherstellungsziel muss absolut sein."
        )

    if ".." in target.parts:
        raise BackupError(
            "Unsicheres Wiederherstellungsziel."
        )

    from .backup_zello_credentials import (
        ZELLO_CREDENTIALS_FILE,
        validate_zello_archive,
    )

    build_manifest(
        files, "restore-validation",
        archive_only=True,
    )

    validate_zello_archive(files)

    files = {
        name: data
        for name, data in files.items()
        if name != ZELLO_CREDENTIALS_FILE
    }

    for name, data in files.items():
        _validate_config_content(name, data)

    _validate_asset_inventory(files)

    result = {
        name: data
        for name, data in files.items()
        if name != ASSET_REFERENCE_FILE
    }

    warnings = []

    if ASSET_REFERENCE_FILE not in files:
        return result, warnings

    metadata = json.loads(
        files[ASSET_REFERENCE_FILE].decode("utf-8"),
        object_pairs_hook=_unique_json_object,
    )

    warnings = [
        dict(item)
        for item in metadata["warnings"]
    ]

    for config_name, mapping in metadata["references"].items():

        config = json.loads(
            result[config_name].decode("utf-8"),
            object_pairs_hook=_unique_json_object,
        )

        for field, asset_name in mapping.items():
            config[field] = str(target / asset_name)

        result[config_name] = json.dumps(
            config,
            ensure_ascii=False,
            indent=2,
        ).encode("utf-8")

    build_manifest(result, "restore-validation")

    return result, warnings
