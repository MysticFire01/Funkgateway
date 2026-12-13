"""Background execution of encrypted configuration exports."""

from pathlib import Path

from PySide6.QtCore import QThread, Signal

from .backup_dialog import BackupDialogOptions
from .config_backup import (
    BackupError,
    create_backup,
    encrypt_backup_snapshot,
)

from types import MappingProxyType
from .backup_storage import write_backup_file


class BackupExportWorker(QThread):

    succeeded = Signal(object)
    failed = Signal(str)
    phase_changed = Signal(str)

    def __init__(
        self,
        config_dir,
        options,
        version,
        parent=None,
        *,
        zello_backend=None,
        snapshot=None,
    ):
        super().__init__(parent)

        if not isinstance(options, BackupDialogOptions):
            raise TypeError("Invalid backup options")

        self.config_dir = Path(config_dir)
        self._options = options
        self.version = str(version)
        self._zello_backend = zello_backend

        self._snapshot = (
            MappingProxyType(dict(snapshot))
            if snapshot is not None
            else None
        )

    def run(self):
        options = self._options

        if options is None:
            self.failed.emit(
                "Keine Sicherungsoptionen vorhanden."
            )
            return

        report = {}

        def receive_report(values):
            report.update(values)

            self.phase_changed.emit(
                "Sicherungsarchiv wird verschlüsselt ..."
            )

        try:
            self.phase_changed.emit(
                "Konfiguration und Dateien werden geprüft ..."
            )

            if self._snapshot is not None:
                blob = encrypt_backup_snapshot(
                    self._snapshot,
                    options.password,
                    self.version,
                    report_callback=receive_report,
                )

            else:
                blob = create_backup(
                    self.config_dir,
                    options.password,
                    self.version,
                    include_assets=True,
                    include_zello=options.include_zello,
                    zello_backend=self._zello_backend,
                    report_callback=receive_report,
                )

            self.phase_changed.emit(
                "Sicherungsdatei wird geschrieben ..."
            )

            write_backup_file(
                options.destination,
                blob,
                overwrite=options.overwrite,
            )

            report["destination"] = str(
                options.destination
            )

            report["encrypted_size"] = len(blob)
            report["zello_requested"] = options.include_zello

        except BackupError:
            self.failed.emit(
                "Die Sicherung konnte nicht sicher erstellt "
                "oder gespeichert werden. Bitte Konfiguration, "
                "Dateien und Speicherort prüfen."
            )

        except Exception:
            self.failed.emit(
                "Unerwarteter Fehler bei der Datensicherung."
            )

        else:
            self.succeeded.emit(report)

        finally:
            self._options = None
            self._zello_backend = None
            self._snapshot = None
