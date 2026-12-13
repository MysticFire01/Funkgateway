"""Persistent metadata for interrupted restore transactions."""

import hashlib
import json
import os
import re
import stat
import tempfile

from pathlib import Path

from .config_backup import (
    BackupError,
    MAX_FILE_COUNT,
    MAX_FILE_SIZE,
    MAX_TOTAL_SIZE,
    _allowed_name,
    _read_regular_file,
    _unique_json_object,
)

from .backup_storage import _sync_directory


JOURNAL_FILENAME = ".fgrestore-journal.json"
JOURNAL_VERSION = 1
MAX_JOURNAL_SIZE = 2 * 1024 * 1024

STATES = frozenset({
    "PREPARED",
    "APPLYING",
    "COMMITTED",
    "ROLLING_BACK",
})

TRANSITIONS = {
    "PREPARED": {"APPLYING", "ROLLING_BACK"},
    "APPLYING": {"COMMITTED", "ROLLING_BACK"},
    "ROLLING_BACK": {"ROLLING_BACK"},
    "COMMITTED": set(),
}


class RestoreJournalError(BackupError):
    """Invalid or inaccessible restore transaction journal."""


def _check_root(target):
    root = Path(target).expanduser()

    if not root.is_absolute() or ".." in root.parts:
        raise RestoreJournalError("Unsicherer Protokollpfad.")

    for path in (root, *root.parents):
        if path.is_symlink():
            raise RestoreJournalError(
                "Symbolische Verknuepfung im Protokollpfad."
            )

    if not root.is_dir():
        raise RestoreJournalError(
            "Konfigurationsverzeichnis fehlt."
        )

    info = root.stat()

    if (
        info.st_uid != os.getuid()
        or stat.S_IMODE(info.st_mode) != 0o700
    ):
        raise RestoreJournalError(
            "Konfigurationsverzeichnis nicht ausreichend geschuetzt."
        )

    return root


def validate_journal(journal):
    """Validate metadata before any recovery operation."""

    if not isinstance(journal, dict):
        raise RestoreJournalError("Ungueltiges Transaktionsprotokoll.")

    if set(journal) != {
        "version", "state", "rollback",
        "entries", "new_directories",
    }:
        raise RestoreJournalError("Ungueltige Protokollfelder.")

    if (
        type(journal["version"]) is not int
        or journal["version"] != JOURNAL_VERSION
    ):
        raise RestoreJournalError("Unbekannte Protokollversion.")

    state = journal["state"]

    if not isinstance(state, str) or state not in STATES:
        raise RestoreJournalError("Ungueltiger Transaktionszustand.")

    rollback = journal["rollback"]

    if not isinstance(rollback, str) or not re.fullmatch(
        r"[.]fgrestore-rollback-[a-zA-Z0-9_-]{1,64}",
        rollback,
    ):
        raise RestoreJournalError("Ungueltiges Ruecksetzverzeichnis.")

    entries = journal["entries"]

    if (
        not isinstance(entries, list)
        or not 1 <= len(entries) <= MAX_FILE_COUNT
    ):
        raise RestoreJournalError("Ungueltige Protokolldateiliste.")

    names = set()
    directories = set()
    total = 0

    for entry in entries:
        if not isinstance(entry, dict) or set(entry) != {
            "path", "existed", "mode", "size", "sha256",
        }:
            raise RestoreJournalError("Ungueltiger Dateieintrag.")

        name = entry["path"]

        if (
            not isinstance(name, str)
            or name == "asset-references.json"
            or not _allowed_name(name)
            or name in names
        ):
            raise RestoreJournalError("Ungueltiger Protokolldateipfad.")

        names.add(name)

        if "/" in name:
            directories.add(name.split("/", 1)[0])

        existed = entry["existed"]

        if type(existed) is not bool:
            raise RestoreJournalError("Ungueltiger Dateistatus.")

        if not existed:
            if any(
                entry[key] is not None
                for key in ("mode", "size", "sha256")
            ):
                raise RestoreJournalError(
                    "Ungueltige Metadaten einer neuen Datei."
                )
            continue

        mode = entry["mode"]
        size = entry["size"]
        digest = entry["sha256"]

        if type(mode) is not int or not 0 <= mode <= 0o7777:
            raise RestoreJournalError("Ungueltige Dateiberechtigung.")

        if type(size) is not int or not 0 <= size <= MAX_FILE_SIZE:
            raise RestoreJournalError("Ungueltige Dateigroesse.")

        if not isinstance(digest, str) or not re.fullmatch(
            r"[a-f0-9]{64}", digest
        ):
            raise RestoreJournalError("Ungueltige Dateipruefsumme.")

        total += size

        if total > MAX_TOTAL_SIZE:
            raise RestoreJournalError("Ruecksetzgroesse ueberschritten.")

    if "config.json" not in names:
        raise RestoreJournalError("Hauptkonfiguration fehlt.")

    new_dirs = journal["new_directories"]

    if (
        not isinstance(new_dirs, list)
        or any(not isinstance(item, str) for item in new_dirs)
        or len(set(new_dirs)) != len(new_dirs)
        or not set(new_dirs).issubset(directories)
    ):
        raise RestoreJournalError("Ungueltige Verzeichnisliste.")

    for entry in entries:
        if (
            entry["existed"]
            and "/" in entry["path"]
            and entry["path"].split("/", 1)[0] in new_dirs
        ):
            raise RestoreJournalError(
                "Widerspruechliche Verzeichnismetadaten."
            )

    return journal


