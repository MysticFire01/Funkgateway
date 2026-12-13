"""Inventory and completion markers for local rollback snapshots."""

import json
import os
import re
import stat
import tempfile

from datetime import datetime, timezone
from pathlib import Path

from .backup_journal import (
    read_journal,
    _check_root,
)

from .backup_storage import _sync_directory
from .config_backup import (
    BackupError,
    MAX_TOTAL_SIZE,
    MAX_FILE_COUNT,
    _read_regular_file,
    _unique_json_object,
)


RESULT_FILENAME = ".fgrestore-result.json"
RESULT_VERSION = 1
MAX_RESULT_SIZE = 16384

COMPLETED_STATES = frozenset({
    "COMMITTED",
    "ROLLED_BACK",
})

ROLLBACK_PATTERN = re.compile(
    r"[.]fgrestore-rollback-[a-zA-Z0-9_-]{1,64}"
)


class BackupRetentionError(BackupError):
    """Rollback snapshot metadata is invalid or inaccessible."""


def _check_snapshot(root, name):
    """Validate a private snapshot directly below the configuration root."""

    if (
        not isinstance(name, str)
        or not ROLLBACK_PATTERN.fullmatch(name)
    ):
        raise BackupRetentionError(
            "Ungueltiger Ruecksetzverzeichnisname."
        )

    path = root / name

    info = path.lstat()

    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.getuid()
        or stat.S_IMODE(info.st_mode) != 0o700
    ):
        raise BackupRetentionError(
            "Unsicheres Ruecksetzverzeichnis."
        )

    return path


def validate_result(result, snapshot_name):
    """Validate a completion marker without trusting arbitrary metadata."""

    if not isinstance(result, dict) or set(result) != {
        "version",
        "snapshot",
        "status",
        "completed_at",
        "file_count",
        "total_size",
    }:
        raise BackupRetentionError(
            "Ungueltige Abschlusskennzeichnung."
        )

    if (
        type(result["version"]) is not int
        or result["version"] != RESULT_VERSION
    ):
        raise BackupRetentionError(
            "Unbekannte Kennzeichnungsversion."
        )

    if result["snapshot"] != snapshot_name:
        raise BackupRetentionError(
            "Abschlusskennzeichnung gehoert nicht zur Sicherung."
        )

    status = result["status"]

    if (
        not isinstance(status, str)
        or status not in COMPLETED_STATES
    ):
        raise BackupRetentionError(
            "Ungueltiger Abschlusszustand."
        )

    try:
        timestamp = datetime.fromisoformat(
            result["completed_at"]
        )

        if timestamp.utcoffset() is None:
            raise ValueError("Timezone required")

    except (TypeError, ValueError) as exc:
        raise BackupRetentionError(
            "Ungueltiges Abschlussdatum."
        ) from exc

    for key, maximum in (
        ("file_count", MAX_FILE_COUNT),
        ("total_size", MAX_TOTAL_SIZE),
    ):
        value = result[key]

        if type(value) is not int or not 0 <= value <= maximum:
            raise BackupRetentionError(
                "Ungueltige Sicherungsstatistik."
            )

    return result


def read_snapshot_result(target, snapshot_name):
    """Read completion metadata or return None for an unmarked snapshot."""

    root = _check_root(target)
    snapshot = _check_snapshot(root, snapshot_name)

    path = snapshot / RESULT_FILENAME

    try:
        info = path.lstat()

    except FileNotFoundError:
        return None

    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_uid != os.getuid()
        or stat.S_IMODE(info.st_mode) != 0o600
        or info.st_nlink != 1
        or info.st_size > MAX_RESULT_SIZE
    ):
        raise BackupRetentionError(
            "Unsichere Abschlusskennzeichnung."
        )

    try:
        data = _read_regular_file(
            path,
            MAX_RESULT_SIZE,
        )

        result = json.loads(
            data.decode("utf-8"),
            object_pairs_hook=_unique_json_object,
        )

        return validate_result(
            result,
            snapshot_name,
        )

    except BackupRetentionError:
        raise

    except (BackupError, ValueError, RecursionError) as exc:
        raise BackupRetentionError(
            "Beschaedigte Abschlusskennzeichnung."
        ) from exc


