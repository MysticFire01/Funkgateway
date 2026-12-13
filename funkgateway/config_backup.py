"""Safe collection of FunkGateway configuration backup files."""

import os
import stat
import json
import hashlib

from pathlib import Path, PurePosixPath
from datetime import datetime, timezone


MANIFEST_VERSION = 1

MAX_FILE_SIZE = 32 * 1024 * 1024
MAX_TOTAL_SIZE = 60 * 1024 * 1024
MAX_FILE_COUNT = 1024

ROOT_FILES = (
    "config.json",
    "native-mumble.ini",
    "rufzeichen.wav",
)

MANAGED_DIRECTORIES = {
    "profiles": (".json",),
    "mumble_certificates": (
        ".cert.pem",
        ".key.pem",
    ),
}


class BackupError(ValueError):
    """Unsafe or invalid configuration backup data."""


def _validate_relative_name(name):
    if not isinstance(name, str) or not name:
        raise BackupError("Ungueltiger Dateiname.")

    if chr(92) in name or chr(0) in name:
        raise BackupError("Ungueltiger Dateipfad.")

    path = PurePosixPath(name)

    if (
        path.is_absolute()
        or any(
            part in ("", ".", "..")
            for part in name.split("/")
        )
    ):
        raise BackupError("Unsicherer relativer Dateipfad.")

    if any(ord(char) < 32 for char in name):
        raise BackupError("Ungueltige Steuerzeichen im Dateipfad.")

    return path


def _allowed_name(name):
    path = _validate_relative_name(name)
    parts = path.parts

    if len(parts) == 1:
        return name in ROOT_FILES or name == "asset-references.json"

    if len(parts) == 2 and parts[0] == "assets":
        from .backup_assets import is_asset_name
        return is_asset_name(name)

    if len(parts) != 2:
        return False

    directory, filename = parts

    if filename.startswith(".") or ".bak-" in filename:
        return False

    suffixes = MANAGED_DIRECTORIES.get(directory, ())

    return any(
        filename.endswith(suffix)
        and len(filename) > len(suffix)
        for suffix in suffixes
    )


def _read_regular_file(path, remaining):
    flags = (
        os.O_RDONLY
        | os.O_NOFOLLOW
        | os.O_NONBLOCK
    )

    try:
        fd = os.open(path, flags)

        with os.fdopen(fd, "rb") as stream:
            before = os.fstat(stream.fileno())

            if not stat.S_ISREG(before.st_mode):
                raise BackupError(
                    "Keine regulaere Sicherungsdatei."
                )

            limit = min(MAX_FILE_SIZE, remaining)

            if before.st_size > limit:
                raise BackupError(
                    "Maximale Sicherungsgroesse ueberschritten."
                )

            data = stream.read(limit + 1)

            if len(data) > limit:
                raise BackupError(
                    "Maximale Sicherungsgroesse ueberschritten."
                )

            after = os.fstat(stream.fileno())

            if (
                before.st_size != after.st_size
                or before.st_mtime_ns != after.st_mtime_ns
                or before.st_ctime_ns != after.st_ctime_ns
                or len(data) != after.st_size
            ):
                raise BackupError(
                    "Datei wurde waehrend der Sicherung veraendert."
                )

            return data

    except OSError as exc:
        raise BackupError(
            "Sicherungsdatei konnte nicht sicher gelesen werden."
        ) from exc


def collect_config_files(config_dir):
    """Collect only explicitly permitted configuration files."""

    root = Path(config_dir)

    if root.is_symlink() or not root.is_dir():
        raise BackupError(
            "Ungueltiges Konfigurationsverzeichnis."
        )

    candidates = []

    for name in ROOT_FILES:
        path = root / name

        if path.is_symlink():
            raise BackupError(
                "Symbolische Verknuepfung nicht erlaubt."
            )

        if path.exists():
            candidates.append((name, path))

    for directory in MANAGED_DIRECTORIES:
        folder = root / directory

        if folder.is_symlink():
            raise BackupError(
                "Symbolische Verknuepfung nicht erlaubt."
            )

        if not folder.exists():
            continue

        if not folder.is_dir():
            raise BackupError(
                "Ungueltiges Sicherungsverzeichnis."
            )

        for path in sorted(folder.iterdir()):
            name = directory + "/" + path.name

            if not _allowed_name(name):
                continue

            if path.is_symlink():
                raise BackupError(
                    "Symbolische Verknuepfung nicht erlaubt."
                )

            candidates.append((name, path))

            if len(candidates) > MAX_FILE_COUNT:
                raise BackupError(
                    "Zu viele Sicherungsdateien."
                )

    if len(candidates) > MAX_FILE_COUNT:
        raise BackupError("Zu viele Sicherungsdateien.")

    files = {}
    total = 0

    for name, path in sorted(candidates):
        if not _allowed_name(name):
            raise BackupError(
                "Nicht erlaubte Sicherungsdatei."
            )

        data = _read_regular_file(
            path, MAX_TOTAL_SIZE - total
        )

        if name == "config.json" or name.startswith("profiles/"):
            try:
                parsed = json.loads(data.decode("utf-8"))

                if not isinstance(parsed, dict):
                    raise ValueError()

            except (UnicodeError, ValueError, RecursionError):
                raise BackupError(
                    "Ungueltige JSON-Konfiguration."
                ) from None

        files[name] = data
        total += len(data)

    if "config.json" not in files:
        raise BackupError(
            "Hauptkonfiguration fehlt."
        )

    return files