def build_journal(rollback_name, originals, new_directories=()):
    """Build recovery metadata without embedding file contents."""

    entries = []

    for name, previous in sorted(originals.items()):
        if previous is None:
            entry = {
                "path": name,
                "existed": False,
                "mode": None,
                "size": None,
                "sha256": None,
            }
        else:
            data, mode = previous

            entry = {
                "path": name,
                "existed": True,
                "mode": mode,
                "size": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
            }

        entries.append(entry)

    return validate_journal({
        "version": JOURNAL_VERSION,
        "state": "PREPARED",
        "rollback": rollback_name,
        "entries": entries,
        "new_directories": sorted(new_directories),
    })


def read_journal(target):
    """Return a validated journal or None if no journal exists."""

    root = _check_root(target)
    path = root / JOURNAL_FILENAME

    if path.is_symlink():
        raise RestoreJournalError("Unsichere Protokolldatei.")

    if not path.exists():
        return None

    info = path.stat()

    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_uid != os.getuid()
        or stat.S_IMODE(info.st_mode) != 0o600
        or info.st_nlink != 1
    ):
        raise RestoreJournalError("Unsichere Protokolldatei.")

    try:
        payload = _read_regular_file(path, MAX_JOURNAL_SIZE)

        journal = json.loads(
            payload.decode("utf-8"),
            object_pairs_hook=_unique_json_object,
        )

        return validate_journal(journal)

    except RestoreJournalError:
        raise

    except (BackupError, ValueError, RecursionError) as exc:
        raise RestoreJournalError(
            "Beschaedigtes Transaktionsprotokoll."
        ) from exc


def _write_journal(target, journal, *, replace=False):
    """Publish complete journal metadata and synchronize the directory."""

    root = _check_root(target)
    validate_journal(journal)

    payload = json.dumps(
        journal,
        ensure_ascii=False,
        sort_keys=True,
        indent=2,
    ).encode("utf-8")

    if len(payload) > MAX_JOURNAL_SIZE:
        raise RestoreJournalError("Transaktionsprotokoll zu gross.")

    destination = root / JOURNAL_FILENAME
    temporary = None

    try:
        fd, name = tempfile.mkstemp(
            prefix=".fgjournal-",
            suffix=".tmp",
            dir=root,
        )

        temporary = Path(name)

        with os.fdopen(fd, "wb") as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())

        if replace:
            os.replace(temporary, destination)
            temporary = None
        else:
            os.link(temporary, destination)
            temporary.unlink()
            temporary = None

        _sync_directory(root)

    except OSError as exc:
        raise RestoreJournalError(
            "Transaktionsprotokoll konnte nicht sicher gespeichert werden."
        ) from exc

    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def create_journal(target, journal):
    """Create a new journal without replacing an earlier transaction."""

    validate_journal(journal)

    if journal["state"] != "PREPARED":
        raise RestoreJournalError("Ungueltiger Anfangszustand.")

    if read_journal(target) is not None:
        raise RestoreJournalError(
            "Eine Wiederherstellung ist bereits vorgemerkt."
        )

    _write_journal(target, journal)


def change_journal_state(target, state):
    """Perform a permitted durable transaction state transition."""

    journal = read_journal(target)

    if journal is None:
        raise RestoreJournalError("Transaktionsprotokoll fehlt.")

    if (
        not isinstance(state, str)
        or state not in TRANSITIONS[journal["state"]]
    ):
        raise RestoreJournalError(
            "Unzulaessiger Transaktionszustandswechsel."
        )

    updated = dict(journal)
    updated["state"] = state

    _write_journal(target, updated, replace=True)

    return updated
