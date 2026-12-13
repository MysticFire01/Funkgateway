"""Encrypted backup inspection and restore confirmation dialog."""

from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtCore import QThread
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
)

from .backup_crypto import (
    BackupCryptoError,
    MAX_PASSWORD_BYTES,
)

from .config_backup import BackupError

from .backup_coordinator import (
    PreparedRestore,
    prepare_backup_restore,
    restore_preview,
)

from .backup_messages import format_backup_warning


@dataclass(frozen=True)
class RestoreDialogOptions:
    prepared: PreparedRestore = field(repr=False)
    confirmed: bool = True
    acknowledge_warnings: bool = False
    restore_zello: bool = False
    overwrite_zello: bool = False
    automatic_cleanup: bool = False
    retention_count: int = 3


class BackupRestoreInspectionWorker(QThread):

    def __init__(
        self,
        source,
        password,
        target,
        parent=None,
    ):
        super().__init__(parent)

        self.source = Path(source)
        self.target = Path(target)
        self._password = password
        self.prepared = None
        self.error = ""

    def run(self):
        try:
            self.prepared = prepare_backup_restore(
                self.source,
                self._password,
                self.target,
            )

        except BackupCryptoError:
            self.error = (
                "Falsches Passwort, beschädigtes Archiv "
                "oder nicht unterstützte Sicherungsversion."
            )

        except BackupError:
            self.error = (
                "Die Sicherung konnte nicht sicher "
                "gelesen oder validiert werden."
            )

        except Exception:
            self.error = (
                "Unerwarteter Fehler bei der Archivprüfung."
            )

        finally:
            self._password = None

    def take_prepared(self):
        prepared = self.prepared
        self.prepared = None
        return prepared


