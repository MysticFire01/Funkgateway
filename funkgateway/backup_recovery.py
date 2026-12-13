"""Recover interrupted configuration restore transactions."""

import errno
import hashlib
import os
import stat

from pathlib import Path

from .backup_journal import (
    JOURNAL_FILENAME,
    read_journal,
    change_journal_state,
)

from .backup_transaction import (
    RestoreTransactionError,
    _check_path,
    _check_destination,
    _atomic_replace,
)

from .config_backup import (
    BackupError,
    MAX_TOTAL_SIZE,
    _read_regular_file,
)

from .backup_storage import _sync_directory
from .backup_retention import mark_snapshot_completed
from .config_lock import ConfigLock


class BackupRecoveryError(BackupError):
    """Interrupted restoration could not be recovered safely."""


def _check_private_directory(path):
    _check_path(path)

    info = path.stat()

    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.getuid()
        or stat.S_IMODE(info.st_mode) != 0o700
    ):
        raise BackupRecoveryError(
            "Unsicheres Ruecksetzverzeichnis."
        )


def _read_snapshot_file(path, entry, remaining):
    _check_destination(path)

    info = path.stat()

    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_uid != os.getuid()
        or stat.S_IMODE(info.st_mode) != 0o600
        or info.st_nlink != 1
    ):
        raise BackupRecoveryError(
            "Unsichere Ruecksetzdatei."
        )

    data = _read_regular_file(path, remaining)

    if (
        len(data) != entry["size"]
        or hashlib.sha256(data).hexdigest()
        != entry["sha256"]
    ):
        raise BackupRecoveryError(
            "Ruecksetzdatei beschaedigt: "
            + entry["path"]
        )

    return data


def _validate_snapshot(target, journal):
    """Validate all original files before changing any destination."""

    rollback = target / journal["rollback"]

    _check_private_directory(rollback)

    originals = {}
    total = 0

    for entry in journal["entries"]:
        name = entry["path"]
        destination = target / name

        _check_destination(destination)

        if entry["existed"]:
            snapshot = rollback / name

            _check_private_directory(snapshot.parent)

            data = _read_snapshot_file(
                snapshot,
                entry,
                MAX_TOTAL_SIZE - total,
            )

            total += len(data)
            originals[name] = data

        else:
            originals[name] = None

    for name in journal["new_directories"]:
        directory = target / name

        _check_path(directory)

        if directory.exists() and not directory.is_dir():
            raise BackupRecoveryError(
                "Ungueltiges Zielverzeichnis."
            )

    return originals


def _restore_permissions(path, mode):
    """Restore owner permissions and keep secrets private."""

    fd = os.open(
        path,
        os.O_RDONLY | os.O_NOFOLLOW,
    )

    try:
        os.fchmod(fd, mode & 0o700)
        os.fsync(fd)
    finally:
        os.close(fd)


def _remove_journal(target):
    _sync_directory(target)

    (target / JOURNAL_FILENAME).unlink()

    _sync_directory(target)


def recover_locked_configuration(target_dir, lock):
    """Recover a transaction under an already acquired configuration lock."""

    target = Path(target_dir).expanduser()

    if (
        not isinstance(lock, ConfigLock)
        or not lock.acquired
        or lock.config_dir != target
    ):
        raise BackupRecoveryError(
            "Exklusive Konfigurationssperre erforderlich."
        )

    try:
        journal = read_journal(target)

        if journal is None:
            return {
                "status": "clean",
                "restored_files": 0,
                "removed_files": 0,
            }

        rollback = target / journal["rollback"]

        if journal["state"] == "COMMITTED":
            # Never roll back a completed transaction.
            mark_snapshot_completed(target, "COMMITTED")

            _remove_journal(target)

            return {
                "status": "committed",
                "restored_files": 0,
                "removed_files": 0,
                "rollback_directory": rollback,
            }

        # Validate all original data and destination paths first.
        originals = _validate_snapshot(
            target,
            journal,
        )

        change_journal_state(
            target,
            "ROLLING_BACK",
        )

        restored = 0
        removed = 0

        ordered = sorted(
            journal["entries"],
            key=lambda entry: (
                entry["path"] == "config.json",
                entry["path"],
            ),
        )

        for entry in ordered:
            name = entry["path"]
            destination = target / name

            _check_destination(destination)

            if entry["existed"]:
                if not destination.parent.is_dir():
                    destination.parent.mkdir(mode=0o700)
                    _sync_directory(target)

                _atomic_replace(
                    destination,
                    originals[name],
                )

                _restore_permissions(
                    destination,
                    entry["mode"],
                )

                restored += 1

            elif destination.exists():
                destination.unlink()
                _sync_directory(destination.parent)
                removed += 1

        # Remove only empty directories created by the transaction.
        # Never recursively delete unrelated files.
        preserved_directories = []

        for name in journal["new_directories"]:
            directory = target / name

            _check_path(directory)

            try:
                directory.rmdir()

            except FileNotFoundError:
                continue

            except OSError as exc:
                if exc.errno not in (
                    errno.ENOTEMPTY,
                    errno.EEXIST,
                ):
                    raise

                preserved_directories.append(name)

            else:
                _sync_directory(target)

        # Persist completion metadata before removing the journal.
        _sync_directory(target)

        mark_snapshot_completed(target, "ROLLED_BACK")

        # Remove recovery metadata only after all changes are durable.
        _remove_journal(target)

        # Keep the original snapshot available for inspection.
        return {
            "status": "rolled_back",
            "restored_files": restored,
            "removed_files": removed,
            "preserved_directories": preserved_directories,
            "rollback_directory": rollback,
        }

    except BackupRecoveryError:
        raise

    except (BackupError, OSError, ValueError) as exc:
        raise BackupRecoveryError(
            "Unterbrochene Wiederherstellung konnte "
            "nicht sicher abgeschlossen werden."
        ) from exc


def recover_configuration(target_dir):
    """Acquire the configuration lock and recover an inactive installation."""

    with ConfigLock(target_dir) as lock:
        return recover_locked_configuration(
            target_dir,
            lock,
        )
