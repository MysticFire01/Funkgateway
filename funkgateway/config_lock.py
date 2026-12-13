"""Linux advisory locking for a FunkGateway configuration directory."""

import errno
import fcntl
import os
import stat

from pathlib import Path


LOCK_FILENAME = ".funkgateway.lock"


class ConfigLockError(RuntimeError):
    """Configuration lock could not be acquired."""


class ConfigLockBusy(ConfigLockError):
    """Configuration is already locked by another instance."""


class ConfigLock:
    """Exclusive non-blocking configuration directory lock."""

    def __init__(self, config_dir):
        self.config_dir = Path(config_dir).expanduser()
        self.path = self.config_dir / LOCK_FILENAME
        self._fd = None

    @property
    def acquired(self):
        return self._fd is not None

    def _validate_directory(self):
        root = self.config_dir

        if not root.is_absolute() or ".." in root.parts:
            raise ConfigLockError(
                "Unsicheres Konfigurationsverzeichnis."
            )

        for item in (root, *root.parents):
            if item.is_symlink():
                raise ConfigLockError(
                    "Symbolische Verknuepfung im Konfigurationspfad."
                )

        if not root.is_dir():
            raise ConfigLockError(
                "Konfigurationsverzeichnis existiert nicht."
            )

        if root.stat().st_uid != os.getuid():
            raise ConfigLockError(
                "Konfigurationsverzeichnis gehoert einem anderen Benutzer."
            )

        if root.stat().st_mode & 0o022:
            raise ConfigLockError(
                "Konfigurationsverzeichnis ist fuer andere Benutzer beschreibbar."
            )

    def acquire(self):
        """Acquire the lock without waiting for another process."""

        if self.acquired:
            return self

        self._validate_directory()

        fd = None

        try:
            fd = os.open(
                self.path,
                os.O_RDWR
                | os.O_CREAT
                | os.O_NOFOLLOW
                | os.O_NONBLOCK
                | os.O_CLOEXEC,
                0o600,
            )

            info = os.fstat(fd)

            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_uid != os.getuid()
                or info.st_nlink != 1
            ):
                raise ConfigLockError(
                    "Unsichere Konfigurationssperrdatei."
                )

            try:
                fcntl.flock(
                    fd,
                    fcntl.LOCK_EX | fcntl.LOCK_NB,
                )

            except OSError as exc:
                if exc.errno in (
                    errno.EACCES,
                    errno.EAGAIN,
                ):
                    raise ConfigLockBusy(
                        "Diese FunkGateway-Konfiguration "
                        "wird bereits verwendet."
                    ) from None

                raise

            os.fchmod(fd, 0o600)

            self._fd = fd
            fd = None

            return self

        except ConfigLockError:
            raise

        except OSError as exc:
            raise ConfigLockError(
                "Konfigurationssperre konnte nicht erstellt werden."
            ) from exc

        finally:
            if fd is not None:
                os.close(fd)

    def release(self):
        """Release the lock while keeping its inode available."""

        fd = self._fd
        self._fd = None

        if fd is not None:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            finally:
                os.close(fd)

    def __enter__(self):
        return self.acquire()

    def __exit__(self, exc_type, exc_value, traceback):
        self.release()
        return False
