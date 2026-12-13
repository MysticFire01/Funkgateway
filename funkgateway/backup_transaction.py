"""Controlled configuration file restoration with rollback."""

import os
import stat
import tempfile
import shutil
import hashlib

from pathlib import Path

from .config_backup import (
    BackupError,
    ASSET_REFERENCE_FILE,
    build_manifest,
    _read_regular_file,
    _validate_config_content,
    MAX_FILE_SIZE,
    MAX_TOTAL_SIZE,
)

from .backup_storage import _sync_directory
from .backup_retention import mark_snapshot_completed

from .backup_journal import (
    JOURNAL_FILENAME,
    build_journal,
    read_journal,
    create_journal,
    change_journal_state,
)


class RestoreTransactionError(BackupError):
    """Restoration failed."""


def _check_path(path):
    if not path.is_absolute() or ".." in path.parts:
        raise RestoreTransactionError(
            "Unsicherer Wiederherstellungspfad."
        )

    for item in (path, *path.parents):
        if item.is_symlink():
            raise RestoreTransactionError(
                "Symbolische Verknuepfung im Wiederherstellungspfad."
            )


def _check_destination(path):
    _check_path(path)

    if path.exists() and not path.is_file():
        raise RestoreTransactionError(
            "Wiederherstellungsziel ist keine regulaere Datei."
        )

    if path.parent.exists() and not path.parent.is_dir():
        raise RestoreTransactionError(
            "Ungueltiges Zielverzeichnis."
        )