def mark_snapshot_completed(target, status):
    """Mark the snapshot referenced by the active journal as completed.

    The caller must hold the configuration lock and must only call this
    function after the corresponding file operation is durable.
    """

    root = _check_root(target)

    if (
        not isinstance(status, str)
        or status not in COMPLETED_STATES
    ):
        raise BackupRetentionError(
            "Ungueltiger Abschlusszustand."
        )

    journal = read_journal(root)

    if journal is None:
        raise BackupRetentionError(
            "Kein aktives Transaktionsprotokoll."
        )

    expected = {
        "COMMITTED": "COMMITTED",
        "ROLLED_BACK": "ROLLING_BACK",
    }[status]

    if journal["state"] != expected:
        raise BackupRetentionError(
            "Transaktionszustand erlaubt keine Abschlusskennzeichnung."
        )

    name = journal["rollback"]
    snapshot = _check_snapshot(root, name)

    existing = read_snapshot_result(root, name)

    if existing is not None:
        if existing["status"] != status:
            raise BackupRetentionError(
                "Widerspruechliche Abschlusskennzeichnung."
            )

        _sync_directory(snapshot)

        return existing

    entries = [
        entry for entry in journal["entries"]
        if entry["existed"]
    ]

    result = validate_result({
        "version": RESULT_VERSION,
        "snapshot": name,
        "status": status,
        "completed_at": datetime.now(
            timezone.utc
        ).isoformat(timespec="microseconds"),
        "file_count": len(entries),
        "total_size": sum(
            entry["size"] for entry in entries
        ),
    }, name)

    payload = json.dumps(
        result,
        ensure_ascii=False,
        sort_keys=True,
        indent=2,
    ).encode("utf-8")

    temporary = None

    try:
        fd, filename = tempfile.mkstemp(
            prefix=".fgresult-",
            suffix=".tmp",
            dir=snapshot,
        )

        temporary = Path(filename)

        with os.fdopen(fd, "wb") as stream:
            os.fchmod(stream.fileno(), 0o600)

            stream.write(payload)
            stream.flush()

            os.fsync(stream.fileno())

        os.replace(
            temporary,
            snapshot / RESULT_FILENAME,
        )

        temporary = None

        _sync_directory(snapshot)

        return result

    except OSError as exc:
        raise BackupRetentionError(
            "Abschlusskennzeichnung konnte nicht "
            "dauerhaft gespeichert werden."
        ) from exc

    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def list_rollback_snapshots(target):
    """Inventory local snapshots without deleting or modifying files."""

    root = _check_root(target)

    # A corrupt journal must never result in an unsafe classification.
    journal = read_journal(root)

    active = (
        journal["rollback"]
        if journal is not None
        else None
    )

    result = []

    for path in sorted(root.iterdir()):
        name = path.name

        if not ROLLBACK_PATTERN.fullmatch(name):
            continue

        record = {
            "name": name,
            "status": "UNKNOWN",
            "completed_at": None,
            "file_count": None,
            "total_size": None,
        }

        if name == active:
            record["status"] = "ACTIVE"

            result.append(record)
            continue

        try:
            _check_snapshot(root, name)

            metadata = read_snapshot_result(
                root,
                name,
            )

            if metadata is not None:
                for key in (
                    "status",
                    "completed_at",
                    "file_count",
                    "total_size",
                ):
                    record[key] = metadata[key]

        except (BackupError, OSError, ValueError):
            # Untrusted or incomplete snapshots remain protected.
            pass

        result.append(record)

    return result


# Safe retention planning.

from .config_lock import ConfigLock
from .config_backup import _allowed_name, MAX_FILE_SIZE


DEFAULT_RETENTION_COUNT = 3

MANAGED_SNAPSHOT_DIRECTORIES = frozenset({
    "profiles",
    "mumble_certificates",
    "assets",
})


def _inspect_snapshot_contents(root, record):
    """Inspect a completed snapshot without reading its secret contents."""

    snapshot = _check_snapshot(
        root,
        record["name"],
    )

    device = snapshot.stat().st_dev

    if device != root.stat().st_dev:
        raise BackupRetentionError(
            "Ruecksetzsicherung liegt auf anderem Dateisystem."
        )

    file_count = 0
    total_size = 0

    def inspect_file(path):
        nonlocal file_count, total_size

        info = path.lstat()

        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) != 0o600
            or info.st_nlink != 1
            or info.st_dev != device
        ):
            raise BackupRetentionError(
                "Unsicherer Inhalt in Ruecksetzsicherung."
            )

        name = path.relative_to(snapshot).as_posix()

        if (
            name == "asset-references.json"
            or not _allowed_name(name)
        ):
            raise BackupRetentionError(
                "Unbekannte Datei in Ruecksetzsicherung."
            )

        if info.st_size > MAX_FILE_SIZE:
            raise BackupRetentionError(
                "Ruecksetzdatei zu gross."
            )

        file_count += 1
        total_size += info.st_size

        if (
            file_count > MAX_FILE_COUNT
            or total_size > MAX_TOTAL_SIZE
        ):
            raise BackupRetentionError(
                "Ruecksetzsicherung zu gross."
            )

    for path in snapshot.iterdir():
        if path.name == RESULT_FILENAME:
            continue

        info = path.lstat()

        if stat.S_ISDIR(info.st_mode):
            if (
                path.name not in MANAGED_SNAPSHOT_DIRECTORIES
                or info.st_uid != os.getuid()
                or stat.S_IMODE(info.st_mode) != 0o700
                or info.st_dev != device
            ):
                raise BackupRetentionError(
                    "Unsicheres Unterverzeichnis."
                )

            for child in path.iterdir():
                inspect_file(child)

        else:
            inspect_file(path)

    if (
        file_count != record["file_count"]
        or total_size != record["total_size"]
    ):
        raise BackupRetentionError(
            "Sicherungsinhalt stimmt nicht mit "
            "Abschlusskennzeichnung ueberein."
        )

    return {
        "file_count": file_count,
        "total_size": total_size,
    }


