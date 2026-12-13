"""Secure permission migration for existing configuration directories."""

import os
import stat

from pathlib import Path


class ConfigPermissionError(RuntimeError):
    """Configuration directory cannot be secured."""


def secure_config_directory(config_dir):
    """Protect an existing user-owned configuration directory.

    Only the requested directory is changed. Parent directories
    and contained files remain untouched.
    """

    root = Path(config_dir).expanduser()

    if not root.is_absolute() or ".." in root.parts:
        raise ConfigPermissionError(
            "Unsicherer Konfigurationspfad."
        )

    if root == Path(root.anchor) or root == Path.home():
        raise ConfigPermissionError(
            "Dieses Verzeichnis darf nicht migriert werden."
        )

    fd = None

    try:
        # Open each component relative to the preceding directory.
        # Never follow symbolic links in any path component.
        flags = (
            os.O_RDONLY
            | os.O_DIRECTORY
            | os.O_NOFOLLOW
            | os.O_CLOEXEC
        )

        fd = os.open(root.anchor, flags)

        for component in root.parts[1:]:
            next_fd = os.open(
                component,
                flags,
                dir_fd=fd,
            )

            os.close(fd)
            fd = next_fd

        info = os.fstat(fd)

        if not stat.S_ISDIR(info.st_mode):
            raise ConfigPermissionError(
                "Konfigurationspfad ist kein Verzeichnis."
            )

        if info.st_uid != os.getuid():
            raise ConfigPermissionError(
                "Konfigurationsverzeichnis gehoert einem anderen Benutzer."
            )

        previous = stat.S_IMODE(info.st_mode)

        if previous != 0o700:
            os.fchmod(fd, 0o700)

        current = stat.S_IMODE(
            os.fstat(fd).st_mode
        )

        if current != 0o700:
            raise ConfigPermissionError(
                "Private Verzeichnisberechtigungen konnten "
                "nicht hergestellt werden."
            )

        return {
            "previous_mode": previous,
            "current_mode": current,
            "changed": previous != current,
        }

    except ConfigPermissionError:
        raise

    except OSError as exc:
        raise ConfigPermissionError(
            "Konfigurationsverzeichnis konnte nicht "
            "sicher geoeffnet oder geschuetzt werden."
        ) from exc

    finally:
        if fd is not None:
            os.close(fd)


def prepare_config_directory(config_dir, *, custom=False):
    """Prepare a private configuration directory before startup.

    Existing custom directories are never chmod'ed automatically.
    """

    root = Path(config_dir).expanduser()
    default = Path.home() / ".config" / "funkgateway-ui"

    if not root.is_absolute() or ".." in root.parts:
        raise ConfigPermissionError(
            "Unsicherer Konfigurationspfad."
        )

    if root == Path(root.anchor) or root == Path.home():
        raise ConfigPermissionError(
            "Unzulaessiges Konfigurationsverzeichnis."
        )

    if not custom and root != default:
        raise ConfigPermissionError(
            "Automatische Migration nur fuer "
            "das regulaere FunkGateway-Verzeichnis erlaubt."
        )

    fd = None

    try:
        flags = (
            os.O_RDONLY
            | os.O_DIRECTORY
            | os.O_NOFOLLOW
            | os.O_CLOEXEC
        )

        fd = os.open(root.anchor, flags)
        current = Path(root.anchor)

        for component in root.parts[1:]:
            current = current / component

            try:
                next_fd = os.open(
                    component,
                    flags,
                    dir_fd=fd,
                )

            except FileNotFoundError:
                # Create the selected configuration directory.
                # Only the standard ~/.config parent may also
                # be created automatically.
                if current != root and not (
                    not custom and current == default.parent
                ):
                    raise

                try:
                    os.mkdir(
                        component,
                        mode=0o700,
                        dir_fd=fd,
                    )
                except FileExistsError:
                    pass

                next_fd = os.open(
                    component,
                    flags,
                    dir_fd=fd,
                )

            os.close(fd)
            fd = next_fd

        info = os.fstat(fd)

        if info.st_uid != os.getuid():
            raise ConfigPermissionError(
                "Konfigurationsverzeichnis gehoert "
                "einem anderen Benutzer."
            )

        mode = stat.S_IMODE(info.st_mode)

        if custom:
            if mode != 0o700:
                raise ConfigPermissionError(
                    "Individuelles Konfigurationsverzeichnis "
                    "muss Berechtigungen 0700 besitzen."
                )
        else:
            if mode != 0o700:
                os.fchmod(fd, 0o700)

            if stat.S_IMODE(os.fstat(fd).st_mode) != 0o700:
                raise ConfigPermissionError(
                    "Private Konfigurationsberechtigungen "
                    "konnten nicht hergestellt werden."
                )

        return root

    except ConfigPermissionError:
        raise

    except OSError as exc:
        raise ConfigPermissionError(
            "Konfigurationsverzeichnis konnte nicht "
            "sicher vorbereitet werden."
        ) from exc

    finally:
        if fd is not None:
            os.close(fd)
