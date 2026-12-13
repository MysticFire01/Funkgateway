"""Safe filesystem storage for encrypted configuration backups."""

import os
import stat
import tempfile

from pathlib import Path

from .backup_crypto import (
    MAGIC,
    FORMAT_VERSION,
    HEADER_SIZE,
    TAG_SIZE,
    MAX_PAYLOAD_SIZE,
)

from .config_backup import BackupError


MIN_BACKUP_SIZE = HEADER_SIZE + TAG_SIZE + 1
MAX_BACKUP_SIZE = HEADER_SIZE + MAX_PAYLOAD_SIZE + TAG_SIZE


def _validate_blob(blob):
    if not isinstance(blob, bytes):
        raise BackupError("Ungueltige Sicherungsdaten.")

    if not MIN_BACKUP_SIZE <= len(blob) <= MAX_BACKUP_SIZE:
        raise BackupError("Ungueltige Sicherungsgroesse.")

    if not blob.startswith(MAGIC):
        raise BackupError("Keine FunkGateway-Sicherungsdatei.")

    if blob[len(MAGIC)] != FORMAT_VERSION:
        raise BackupError(
            "Nicht unterstuetzte Sicherungsversion."
        )


def _validate_path(path):
    path = Path(path).expanduser()

    if not path.is_absolute():
        raise BackupError("Absoluter Dateipfad erforderlich.")

    if ".." in path.parts:
        raise BackupError("Unsicherer Dateipfad.")

    if path.suffix.lower() != ".fgbackup":
        raise BackupError("Dateiendung .fgbackup erforderlich.")

    for parent in path.parents:
        if parent.is_symlink():
            raise BackupError(
                "Symbolische Verknuepfung im Dateipfad."
            )

    if not path.parent.is_dir():
        raise BackupError("Zielverzeichnis existiert nicht.")

    if path.is_symlink():
        raise BackupError(
            "Symbolische Verknuepfung nicht erlaubt."
        )

    if path.exists() and not path.is_file():
        raise BackupError("Keine regulaere Sicherungsdatei.")

    return path


def _sync_directory(directory):
    fd = os.open(
        directory,
        os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
    )

    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def write_backup_file(destination, blob, *, overwrite=False):
    """Write an encrypted backup using a private temporary file."""

    _validate_blob(blob)

    destination = _validate_path(destination)

    if destination.exists() and not overwrite:
        raise BackupError("Sicherungsdatei existiert bereits.")

    temporary = None

    try:
        fd, name = tempfile.mkstemp(
            prefix=".fgbackup-",
            suffix=".tmp",
            dir=destination.parent,
        )

        temporary = Path(name)

        with os.fdopen(fd, "wb") as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(blob)
            stream.flush()
            os.fsync(stream.fileno())

        _validate_path(destination)

        if overwrite:
            os.replace(temporary, destination)
            temporary = None
        else:
            # Atomic publication without replacing an existing file.
            os.link(temporary, destination)
            temporary.unlink()
            temporary = None

        try:
            _sync_directory(destination.parent)
        except OSError as exc:
            raise BackupError(
                "Sicherungsdatei wurde geschrieben, "
                "dauerhafte Speicherung konnte jedoch "
                "nicht bestaetigt werden."
            ) from exc

        return destination

    except BackupError:
        raise

    except FileExistsError:
        raise BackupError(
            "Sicherungsdatei existiert bereits."
        ) from None

    except OSError as exc:
        raise BackupError(
            "Sicherungsdatei konnte nicht gespeichert werden."
        ) from exc

    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def read_backup_file(source):
    """Read a bounded regular backup file without following symlinks."""

    source = _validate_path(source)

    flags = (
        os.O_RDONLY
        | os.O_NOFOLLOW
        | os.O_NONBLOCK
    )

    try:
        fd = os.open(source, flags)

        with os.fdopen(fd, "rb") as stream:
            before = os.fstat(stream.fileno())

            if not stat.S_ISREG(before.st_mode):
                raise BackupError(
                    "Keine regulaere Sicherungsdatei."
                )

            if not (
                MIN_BACKUP_SIZE
                <= before.st_size
                <= MAX_BACKUP_SIZE
            ):
                raise BackupError(
                    "Ungueltige Sicherungsgroesse."
                )

            blob = stream.read(MAX_BACKUP_SIZE + 1)

            after = os.fstat(stream.fileno())

            if (
                len(blob) != after.st_size
                or before.st_size != after.st_size
                or before.st_mtime_ns != after.st_mtime_ns
                or before.st_ctime_ns != after.st_ctime_ns
            ):
                raise BackupError(
                    "Sicherungsdatei wurde beim Lesen veraendert."
                )

            _validate_blob(blob)

            return blob

    except OSError as exc:
        raise BackupError(
            "Sicherungsdatei konnte nicht gelesen werden."
        ) from exc