def plan_snapshot_retention(
    target,
    lock,
    *,
    keep=DEFAULT_RETENTION_COUNT,
):
    """Return a conservative, read-only snapshot cleanup plan."""

    root = _check_root(target)

    if (
        not isinstance(lock, ConfigLock)
        or not lock.acquired
        or lock.config_dir != root
    ):
        raise BackupRetentionError(
            "Exklusive Konfigurationssperre erforderlich."
        )

    if type(keep) is not int or not 1 <= keep <= 100:
        raise BackupRetentionError(
            "Ungueltige Aufbewahrungsanzahl."
        )

    journal = read_journal(root)

    inventory = list_rollback_snapshots(root)

    plan = {
        "blocked": journal is not None,
        "keep_count": keep,
        "retained": [],
        "candidates": [],
        "reclaimable_bytes": 0,
    }

    if journal is not None:
        for record in inventory:
            plan["retained"].append({
                **record,
                "reason": "active_transaction",
            })

        return plan

    completed = []

    for record in inventory:
        if record["status"] in COMPLETED_STATES:
            completed.append(record)

        else:
            plan["retained"].append({
                **record,
                "reason": "unknown_snapshot",
            })

    completed.sort(
        key=lambda item: (
            datetime.fromisoformat(
                item["completed_at"]
            ),
            item["name"],
        ),
        reverse=True,
    )

    for index, record in enumerate(completed):
        if index < keep:
            plan["retained"].append({
                **record,
                "reason": "retention_policy",
            })

            continue

        try:
            _inspect_snapshot_contents(
                root,
                record,
            )

        except (BackupError, OSError, ValueError):
            plan["retained"].append({
                **record,
                "reason": "unsafe_contents",
            })

            continue

        plan["candidates"].append(dict(record))

        plan["reclaimable_bytes"] += (
            record["total_size"]
        )

    return plan


# Controlled cleanup of completed rollback snapshots.

import shutil


def cleanup_rollback_snapshots(
    target,
    lock,
    *,
    keep=DEFAULT_RETENTION_COUNT,
    confirmed=False,
):
    """Remove eligible completed snapshots under the configuration lock."""

    if confirmed is not True:
        raise BackupRetentionError(
            "Bereinigung wurde nicht bestaetigt."
        )

    root = _check_root(target)

    initial = plan_snapshot_retention(
        root,
        lock,
        keep=keep,
    )

    result = {
        "blocked": initial["blocked"],
        "keep_count": keep,
        "removed": [],
        "skipped": [],
        "errors": [],
        "removed_payload_bytes": 0,
    }

    if initial["blocked"]:
        return result

    # Refuse deletion on platforms without symlink-resistant rmtree.
    if not shutil.rmtree.avoids_symlink_attacks:
        raise BackupRetentionError(
            "Sichere Verzeichnisbereinigung nicht verfuegbar."
        )

    # Remove oldest eligible snapshots first.
    candidates = list(reversed(initial["candidates"]))

    for candidate in candidates:
        name = candidate["name"]

        try:
            # Recalculate eligibility immediately before deletion.
            current = plan_snapshot_retention(
                root,
                lock,
                keep=keep,
            )

            if current["blocked"]:
                result["blocked"] = True
                break

            eligible = {
                record["name"]: record
                for record in current["candidates"]
            }

            record = eligible.get(name)

            if record is None or record != candidate:
                result["skipped"].append({
                    "name": name,
                    "reason": "eligibility_changed",
                })

                continue

            snapshot = _check_snapshot(root, name)

            _inspect_snapshot_contents(
                root,
                record,
            )

            metadata = read_snapshot_result(
                root,
                name,
            )

            if metadata is None or any(
                metadata[key] != record[key]
                for key in (
                    "status",
                    "completed_at",
                    "file_count",
                    "total_size",
                )
            ):
                result["skipped"].append({
                    "name": name,
                    "reason": "metadata_changed",
                })

                continue

            if read_journal(root) is not None:
                result["blocked"] = True
                break

            shutil.rmtree(snapshot)

            _sync_directory(root)

            result["removed"].append(name)

            result["removed_payload_bytes"] += (
                record["total_size"]
            )

        except (BackupError, OSError, ValueError):
            result["errors"].append({
                "name": name,
                "reason": "cleanup_failed",
            })

            # Stop after an uncertain or incomplete deletion.
            break

    return result
