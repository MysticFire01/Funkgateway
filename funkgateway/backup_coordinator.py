"""Coordinate encrypted backup inspection and offline restoration."""

from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType

from .backup_storage import read_backup_file
from .config_backup import BackupError, open_backup
from .backup_restore import prepare_restore_files
from .backup_transaction import restore_transaction
from .backup_mumble_settings import read_mumble_settings
from .config_lock import ConfigLock

from .backup_journal import read_journal
from .config_backup import _read_regular_file, MAX_FILE_SIZE
from .backup_zello_credentials import (
    restore_zello_credentials,
    read_zello_credentials,
    zello_config_username,
    ZelloCredentialError,
)

from .backup_retention import (
    DEFAULT_RETENTION_COUNT,
    plan_snapshot_retention,
    cleanup_rollback_snapshots,
)


@dataclass(frozen=True)
class PreparedRestore:
    """Validated restoration data kept in process memory."""

    target: Path
    application_version: str
    created_at: str
    file_count: int
    total_size: int
    warnings: tuple
    has_mumble_settings: bool
    files: object = field(repr=False, compare=False)

    zello_credentials: object = field(
        default=None,
        repr=False,
        compare=False,
    )


def prepare_backup_restore(source, password, target_dir):
    """Decrypt and inspect a backup without changing its destination."""

    target = Path(target_dir).expanduser()

    blob = read_backup_file(source)

    manifest, archived = open_backup(blob, password)

    from .backup_zello_credentials import validate_zello_archive

    zello_credentials = validate_zello_archive(
        archived
    )

    files, warnings = prepare_restore_files(
        archived, target
    )

    from .backup_validation import validate_backup_contents

    warnings.extend(
        validate_backup_contents(files)
    )

    has_mumble = "native-mumble.ini" in files

    if has_mumble:
        read_mumble_settings(
            files["native-mumble.ini"]
        )

    return PreparedRestore(
        target=target,
        application_version=manifest["application_version"],
        created_at=manifest["created_at"],
        file_count=len(files),
        total_size=sum(len(data) for data in files.values()),
        warnings=tuple(
            MappingProxyType(dict(item))
            for item in warnings
        ),
        has_mumble_settings=has_mumble,
        files=MappingProxyType(dict(files)),
        zello_credentials=zello_credentials,
    )


def restore_preview(prepared):
    """Return descriptive information without configuration secrets."""

    if not isinstance(prepared, PreparedRestore):
        raise BackupError(
            "Keine vorbereitete Wiederherstellung."
        )

    return {
        "application_version": prepared.application_version,
        "created_at": prepared.created_at,
        "file_count": prepared.file_count,
        "total_size": prepared.total_size,
        "profile_count": sum(
            name.startswith("profiles/")
            for name in prepared.files
        ),
        "certificate_file_count": sum(
            name.startswith("mumble_certificates/")
            for name in prepared.files
        ),
        "asset_count": sum(
            name.startswith("assets/")
            for name in prepared.files
        ),
        "has_mumble_settings": prepared.has_mumble_settings,
        "has_zello_credentials": (
            prepared.zello_credentials is not None
        ),
        "warnings": [
            dict(item) for item in prepared.warnings
        ],
    }