def _allowed_archive_name(name):
    if name == "zello-credentials.json":
        return True

    return _allowed_name(name)


def build_manifest(
    files, application_version, *, archive_only=False
):
    """Build an inventory with sizes and SHA-256 checksums."""

    if "config.json" not in files:
        raise BackupError("Hauptkonfiguration fehlt.")

    if len(files) > MAX_FILE_COUNT:
        raise BackupError("Zu viele Sicherungsdateien.")

    entries = []
    total = 0

    allowed = (
        _allowed_archive_name
        if archive_only else _allowed_name
    )

    for name, data in sorted(files.items()):
        if not allowed(name):
            raise BackupError(
                "Nicht erlaubte Sicherungsdatei."
            )

        if not isinstance(data, bytes):
            raise BackupError(
                "Ungueltige Sicherungsdaten."
            )

        total += len(data)

        if (
            len(data) > MAX_FILE_SIZE
            or total > MAX_TOTAL_SIZE
        ):
            raise BackupError(
                "Maximale Sicherungsgroesse ueberschritten."
            )

        entries.append({
            "path": name,
            "size": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
        })

    return {
        "format": "FunkGateway",
        "manifest_version": MANIFEST_VERSION,
        "application_version": str(application_version),
        "created_at": datetime.now(
            timezone.utc
        ).isoformat(timespec="seconds"),
        "file_count": len(entries),
        "total_size": total,
        "files": entries,
    }


# Encrypted archive container.

import io
import zipfile

from .backup_crypto import (
    encrypt_backup,
    decrypt_backup,
    MAX_PAYLOAD_SIZE,
)


MANIFEST_NAME = "manifest.json"
MAX_MANIFEST_SIZE = 1024 * 1024


def _validate_config_content(name, data):
    if name == "config.json" or name.startswith("profiles/"):
        try:
            parsed = json.loads(data.decode("utf-8"))

            if not isinstance(parsed, dict):
                raise ValueError()

        except (UnicodeError, ValueError, RecursionError):
            raise BackupError(
                "Ungueltige JSON-Konfiguration."
            ) from None


def _unique_json_object(pairs):
    result = {}

    for key, value in pairs:
        if key in result:
            raise BackupError(
                "Doppelter JSON-Schluessel im Inhaltsverzeichnis."
            )

        result[key] = value

    return result


def pack_backup(files, application_version):
    """Build an uncompressed, bounded archive in memory."""

    manifest = build_manifest(
        files, application_version,
        archive_only=True,
    )

    from .backup_zello_credentials import validate_zello_archive

    validate_zello_archive(files)

    for name, data in files.items():
        _validate_config_content(name, data)

    _validate_asset_inventory(files)

    manifest_data = json.dumps(
        manifest,
        ensure_ascii=False,
        sort_keys=True,
        indent=2,
    ).encode("utf-8")

    if len(manifest_data) > MAX_MANIFEST_SIZE:
        raise BackupError("Inhaltsverzeichnis zu gross.")

    buffer = io.BytesIO()

    with zipfile.ZipFile(
        buffer,
        "w",
        compression=zipfile.ZIP_STORED,
        allowZip64=False,
    ) as archive:

        archive.writestr(
            MANIFEST_NAME, manifest_data
        )

        for name, data in sorted(files.items()):
            archive.writestr(name, data)

    payload = buffer.getvalue()

    if len(payload) > MAX_PAYLOAD_SIZE:
        raise BackupError("Sicherungsarchiv zu gross.")

    return payload


