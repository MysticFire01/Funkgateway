"""Bounded private IPC for prepared backup restoration."""

import base64
import binascii
import json
import struct

from pathlib import Path
from types import MappingProxyType

from .config_backup import (
    BackupError,
    build_manifest,
    _validate_config_content,
    _unique_json_object,
    ASSET_REFERENCE_FILE,
)

from .backup_coordinator import PreparedRestore
from .backup_validation import validate_backup_contents
from .backup_zello_credentials import validate_zello_archive


IPC_VERSION = 1
IPC_MAGIC = b"FGREST01"
MAX_MESSAGE_SIZE = 96 * 1024 * 1024

HEADER = struct.Struct("!8sQ")

OPTION_NAMES = {
    "confirmed",
    "acknowledge_warnings",
    "restore_zello",
    "overwrite_zello",
    "automatic_cleanup",
    "retention_count",
}


class RestoreIPCError(BackupError):
    """Invalid or incomplete private restore message."""


def _validate_options(options):
    if (
        not isinstance(options, dict)
        or set(options) != OPTION_NAMES
    ):
        raise RestoreIPCError(
            "Ungueltige Wiederherstellungsoptionen."
        )

    for name in OPTION_NAMES - {"retention_count"}:
        if type(options[name]) is not bool:
            raise RestoreIPCError(
                "Ungueltiger Optionstyp."
            )

    if options["confirmed"] is not True:
        raise RestoreIPCError(
            "Wiederherstellung nicht bestaetigt."
        )

    count = options["retention_count"]

    if type(count) is not int or not 1 <= count <= 100:
        raise RestoreIPCError(
            "Ungueltige Aufbewahrungsanzahl."
        )

    if (
        options["overwrite_zello"]
        and not options["restore_zello"]
    ):
        raise RestoreIPCError(
            "Ungueltige Zello-Optionen."
        )

    return dict(options)


def _encode_bytes(data):
    if not isinstance(data, bytes):
        raise RestoreIPCError(
            "Ungueltiger Dateiinhalt."
        )

    return base64.b64encode(data).decode("ascii")


def _decode_bytes(data):
    if not isinstance(data, str):
        raise RestoreIPCError(
            "Ungueltiger kodierter Dateiinhalt."
        )

    try:
        return base64.b64decode(
            data,
            validate=True,
        )

    except (ValueError, binascii.Error):
        raise RestoreIPCError(
            "Beschaedigte Datenkodierung."
        ) from None


def _validate_target(target):
    target = Path(target).expanduser()

    if (
        not target.is_absolute()
        or ".." in target.parts
        or target == Path("/")
        or target == Path.home()
    ):
        raise RestoreIPCError(
            "Ungueltiges Zielverzeichnis."
        )

    return target


def _validate_files(files, credentials):
    if ASSET_REFERENCE_FILE in files:
        raise RestoreIPCError(
            "Unvorbereitete Archivbestandteile."
        )

    build_manifest(files, "ipc-validation")

    for name, data in files.items():
        _validate_config_content(name, data)

        if name.startswith("assets/"):
            import hashlib

            if (
                PurePathName(name)
                != hashlib.sha256(data).hexdigest()
            ):
                raise RestoreIPCError(
                    "Asset-Pruefsumme stimmt nicht."
                )

    if credentials is not None:
        combined = dict(files)
        combined["zello-credentials.json"] = credentials

        build_manifest(
            combined,
            "ipc-validation",
            archive_only=True,
        )

        validate_zello_archive(combined)

    return validate_backup_contents(files)


def PurePathName(name):
    """Return the digest portion of an asset filename."""

    return Path(name).stem


def _validate_warnings(warnings):
    if (
        not isinstance(warnings, (list, tuple))
        or len(warnings) > 32768
    ):
        raise RestoreIPCError(
            "Ungueltige Sicherungshinweise."
        )

    result = []

    for warning in warnings:
        try:
            item = dict(warning)
        except (ValueError, TypeError):
            raise RestoreIPCError(
                "Ungueltiger Sicherungshinweis."
            ) from None

        if set(item) not in (
            {"category", "name", "reason"},
            {"config", "field", "reason"},
        ):
            raise RestoreIPCError(
                "Ungueltige Warnungsstruktur."
            )

        if any(
            not isinstance(value, str)
            or len(value) > 4096
            for value in item.values()
        ):
            raise RestoreIPCError(
                "Ungueltiger Warnungsinhalt."
            )

        result.append(item)

    return result


def encode_restore_request(prepared, options):
    """Encode an approved restore without writing temporary files."""

    if not isinstance(prepared, PreparedRestore):
        raise RestoreIPCError(
            "Keine vorbereitete Wiederherstellung."
        )

    options = _validate_options(options)
    target = _validate_target(prepared.target)
    warnings = _validate_warnings(prepared.warnings)

    if warnings and not options["acknowledge_warnings"]:
        raise RestoreIPCError(
            "Sicherungshinweise nicht bestaetigt."
        )

    credentials = (
        prepared.zello_credentials
        if options["restore_zello"]
        else None
    )

    if options["restore_zello"] and credentials is None:
        raise RestoreIPCError(
            "Keine Zello-Zugangsdaten vorhanden."
        )

    files = dict(prepared.files)

    build_manifest(files, "ipc-validation")

    if ASSET_REFERENCE_FILE in files:
        raise RestoreIPCError(
            "Unvorbereitete Archivbestandteile."
        )

    message = {
        "version": IPC_VERSION,
        "target": str(target),
        "application_version": prepared.application_version,
        "created_at": prepared.created_at,
        "warnings": warnings,
        "options": options,
        "files": {
            name: _encode_bytes(data)
            for name, data in files.items()
        },
        "zello_credentials": (
            _encode_bytes(credentials)
            if credentials is not None
            else None
        ),
    }

    payload = json.dumps(
        message,
        ensure_ascii=True,
        separators=(",", ":"),
    ).encode("utf-8")

    if not 1 <= len(payload) <= MAX_MESSAGE_SIZE:
        raise RestoreIPCError(
            "Wiederherstellungsnachricht zu gross."
        )

    return payload