def execute_prepared_restore(
    prepared,
    *,
    confirmed=False,
    acknowledge_warnings=False,
    automatic_cleanup=False,
    retention_count=DEFAULT_RETENTION_COUNT,
    restore_zello=False,
    overwrite_zello=False,
    zello_backend=None,
    require_startup_review=False,
):
    """Apply validated files under an exclusive configuration lock.

    This low-level operation is intended for an inactive application
    configuration. External QSettings and keyring restoration require
    a separate coordinated operation.
    """

    if type(require_startup_review) is not bool:
        raise BackupError(
            "Ungueltige Einstellung zur Startsicherung."
        )

    if not isinstance(prepared, PreparedRestore):
        raise BackupError(
            "Keine vorbereitete Wiederherstellung."
        )

    if confirmed is not True:
        raise BackupError(
            "Wiederherstellung wurde nicht bestaetigt."
        )

    if prepared.warnings and acknowledge_warnings is not True:
        raise BackupError(
            "Offene Sicherungshinweise muessen bestaetigt werden."
        )

    if type(automatic_cleanup) is not bool:
        raise BackupError(
            "Ungueltige Einstellung zur automatischen Bereinigung."
        )

    if (
        type(retention_count) is not int
        or not 1 <= retention_count <= 100
    ):
        raise BackupError(
            "Ungueltige Aufbewahrungsanzahl."
        )

    if (
        type(restore_zello) is not bool
        or type(overwrite_zello) is not bool
    ):
        raise BackupError(
            "Ungueltige Zello-Wiederherstellungsoption."
        )

    if overwrite_zello and not restore_zello:
        raise BackupError(
            "Zello-Ueberschreibung ohne Wiederherstellung."
        )

    if restore_zello:
        if prepared.zello_credentials is None:
            raise BackupError(
                "Keine gesicherten Zello-Zugangsdaten vorhanden."
            )

        values = read_zello_credentials(
            prepared.zello_credentials
        )

        username = zello_config_username(
            prepared.files["config.json"]
        )

        if values["username"] != username:
            raise BackupError(
                "Zello-Benutzerzuordnung stimmt nicht ueberein."
            )

        # The real keyring is shared with older installations.
        # Custom configurations may only use an injected backend.
        standard_target = (
            Path.home() / ".config" / "funkgateway-ui"
        )

        if (
            zello_backend is None
            and prepared.target != standard_target
        ):
            raise BackupError(
                "Zello-Schluesselbundimport fuer separate "
                "Konfigurationen gesperrt."
            )

    with ConfigLock(prepared.target) as lock:

        from .backup_validation import validate_backup_contents

        current_warnings = validate_backup_contents(
            prepared.files
        )

        known_warnings = [
            dict(item) for item in prepared.warnings
        ]

        if any(
            warning not in known_warnings
            for warning in current_warnings
        ):
            raise BackupError(
                "Neue Zertifikatshinweise. "
                "Wiederherstellung erneut vorbereiten."
            )

        if current_warnings and acknowledge_warnings is not True:
            raise BackupError(
                "Zertifikatshinweise muessen bestaetigt werden."
            )

        if prepared.has_mumble_settings:
            read_mumble_settings(
                prepared.files["native-mumble.ini"]
            )

        if require_startup_review:
            from .backup_startup_guard import (
                activate_startup_guard,
            )

            if read_journal(prepared.target) is not None:
                raise BackupError(
                    "Vorherige Wiederherstellung "
                    "noch nicht abgeschlossen."
                )

            guard_status = activate_startup_guard(
                prepared.target,
                lock,
            )

            if guard_status not in (
                "activated",
                "already_active",
            ):
                raise BackupError(
                    "Startsicherung nicht bestaetigt."
                )

        result = restore_transaction(
            dict(prepared.files),
            prepared.target,
            confirmed=True,
        )

        if require_startup_review:
            result["startup_review_required"] = True

        if restore_zello:
            try:
                if read_journal(prepared.target) is not None:
                    raise ZelloCredentialError(
                        "Wiederherstellung noch nicht abgeschlossen."
                    )

                current = _read_regular_file(
                    prepared.target / "config.json",
                    MAX_FILE_SIZE,
                )

                if current != prepared.files["config.json"]:
                    raise ZelloCredentialError(
                        "Hauptkonfiguration wurde veraendert."
                    )

                status = restore_zello_credentials(
                    prepared.zello_credentials,
                    confirmed=True,
                    overwrite=overwrite_zello,
                    expected_username=zello_config_username(
                        current
                    ),
                    backend=zello_backend,
                )

                result["zello"] = {
                    "status": status,
                }

            except ZelloCredentialError as exc:
                result["zello"] = {
                    "status": "warning",
                    "message": str(exc),
                }

            except Exception:
                result["zello"] = {
                    "status": "warning",
                    "message": (
                        "Zello-Zugangsdaten konnten nicht "
                        "sicher wiederhergestellt werden."
                    ),
                }

        if not automatic_cleanup:
            return result

        # The restore has already completed successfully.
        # Cleanup must never undo or invalidate its result.
        try:
            plan = plan_snapshot_retention(
                prepared.target,
                lock,
                keep=retention_count,
            )

            current_snapshot = (
                result["rollback_directory"].name
            )

            # Protect the new snapshot even if the system clock
            # has moved backwards.
            current_retained = any(
                record["name"] == current_snapshot
                and record["status"] == "COMMITTED"
                for record in plan["retained"]
            )

            if plan["blocked"] or not current_retained:
                result["cleanup"] = {
                    "status": "skipped",
                    "reason": "current_snapshot_not_protected",
                }

                return result

            cleanup = cleanup_rollback_snapshots(
                prepared.target,
                lock,
                keep=retention_count,
                confirmed=True,
            )

            if cleanup["errors"]:
                status = "warning"
            elif cleanup["blocked"]:
                status = "skipped"
            else:
                status = "completed"

            result["cleanup"] = {
                **cleanup,
                "status": status,
            }

        except Exception:
            # Do not expose configuration secrets in diagnostics.
            result["cleanup"] = {
                "status": "warning",
                "reason": "cleanup_failed",
            }

        return result