class BackupRestoreDialog(QDialog):

    def __init__(
        self,
        target_dir,
        parent=None,
        *,
        allow_zello=True,
    ):
        super().__init__(parent)

        self.target_dir = Path(target_dir)
        self._allow_zello = (
            bool(allow_zello)
            and self.target_dir
            == Path.home() / ".config" / "funkgateway-ui"
        )

        self._worker = None
        self._prepared = None
        self._options = None

        self.setWindowTitle(
            "Verschlüsselte Datensicherung wiederherstellen"
        )

        self.resize(680, 720)

        layout = QVBoxLayout(self)

        intro = QLabel(
            "Wählen Sie eine verschlüsselte "
            "FunkGateway-Sicherung aus. "
            "Das Archiv wird zunächst nur geprüft. "
            "Ihre aktuelle Konfiguration bleibt unverändert."
        )

        intro.setWordWrap(True)
        layout.addWidget(intro)

        form = QFormLayout()

        self.source = QLineEdit()

        self.browse_btn = QPushButton("Durchsuchen …")
        self.browse_btn.clicked.connect(self._browse)

        source_row = QHBoxLayout()
        source_row.addWidget(self.source, 1)
        source_row.addWidget(self.browse_btn)

        form.addRow("Sicherungsdatei:", source_row)

        self.password = QLineEdit()

        self.password.setEchoMode(
            QLineEdit.EchoMode.Password
        )

        form.addRow("Sicherungspasswort:", self.password)

        self.show_password = QCheckBox(
            "Passwort anzeigen"
        )

        self.show_password.toggled.connect(
            self._toggle_password
        )

        form.addRow("", self.show_password)

        layout.addLayout(form)

        self.inspect_btn = QPushButton(
            "Sicherung öffnen und prüfen"
        )

        self.inspect_btn.clicked.connect(
            self.start_inspection
        )

        layout.addWidget(self.inspect_btn)

        self.status = QPlainTextEdit()
        self.status.setReadOnly(True)
        self.status.setMaximumHeight(70)

        layout.addWidget(self.status)

        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)

        self.preview.setPlaceholderText(
            "Hier erscheint die geprüfte Sicherungsvorschau."
        )

        layout.addWidget(self.preview, 1)

        self.options_box = QGroupBox(
            "Wiederherstellungsoptionen"
        )

        options_layout = QVBoxLayout(self.options_box)

        self.restore_zello = QCheckBox(
            "Gesicherte Zello-Zugangsdaten wiederherstellen"
        )

        self.overwrite_zello = QCheckBox(
            "Vorhandene Zello-Schlüsselbunddaten überschreiben"
        )

        self.restore_zello.toggled.connect(
            self._update_controls
        )

        options_layout.addWidget(self.restore_zello)
        options_layout.addWidget(self.overwrite_zello)

        self.automatic_cleanup = QCheckBox(
            "Ältere lokale Rücksetzsicherungen "
            "automatisch bereinigen"
        )

        self.automatic_cleanup.toggled.connect(
            self._update_controls
        )

        options_layout.addWidget(self.automatic_cleanup)

        retention_row = QHBoxLayout()

        retention_row.addWidget(
            QLabel("Abgeschlossene Sicherungen aufbewahren:")
        )

        self.retention_count = QSpinBox()
        self.retention_count.setRange(1, 100)
        self.retention_count.setValue(3)

        retention_row.addWidget(self.retention_count)
        retention_row.addStretch(1)

        options_layout.addLayout(retention_row)

        layout.addWidget(self.options_box)

        notice = QLabel(
            "Für die tatsächliche Wiederherstellung muss "
            "FunkGateway kontrolliert beendet werden. "
            "Der bisherige Dateibestand wird zuvor lokal "
            "gesichert. Diese Rücksetzsicherung ist durch "
            "Dateiberechtigungen geschützt, aber nicht "
            "verschlüsselt."
        )

        notice.setWordWrap(True)
        layout.addWidget(notice)

        self.confirmation = QCheckBox(
            "Ich habe die Vorschau und alle Hinweise "
            "gelesen und bestätige die Wiederherstellung."
        )

        self.confirmation.toggled.connect(
            self._update_controls
        )

        layout.addWidget(self.confirmation)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
        )

        self.restore_btn = buttons.button(
            QDialogButtonBox.StandardButton.Ok
        )

        self.restore_btn.setText(
            "Wiederherstellung bestätigen"
        )

        self.cancel_btn = buttons.button(
            QDialogButtonBox.StandardButton.Cancel
        )

        self.cancel_btn.setText("Abbrechen")

        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout.addWidget(buttons)

        self.source.textChanged.connect(
            self._invalidate_preview
        )

        self.password.textChanged.connect(
            self._invalidate_preview
        )

        self._update_controls()

    def _browse(self):
        from funkgateway.backup_dialog import (
            last_backup_directory,
            remember_backup_directory,
        )

        source, _ = QFileDialog.getOpenFileName(
            self,
            "Verschlüsselte Sicherung auswählen",
            str(last_backup_directory()),
            "FunkGateway-Sicherung (*.fgbackup)",
        )

        if source:
            self.source.setText(source)
            remember_backup_directory(source)

    def _toggle_password(self, visible):
        self.password.setEchoMode(
            QLineEdit.EchoMode.Normal
            if visible
            else QLineEdit.EchoMode.Password
        )

    def _invalidate_preview(self, *args):
        self._prepared = None
        self._options = None
        self.preview.clear()

        self.confirmation.setChecked(False)
        self.restore_zello.setChecked(False)
        self.overwrite_zello.setChecked(False)

        self._update_controls()

    def _update_controls(self, *args):
        busy = self._worker is not None
        ready = self._prepared is not None and not busy

        self.source.setEnabled(not busy)
        self.password.setEnabled(not busy)
        self.browse_btn.setEnabled(not busy)
        self.inspect_btn.setEnabled(not busy)
        self.show_password.setEnabled(not busy)
        self.cancel_btn.setEnabled(not busy)

        self.options_box.setEnabled(ready)

        has_zello = (
            ready
            and self._prepared.zello_credentials is not None
            and self._allow_zello
        )

        self.restore_zello.setEnabled(has_zello)

        if not has_zello:
            self.restore_zello.setChecked(False)

        overwrite_allowed = (
            has_zello and self.restore_zello.isChecked()
        )

        self.overwrite_zello.setEnabled(overwrite_allowed)

        if not overwrite_allowed:
            self.overwrite_zello.setChecked(False)

        self.retention_count.setEnabled(
            ready and self.automatic_cleanup.isChecked()
        )

        self.confirmation.setEnabled(ready)

        self.restore_btn.setEnabled(
            ready and self.confirmation.isChecked()
        )

    def _inspection_inputs(self):
        raw = self.source.text().strip()

        if not raw:
            raise ValueError(
                "Bitte eine Sicherungsdatei auswählen."
            )

        source = Path(raw).expanduser()

        if (
            not source.is_absolute()
            or ".." in source.parts
            or source.suffix.lower() != ".fgbackup"
        ):
            raise ValueError(
                "Bitte eine gültige .fgbackup-Datei auswählen."
            )

        password = self.password.text()

        if not password:
            raise ValueError(
                "Bitte das Sicherungspasswort eingeben."
            )

        if len(password.encode("utf-8")) > MAX_PASSWORD_BYTES:
            raise ValueError(
                "Das eingegebene Passwort ist zu lang."
            )

        return source, password

    def start_inspection(self):
        if self._worker is not None:
            return

        self._invalidate_preview()

        try:
            source, password = self._inspection_inputs()

        except (ValueError, OSError, RuntimeError) as exc:
            self.status.setPlainText(str(exc))
            return

        self._worker = BackupRestoreInspectionWorker(
            source,
            password,
            self.target_dir,
            parent=self,
        )

        self.password.clear()
        self.show_password.setChecked(False)

        self.status.setPlainText(
            "Sicherung wird entschlüsselt und geprüft ..."
        )

        self._worker.finished.connect(
            self._inspection_finished
        )

        self._update_controls()

        try:
            self._worker.start()

        except Exception:
            worker = self._worker
            self._worker = None

            worker._password = None
            worker.deleteLater()

            self.status.setPlainText(
                "Die Archivprüfung konnte nicht gestartet werden."
            )

            self._update_controls()

    def _inspection_finished(self):
        worker = self._worker

        if worker is None:
            return

        if worker.isRunning():
            worker.wait()

        self._worker = None
        prepared = worker.take_prepared()
        error = worker.error

        worker.deleteLater()

        if isinstance(prepared, PreparedRestore) and not error:
            self._show_prepared(prepared)

        else:
            self._invalidate_preview()

            self.status.setPlainText(
                error or "Archivprüfung nicht bestätigt."
            )

        self._update_controls()

    def _show_prepared(self, prepared):
        info = restore_preview(prepared)

        self._prepared = prepared
        self.confirmation.setChecked(False)

        lines = [
            "Sicherungsarchiv erfolgreich geprüft",
            "",
            "Anwendungsversion: "
            + str(info["application_version"]),
            "Sicherungsdatum: "
            + str(info["created_at"]),
            f'Dateien zur Wiederherstellung: {info["file_count"]}',
            f'Datengröße: {info["total_size"] / 1024 / 1024:.2f} MiB',
            f'Gespeicherte Profile: {info["profile_count"]}',
            f'Mumble-Identitäten: {info["certificate_file_count"] // 2}',
            f'Audio- und Bilddateien: {info["asset_count"]}',
            "Native Mumble-Einstellungen: " + (
                "enthalten"
                if info["has_mumble_settings"]
                else "nicht enthalten"
            ),
            "Zello-Zugangsdaten: " + (
                "enthalten"
                if info["has_zello_credentials"]
                else "nicht enthalten"
            ),
            "",
            "Zielverzeichnis:",
            str(prepared.target),
        ]

        if info["has_zello_credentials"] and not self._allow_zello:
            lines.extend([
                "",
                "Der Schlüsselbundimport ist für "
                "diese Installation deaktiviert.",
            ])

        warnings = info["warnings"]

        if warnings:
            lines.extend([
                "",
                f"Sicherungshinweise ({len(warnings)}):",
            ])

            lines.extend(
                "- " + format_backup_warning(warning)
                for warning in warnings
            )

        else:
            lines.extend([
                "",
                "Keine Sicherungshinweise vorhanden.",
            ])

        lines.extend([
            "",
            "Vorhandene Dateien gleichen Namens werden ersetzt.",
            "Weitere lokale Dateien bleiben erhalten.",
            "Hardware-, Audio- und PTT-Zuordnungen müssen "
            "nach der Wiederherstellung überprüft werden.",
        ])

        self.preview.setPlainText("\n".join(lines))

        self.status.setPlainText(
            "Archiv erfolgreich geprüft."
        )

        self._update_controls()

    def accept(self):
        if (
            self._worker is not None
            or self._prepared is None
            or not self.confirmation.isChecked()
        ):
            return

        restore_zello = (
            self.restore_zello.isEnabled()
            and self.restore_zello.isChecked()
        )

        self._options = RestoreDialogOptions(
            prepared=self._prepared,
            confirmed=True,
            acknowledge_warnings=bool(
                self._prepared.warnings
            ),
            restore_zello=restore_zello,
            overwrite_zello=(
                restore_zello
                and self.overwrite_zello.isChecked()
            ),
            automatic_cleanup=(
                self.automatic_cleanup.isChecked()
            ),
            retention_count=self.retention_count.value(),
        )

        self._prepared = None

        self.password.blockSignals(True)
        self.password.clear()
        self.password.blockSignals(False)

        super().accept()

    def reject(self):
        if self._worker is not None:
            return

        self._options = None
        self._prepared = None
        self.password.clear()

        super().reject()

    def closeEvent(self, event):
        if self._worker is not None:
            event.ignore()
            return

        super().closeEvent(event)

    def take_options(self):
        options = self._options
        self._options = None
        return options