def unpack_backup(payload):
    """Validate all archive members without filesystem writes."""

    if (
        not isinstance(payload, bytes)
        or not payload
        or len(payload) > MAX_PAYLOAD_SIZE
    ):
        raise BackupError("Ungueltige Archivgroesse.")

    try:
        with zipfile.ZipFile(
            io.BytesIO(payload), "r"
        ) as archive:

            infos = archive.infolist()

            if not 2 <= len(infos) <= MAX_FILE_COUNT + 1:
                raise BackupError(
                    "Ungueltige Anzahl von Archiveintraegen."
                )

            names = set()
            total = 0

            for info in infos:
                name = info.filename

                if info.orig_filename != name:
                    raise BackupError(
                        "Ungueltiger Archivdateiname."
                    )

                if name in names:
                    raise BackupError(
                        "Doppelter Archiveintrag."
                    )

                names.add(name)

                if info.is_dir():
                    raise BackupError(
                        "Verzeichniseintraege nicht erlaubt."
                    )

                mode = info.external_attr >> 16
                kind = stat.S_IFMT(mode)

                if kind not in (0, stat.S_IFREG):
                    raise BackupError(
                        "Unsicherer Archivdateityp."
                    )

                if info.flag_bits & 1:
                    raise BackupError(
                        "Interne ZIP-Verschluesselung nicht erlaubt."
                    )

                if info.compress_type != zipfile.ZIP_STORED:
                    raise BackupError(
                        "Nicht erlaubte Archivkompression."
                    )

                if info.compress_size != info.file_size:
                    raise BackupError(
                        "Ungueltige Archivdateigroesse."
                    )

                if name == MANIFEST_NAME:
                    if info.file_size > MAX_MANIFEST_SIZE:
                        raise BackupError(
                            "Inhaltsverzeichnis zu gross."
                        )
                    continue

                if not _allowed_archive_name(name):
                    raise BackupError(
                        "Nicht erlaubte Archivdatei."
                    )

                if info.file_size > MAX_FILE_SIZE:
                    raise BackupError(
                        "Archivdatei zu gross."
                    )

                total += info.file_size

                if total > MAX_TOTAL_SIZE:
                    raise BackupError(
                        "Gesamtgroesse ueberschritten."
                    )

            if (
                MANIFEST_NAME not in names
                or "config.json" not in names
            ):
                raise BackupError(
                    "Verpflichtender Archiveintrag fehlt."
                )

            manifest = json.loads(
                archive.read(MANIFEST_NAME).decode("utf-8"),
                object_pairs_hook=_unique_json_object,
            )

            if not isinstance(manifest, dict):
                raise BackupError(
                    "Ungueltiges Inhaltsverzeichnis."
                )

            if (
                manifest.get("format") != "FunkGateway"
                or type(manifest.get("manifest_version")) is not int
                or manifest["manifest_version"] != MANIFEST_VERSION
            ):
                raise BackupError(
                    "Nicht unterstuetztes Inhaltsverzeichnis."
                )

            entries = manifest.get("files")

            if not isinstance(entries, list):
                raise BackupError(
                    "Ungueltige Dateiliste."
                )

            if (
                type(manifest.get("file_count")) is not int
                or manifest["file_count"] != len(entries)
                or len(entries) != len(names) - 1
            ):
                raise BackupError(
                    "Dateianzahl stimmt nicht ueberein."
                )

            if (
                type(manifest.get("total_size")) is not int
                or manifest["total_size"] != total
            ):
                raise BackupError(
                    "Gesamtgroesse stimmt nicht ueberein."
                )

            for field in (
                "application_version", "created_at"
            ):
                if (
                    not isinstance(manifest.get(field), str)
                    or not manifest[field]
                    or len(manifest[field]) > 128
                ):
                    raise BackupError(
                        "Ungueltige Sicherungsmetadaten."
                    )

            files = {}

            for entry in entries:
                if not isinstance(entry, dict):
                    raise BackupError(
                        "Ungueltiger Dateieintrag."
                    )

                name = entry.get("path")

                if not _allowed_archive_name(name):
                    raise BackupError(
                        "Nicht erlaubter Dateipfad."
                    )

                if name not in names or name in files:
                    raise BackupError(
                        "Dateiliste stimmt nicht ueberein."
                    )

                data = archive.read(name)

                if (
                    type(entry.get("size")) is not int
                    or entry["size"] != len(data)
                    or len(data) != archive.getinfo(name).file_size
                ):
                    raise BackupError(
                        "Dateigroesse stimmt nicht ueberein."
                    )

                if (
                    entry.get("sha256")
                    != hashlib.sha256(data).hexdigest()
                ):
                    raise BackupError(
                        "Dateipruefsumme stimmt nicht ueberein."
                    )

                _validate_config_content(name, data)

                files[name] = data

            if set(files) != names - {MANIFEST_NAME}:
                raise BackupError(
                    "Unvollstaendiges Inhaltsverzeichnis."
                )

            _validate_asset_inventory(files)

            from .backup_zello_credentials import validate_zello_archive

            validate_zello_archive(files)

            return manifest, files

    except BackupError:
        raise

    except (
        zipfile.BadZipFile,
        zipfile.LargeZipFile,
        UnicodeError,
        ValueError,
        RuntimeError,
        NotImplementedError,
        RecursionError,
        OSError,
        EOFError,
    ):
        raise BackupError(
            "Beschaedigtes oder ungueltiges Sicherungsarchiv."
        ) from None


