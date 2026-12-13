"""Persistent startup interlock for restored configurations."""

import os
import stat

from pathlib import Path

from .config_lock import ConfigLock
from .backup_journal import read_journal, _check_root
from .backup_storage import _sync_directory
from .config_backup import BackupError


GUARD_FILENAME = ".fgrestore-startup-guard"
GUARD_CONTENT = b"FunkGateway restore startup guard v1\n"


class StartupGuardError(BackupError):
    """Startup safety state could not be established."""


def _require_lock(target, lock):
    root = _check_root(target)

    if (
        not isinstance(lock, ConfigLock)
        or not lock.acquired
        or lock.config_dir != root
    ):
        raise StartupGuardError(
            "Exklusive Konfigurationssperre erforderlich."
        )

    return root


def startup_guard_active(target):
    """Any existing marker requires a guarded startup."""

    root = _check_root(target)
    marker = root / GUARD_FILENAME

    try:
        marker.lstat()

    except FileNotFoundError:
        return False

    except OSError:
        raise StartupGuardError(
            "Startsicherung konnte nicht geprueft werden."
        ) from None

    # Malformed markers and symbolic links must never be
    # interpreted as permission for a normal startup.
    return True


def _validate_marker(marker):
    fd = None

    try:
        fd = os.open(
            marker,
            os.O_RDONLY
            | os.O_NOFOLLOW
            | os.O_NONBLOCK
            | os.O_CLOEXEC,
        )

        info = os.fstat(fd)

        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) != 0o600
            or info.st_nlink != 1
            or info.st_size != len(GUARD_CONTENT)
        ):
            raise StartupGuardError(
                "Unsichere Startsicherungsdatei."
            )

        if os.read(
            fd,
            len(GUARD_CONTENT) + 1,
        ) != GUARD_CONTENT:
            raise StartupGuardError(
                "Ungueltige Startsicherungsdatei."
            )

    except OSError:
        raise StartupGuardError(
            "Startsicherungsdatei nicht sicher lesbar."
        ) from None

    finally:
        if fd is not None:
            os.close(fd)


def activate_startup_guard(target, lock):
    """Persist the startup interlock before restoring files."""

    root = _require_lock(target, lock)
    marker = root / GUARD_FILENAME

    if startup_guard_active(root):
        _validate_marker(marker)
        _sync_directory(root)
        return "already_active"

    fd = None

    try:
        fd = os.open(
            marker,
            os.O_WRONLY
            | os.O_CREAT
            | os.O_EXCL
            | os.O_NOFOLLOW
            | os.O_CLOEXEC,
            0o600,
        )

        os.fchmod(fd, 0o600)

        remaining = memoryview(GUARD_CONTENT)

        while remaining:
            written = os.write(fd, remaining)

            if written <= 0:
                raise StartupGuardError(
                    "Startsicherung nicht geschrieben."
                )

            remaining = remaining[written:]

        os.fsync(fd)
        _sync_directory(root)

    except OSError:
        # Keep even an incomplete marker in place.
        # An uncertain state must require guarded startup.
        raise StartupGuardError(
            "Startsicherung konnte nicht sicher "
            "gespeichert werden."
        ) from None

    finally:
        if fd is not None:
            os.close(fd)

    return "activated"


def release_startup_guard(
    target,
    lock,
    *,
    confirmed=False,
):
    """Remove the interlock after explicit operating approval."""

    root = _require_lock(target, lock)

    if confirmed is not True:
        raise StartupGuardError(
            "Betriebsfreigabe nicht bestaetigt."
        )

    if read_journal(root) is not None:
        raise StartupGuardError(
            "Eine Wiederherstellung ist noch nicht "
            "vollstaendig abgeschlossen."
        )

    marker = root / GUARD_FILENAME

    if not startup_guard_active(root):
        return "inactive"

    _validate_marker(marker)

    try:
        marker.unlink()

    except OSError:
        raise StartupGuardError(
            "Startsicherung konnte nicht entfernt werden."
        ) from None

    try:
        _sync_directory(root)

    except OSError:
        # Best effort: reinstate the safety marker when
        # durable removal cannot be confirmed.
        try:
            activate_startup_guard(root, lock)
        except Exception:
            pass

        raise StartupGuardError(
            "Dauerhafte Betriebsfreigabe nicht bestaetigt."
        ) from None

    return "released"