def decode_restore_request(payload, expected_target):
    """Validate a request received through a private channel."""

    if (
        not isinstance(payload, bytes)
        or not 1 <= len(payload) <= MAX_MESSAGE_SIZE
    ):
        raise RestoreIPCError(
            "Ungueltige Nachrichtengroesse."
        )

    try:
        message = json.loads(
            payload.decode("utf-8"),
            object_pairs_hook=_unique_json_object,
        )

    except (
        ValueError,
        UnicodeError,
        RecursionError,
    ):
        raise RestoreIPCError(
            "Ungueltige Wiederherstellungsnachricht."
        ) from None

    if not isinstance(message, dict):
        raise RestoreIPCError(
            "Ungueltige Nachrichtenstruktur."
        )

    if set(message) != {
        "version",
        "target",
        "application_version",
        "created_at",
        "warnings",
        "options",
        "files",
        "zello_credentials",
    }:
        raise RestoreIPCError(
            "Ungueltige Nachrichtenfelder."
        )

    if (
        type(message["version"]) is not int
        or message["version"] != IPC_VERSION
    ):
        raise RestoreIPCError(
            "Unbekannte IPC-Version."
        )

    if not isinstance(message["target"], str):
        raise RestoreIPCError(
            "Ungueltiger Zielpfad."
        )

    target = _validate_target(message["target"])

    if target != _validate_target(expected_target):
        raise RestoreIPCError(
            "Wiederherstellungsziel stimmt nicht."
        )

    for name in ("application_version", "created_at"):
        value = message[name]

        if (
            not isinstance(value, str)
            or not 1 <= len(value) <= 128
        ):
            raise RestoreIPCError(
                "Ungueltige Archiv-Metadaten."
            )

    options = _validate_options(message["options"])
    warnings = _validate_warnings(message["warnings"])

    if warnings and not options["acknowledge_warnings"]:
        raise RestoreIPCError(
            "Sicherungshinweise nicht bestaetigt."
        )

    if not isinstance(message["files"], dict):
        raise RestoreIPCError(
            "Ungueltiger Dateibestand."
        )

    files = {
        name: _decode_bytes(data)
        for name, data in message["files"].items()
    }

    raw_credentials = message["zello_credentials"]

    credentials = (
        _decode_bytes(raw_credentials)
        if raw_credentials is not None
        else None
    )

    if (
        (credentials is not None)
        != options["restore_zello"]
    ):
        raise RestoreIPCError(
            "Widerspruechliche Zello-Optionen."
        )

    current_warnings = _validate_files(
        files,
        credentials,
    )

    if any(
        item not in warnings
        for item in current_warnings
    ):
        raise RestoreIPCError(
            "Neue Sicherungshinweise. "
            "Erneute Vorschau erforderlich."
        )

    prepared = PreparedRestore(
        target=target,
        application_version=message["application_version"],
        created_at=message["created_at"],
        file_count=len(files),
        total_size=sum(map(len, files.values())),
        warnings=tuple(
            MappingProxyType(item)
            for item in warnings
        ),
        has_mumble_settings=(
            "native-mumble.ini" in files
        ),
        files=MappingProxyType(files),
        zello_credentials=credentials,
    )

    return prepared, options


def _read_exact(stream, size):
    result = bytearray()

    while len(result) < size:
        chunk = stream.read(
            min(65536, size - len(result))
        )

        if not chunk:
            raise RestoreIPCError(
                "Unvollstaendige Prozessuebertragung."
            )

        result.extend(chunk)

    return bytes(result)


def _write_all(stream, data):
    remaining = memoryview(data)

    while remaining:
        written = stream.write(remaining)

        if not written:
            raise RestoreIPCError(
                "Prozessuebertragung fehlgeschlagen."
            )

        remaining = remaining[written:]


def write_restore_message(stream, payload):
    """Write one bounded, length-prefixed message."""

    if (
        not isinstance(payload, bytes)
        or not 1 <= len(payload) <= MAX_MESSAGE_SIZE
    ):
        raise RestoreIPCError(
            "Ungueltige Nachrichtengroesse."
        )

    _write_all(
        stream,
        HEADER.pack(IPC_MAGIC, len(payload)),
    )

    _write_all(stream, payload)
    stream.flush()


def read_restore_message(stream):
    """Read exactly one framed restore message."""

    magic, size = HEADER.unpack(
        _read_exact(stream, HEADER.size)
    )

    if magic != IPC_MAGIC:
        raise RestoreIPCError(
            "Ungueltiger Nachrichtenkopf."
        )

    if not 1 <= size <= MAX_MESSAGE_SIZE:
        raise RestoreIPCError(
            "Ungueltige Nachrichtengroesse."
        )

    return _read_exact(stream, size)