def collect_backup_snapshot(
    config_dir,
    *,
    include_assets=True,
    mumble_settings=None,
    include_zello=False,
    zello_backend=None,
):
    """Capture backup contents before background encryption."""

    from types import MappingProxyType

    files = collect_config_files(config_dir)

    if mumble_settings is not None:
        from .backup_mumble_settings import export_mumble_settings
        files["native-mumble.ini"] = export_mumble_settings(
            mumble_settings
        )

    if include_assets:
        files = include_portable_assets(files)

    if type(include_zello) is not bool:
        raise BackupError(
            "Ungueltige Zello-Sicherungsoption."
        )

    if include_zello:
        from .backup_zello_credentials import (
            ZELLO_CREDENTIALS_FILE,
            ZelloCredentialError,
            zello_config_username,
            export_zello_credentials,
        )

        credentials = export_zello_credentials(
            include=True,
            expected_username=zello_config_username(
                files["config.json"]
            ),
            backend=zello_backend,
        )

        if credentials is None:
            raise ZelloCredentialError(
                "Keine gespeicherten Zello-Zugangsdaten vorhanden. "
                "Sicherung ohne Zello-Zugangsdaten moeglich."
            )

        files[ZELLO_CREDENTIALS_FILE] = credentials

    build_manifest(
        files,
        "snapshot-validation",
        archive_only=True,
    )

    return MappingProxyType(dict(files))


def encrypt_backup_snapshot(
    snapshot,
    password,
    application_version,
    *,
    report_callback=None,
):
    """Validate and encrypt an already captured snapshot."""

    files = dict(snapshot)

    build_manifest(
        files,
        application_version,
        archive_only=True,
    )

    from .backup_validation import validate_backup_contents

    warnings = validate_backup_contents(files)

    if ASSET_REFERENCE_FILE in files:
        metadata = json.loads(
            files[ASSET_REFERENCE_FILE].decode("utf-8")
        )

        warnings.extend(metadata["warnings"])

    if report_callback is not None:
        report_callback({
            "file_count": len(files),
            "total_size": sum(
                len(data) for data in files.values()
            ),
            "warnings": [
                dict(item) for item in warnings
            ],
            "has_zello_credentials": (
                "zello-credentials.json" in files
            ),
        })

    payload = pack_backup(
        files, application_version
    )

    return encrypt_backup(payload, password)


def create_backup(
    config_dir,
    password,
    application_version,
    *,
    include_assets=True,
    mumble_settings=None,
    include_zello=False,
    zello_backend=None,
    report_callback=None,
):
    """Collect and encrypt configuration backup contents."""

    snapshot = collect_backup_snapshot(
        config_dir,
        include_assets=include_assets,
        mumble_settings=mumble_settings,
        include_zello=include_zello,
        zello_backend=zello_backend,
    )

    return encrypt_backup_snapshot(
        snapshot,
        password,
        application_version,
        report_callback=report_callback,
    )


def open_backup(blob, password):
    """Authenticate and validate a backup without restoring files."""

    payload = decrypt_backup(blob, password)

    return unpack_backup(payload)


ASSET_REFERENCE_FILE = "asset-references.json"
ASSET_REFERENCE_VERSION = 1

ASSET_WARNING_REASONS = {
    "invalid_reference",
    "unsupported_type",
    "relative_path",
    "symlink",
    "missing",
    "not_regular",
}