def _write_private(path, data):
    """Write a new file without overwriting an existing file."""

    fd = os.open(
        path,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
        0o600,
    )

    with os.fdopen(fd, "wb") as stream:
        os.fchmod(stream.fileno(), 0o600)
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def _atomic_replace(destination, data):
    """Publish a complete file in its destination directory."""

    _check_destination(destination)

    temporary = None

    try:
        fd, name = tempfile.mkstemp(
            prefix=".fgrestore-",
            suffix=".tmp",
            dir=destination.parent,
        )

        temporary = Path(name)

        with os.fdopen(fd, "wb") as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())

        _check_destination(destination)

        os.replace(temporary, destination)
        temporary = None

        _sync_directory(destination.parent)

    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def restore_transaction(files, target_dir, *, confirmed=False):
    """Restore prepared files in a trusted, inactive configuration directory.

    Existing unrelated files are preserved. On failure, affected files
    are restored from a private local rollback snapshot.
    """

    if confirmed is not True:
        raise RestoreTransactionError(
            "Wiederherstellung wurde nicht bestaetigt."
        )

    target = Path(target_dir).expanduser()

    _check_path(target)

    if not target.is_dir():
        raise RestoreTransactionError(
            "Konfigurationsverzeichnis existiert nicht."
        )

    if ASSET_REFERENCE_FILE in files:
        raise RestoreTransactionError(
            "Archivdaten muessen zuerst vorbereitet werden."
        )

    if read_journal(target) is not None:
        raise RestoreTransactionError(
            "Eine fruehere Wiederherstellung muss "
            "zuerst abgeschlossen oder zurueckgesetzt werden."
        )

    build_manifest(files, "transaction-validation")

    for name, data in files.items():
        _validate_config_content(name, data)

        if name.startswith("assets/"):
            expected = Path(name).stem
            actual = hashlib.sha256(data).hexdigest()

            if expected != actual:
                raise RestoreTransactionError(
                    "Ungueltiger Asset-Dateiinhalt."
                )

    originals = {}
    missing_directories = set()
    total = 0

    # Complete preflight before writing anything.
    for name in sorted(files):
        destination = target / name

        _check_destination(destination)

        if not destination.parent.exists():
            missing_directories.add(
                destination.parent.relative_to(target).as_posix()
            )

        if destination.exists():
            data = _read_regular_file(
                destination,
                MAX_TOTAL_SIZE - total,
            )

            total += len(data)

            originals[name] = (
                data,
                stat.S_IMODE(destination.stat().st_mode),
            )
        else:
            originals[name] = None

    rollback = Path(tempfile.mkdtemp(
        prefix=".fgrestore-rollback-",
        dir=target,
    ))

    rollback.chmod(0o700)

    modified = []
    created_directories = []
    journal_attempted = False
    applying = False

    try:
        # Preserve every existing affected file before replacement.
        for name, previous in originals.items():
            if previous is None:
                continue

            data, mode = previous
            snapshot = rollback / name

            snapshot.parent.mkdir(
                parents=True,
                exist_ok=True,
                mode=0o700,
            )

            _write_private(snapshot, data)

        # Persist snapshot directory entries from bottom to top.
        snapshot_directories = {
            (rollback / name).parent
            for name, previous in originals.items()
            if previous is not None
        }

        for directory in sorted(
            snapshot_directories,
            key=lambda path: len(path.parts),
            reverse=True,
        ):
            _sync_directory(directory)

        _sync_directory(rollback)
        _sync_directory(target)

        journal = build_journal(
            rollback.name,
            originals,
            missing_directories,
        )

        # Even a failed publication can leave a visible journal.
        # Preserve its snapshot whenever publication was attempted.
        journal_attempted = True

        create_journal(target, journal)

        change_journal_state(target, "APPLYING")
        applying = True

        # Write non-configuration files first; config.json last.
        ordered = sorted(
            files,
            key=lambda name: (name == "config.json", name),
        )

        for name in ordered:
            destination = target / name

            _check_destination(destination)

            if not destination.parent.exists():
                destination.parent.mkdir(mode=0o700)
                created_directories.append(destination.parent)
                _sync_directory(target)

            # Include the current file before replacement so failures
            # after os.replace are also covered by rollback.
            modified.append(name)

            _atomic_replace(destination, files[name])

        _sync_directory(target)

    except BaseException as exc:

        if not journal_attempted:
            shutil.rmtree(rollback)

            raise RestoreTransactionError(
                "Wiederherstellung konnte nicht vorbereitet werden. "
                "Bisheriger Dateizustand wiederhergestellt."
            ) from exc

        if not applying:
            raise RestoreTransactionError(
                "Transaktionsvorbereitung nicht vollstaendig "
                "bestaetigt. Lokale Sicherheitssicherung erhalten: "
                + str(rollback)
            ) from exc

        try:
            change_journal_state(target, "ROLLING_BACK")

        except BaseException:
            raise RestoreTransactionError(
                "Ruecksetzzustand konnte nicht sicher gespeichert "
                "werden. Lokale Sicherheitssicherung erhalten: "
                + str(rollback)
            ) from exc

        rollback_errors = []

        for name in reversed(modified):
            destination = target / name
            previous = originals[name]

            try:
                _check_destination(destination)

                if previous is None:
                    destination.unlink(missing_ok=True)
                    _sync_directory(destination.parent)

                else:
                    data, mode = previous

                    _atomic_replace(destination, data)
                    os.chmod(destination, mode & 0o700)

                    fd = os.open(
                        destination,
                        os.O_RDONLY | os.O_NOFOLLOW,
                    )

                    try:
                        os.fsync(fd)
                    finally:
                        os.close(fd)

            except BaseException:
                rollback_errors.append(name)

        for directory in reversed(created_directories):
            try:
                directory.rmdir()
                _sync_directory(directory.parent)

            except OSError:
                rollback_errors.append(str(directory))

        if rollback_errors:
            raise RestoreTransactionError(
                "Wiederherstellung und automatische Ruecksetzung "
                "nicht vollstaendig erfolgreich. "
                "Lokale Sicherheitssicherung erhalten: "
                + str(rollback)
            ) from exc

        try:
            _sync_directory(target)

            (target / JOURNAL_FILENAME).unlink()
            _sync_directory(target)

        except OSError:
            raise RestoreTransactionError(
                "Ruecksetzung konnte nicht dauerhaft abgeschlossen "
                "werden. Lokale Sicherheitssicherung erhalten: "
                + str(rollback)
            ) from exc

        shutil.rmtree(rollback)

        raise RestoreTransactionError(
            "Wiederherstellung fehlgeschlagen. "
            "Bisheriger Dateizustand wiederhergestellt."
        ) from exc

    try:
        change_journal_state(target, "COMMITTED")

        mark_snapshot_completed(target, "COMMITTED")

        (target / JOURNAL_FILENAME).unlink()
        _sync_directory(target)

    except BaseException as exc:
        raise RestoreTransactionError(
            "Dateiuebernahme beendet, Transaktionsabschluss "
            "jedoch nicht sicher bestaetigt. "
            "Lokale Sicherheitssicherung erhalten: "
            + str(rollback)
        ) from exc

    # The private snapshot remains available after successful restore.
    return {
        "restored_files": len(files),
        "replaced_files": sum(
            value is not None
            for value in originals.values()
        ),
        "new_files": sum(
            value is None
            for value in originals.values()
        ),
        "rollback_directory": rollback,
    }