def _validate_asset_inventory(files):
    """Validate all portable asset references and their contents."""

    from .backup_assets import ASSET_FIELDS, is_asset_name

    assets = {
        name for name in files
        if name.startswith("assets/")
    }

    if ASSET_REFERENCE_FILE not in files:
        if assets:
            raise BackupError("Asset-Zuordnung fehlt.")
        return

    raw = files[ASSET_REFERENCE_FILE]

    if len(raw) > MAX_MANIFEST_SIZE:
        raise BackupError("Asset-Zuordnung zu gross.")

    try:
        data = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=_unique_json_object,
        )
    except (UnicodeError, ValueError, RecursionError):
        raise BackupError(
            "Ungueltige Asset-Zuordnung."
        ) from None

    if not isinstance(data, dict):
        raise BackupError("Ungueltige Asset-Zuordnung.")

    if (
        type(data.get("version")) is not int
        or data["version"] != ASSET_REFERENCE_VERSION
    ):
        raise BackupError(
            "Unbekannte Asset-Zuordnungsversion."
        )

    references = data.get("references")
    warnings = data.get("warnings")

    if not isinstance(references, dict):
        raise BackupError("Ungueltige Asset-Referenzen.")

    if not isinstance(warnings, list):
        raise BackupError("Ungueltige Asset-Warnungen.")

    used = set()
    mapped_fields = set()
    warning_fields = set()

    config_names = {
        name for name in files
        if name == "config.json"
        or name.startswith("profiles/")
    }

    configs = {
        name: json.loads(
            files[name].decode("utf-8")
        )
        for name in config_names
    }

    for config_name, mapping in references.items():

        if config_name not in config_names:
            raise BackupError(
                "Asset-Zuordnung ohne Konfiguration."
            )

        if not isinstance(mapping, dict) or not mapping:
            raise BackupError(
                "Ungueltige Asset-Referenzliste."
            )

        config = configs[config_name]

        for field, asset_name in mapping.items():

            if field not in ASSET_FIELDS:
                raise BackupError(
                    "Nicht erlaubtes Asset-Konfigurationsfeld."
                )

            original_value = config.get(field)

            if (
                not isinstance(original_value, str)
                or not original_value.strip()
            ):
                raise BackupError(
                    "Asset-Referenz ohne urspruenglichen Dateipfad."
                )

            if (
                not is_asset_name(asset_name)
                or asset_name not in assets
            ):
                raise BackupError(
                    "Referenzierte Asset-Datei fehlt."
                )

            suffix = PurePosixPath(asset_name).suffix

            if suffix not in ASSET_FIELDS[field]:
                raise BackupError(
                    "Asset-Dateityp passt nicht zum Konfigurationsfeld."
                )

            used.add(asset_name)
            mapped_fields.add((config_name, field))

    for warning in warnings:

        if not isinstance(warning, dict):
            raise BackupError("Ungueltiger Asset-Warnhinweis.")

        config_name = warning.get("config")
        field = warning.get("field")
        reason = warning.get("reason")

        if not all(
            isinstance(value, str)
            for value in (config_name, field, reason)
        ):
            raise BackupError(
                "Ungueltiger Asset-Warnhinweis."
            )

        if (
            config_name not in config_names
            or field not in ASSET_FIELDS
            or reason not in ASSET_WARNING_REASONS
        ):
            raise BackupError(
                "Ungueltiger Asset-Warnhinweis."
            )

        pair = (config_name, field)

        if pair in mapped_fields or pair in warning_fields:
            raise BackupError(
                "Doppelte oder widerspruechliche Asset-Zuordnung."
            )

        warning_fields.add(pair)

    if used != assets:
        raise BackupError(
            "Nicht zugeordnete Asset-Dateien vorhanden."
        )

    for asset_name in assets:
        expected = PurePosixPath(asset_name).stem
        actual = hashlib.sha256(
            files[asset_name]
        ).hexdigest()

        if expected != actual:
            raise BackupError(
                "Asset-Dateiname entspricht nicht dem Dateiinhalt."
            )


def include_portable_assets(files):
    """Add portable assets without changing the original files."""

    from .backup_assets import collect_assets

    if (
        ASSET_REFERENCE_FILE in files
        or any(name.startswith("assets/") for name in files)
    ):
        raise BackupError(
            "Dateisammlung enthaelt bereits Asset-Daten."
        )

    assets, references, warnings = collect_assets(files)

    combined = dict(files)
    combined.update(assets)

    combined[ASSET_REFERENCE_FILE] = json.dumps(
        {
            "version": ASSET_REFERENCE_VERSION,
            "references": references,
            "warnings": warnings,
        },
        ensure_ascii=False,
        sort_keys=True,
        indent=2,
    ).encode("utf-8")

    build_manifest(combined, "validation")
    _validate_asset_inventory(combined)

    return combined
