"""User interface for encrypted configuration backup options."""

from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QCheckBox,
    QVBoxLayout,
)

from .backup_crypto import (
    MIN_PASSWORD_LENGTH,
    MAX_PASSWORD_BYTES,
)




def last_backup_directory():
    """Return the last existing backup directory."""
    from pathlib import Path
    from funkgateway.constants import CFG_DIR

    try:
        stored = (
            CFG_DIR / "last-backup-directory.txt"
        ).read_text(encoding="utf-8").strip()

        directory = Path(stored)

        if directory.is_absolute() and directory.is_dir():
            return directory

    except (OSError, ValueError):
        pass

    return Path.home()


def remember_backup_directory(filename):
    """Remember a selected directory without modifying backup contents."""
    from pathlib import Path
    from funkgateway.constants import CFG_DIR
    import os
    import tempfile

    temporary = None

    try:
        directory = Path(filename).parent

        if not directory.is_absolute() or not directory.is_dir():
            return False

        fd, temporary = tempfile.mkstemp(
            prefix=".backup-directory-",
            dir=CFG_DIR,
        )

        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(str(directory))

        os.replace(
            temporary,
            CFG_DIR / "last-backup-directory.txt",
        )

        return True

    except (OSError, ValueError):
        return False

    finally:
        if temporary is not None:
            try:
                Path(temporary).unlink(missing_ok=True)
            except OSError:
                pass


@dataclass(frozen=True)
class BackupDialogOptions:
    destination: Path
    password: str = field(repr=False)
    include_zello: bool = False
    overwrite: bool = False


class BackupExportDialog(QDialog):

    def __init__(
        self,
        parent=None,
        *,
        version="",
        allow_zello=True,
    ):
        super().__init__(parent)

        self.setWindowTitle(
            "Verschlüsselte Datensicherung erstellen"
        )

        self.setMinimumWidth(530)
        self._options = None

        layout = QVBoxLayout(self)

        intro = QLabel(
            "<b>Vollständige FunkGateway-Datensicherung</b>"
            "<p>Die Sicherung wird mit AES-256-GCM "
            "verschlüsselt. Bewahren Sie das Passwort "
            "sicher auf. Ohne Passwort ist eine "
            "Wiederherstellung nicht möglich.</p>"
        )

        intro.setWordWrap(True)
        layout.addWidget(intro)

        form = QFormLayout()

        suggested = (
            Path.home()
            / f"FunkGateway-{version}.fgbackup"
        )

        self.destination = QLineEdit(str(suggested))

        browse = QPushButton("Durchsuchen …")
        browse.clicked.connect(self._browse)

        destination_row = QHBoxLayout()
        destination_row.addWidget(self.destination, 1)
        destination_row.addWidget(browse)

        form.addRow("Speicherort:", destination_row)

        self.password = QLineEdit()
        self.repeat_password = QLineEdit()

        for edit in (
            self.password,
            self.repeat_password,
        ):
            edit.setEchoMode(
                QLineEdit.EchoMode.Password
            )

        form.addRow(
            "Sicherungspasswort:",
            self.password,
        )

        form.addRow(
            "Passwort wiederholen:",
            self.repeat_password,
        )

        self.show_password = QCheckBox(
            "Passwort anzeigen"
        )

        self.show_password.toggled.connect(
            self._toggle_password
        )

        form.addRow("", self.show_password)

        layout.addLayout(form)

        hint = QLabel(
            f"Mindestens {MIN_PASSWORD_LENGTH} Zeichen. "
            "Eine längere Passphrase wird empfohlen."
        )

        hint.setWordWrap(True)
        layout.addWidget(hint)

        scope = QGroupBox("Sicherungsumfang")
        scope_layout = QVBoxLayout(scope)

        for text in (
            "Programmeinstellungen und Profile",
            "Mumble-Einstellungen und Zertifikate",
            "Individuelle Audio- und Bilddateien",
        ):
            checkbox = QCheckBox(text)
            checkbox.setChecked(True)
            checkbox.setEnabled(False)
            scope_layout.addWidget(checkbox)

        self.include_zello = QCheckBox(
            "Zello-Zugangsdaten aus dem "
            "System-Schlüsselbund einschließen"
        )

        self.include_zello.setChecked(False)
        self.include_zello.setEnabled(allow_zello)

        scope_layout.addWidget(self.include_zello)

        if not allow_zello:
            hint = QLabel(
                "Der Schlüsselbundexport ist für diese "
                "Konfiguration deaktiviert."
            )
            hint.setWordWrap(True)
            scope_layout.addWidget(hint)

        layout.addWidget(scope)

        self.error_label = QLabel()
        self.error_label.setWordWrap(True)
        layout.addWidget(self.error_label)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
        )

        buttons.button(
            QDialogButtonBox.StandardButton.Ok
        ).setText("Sicherung erstellen")

        buttons.button(
            QDialogButtonBox.StandardButton.Cancel
        ).setText("Abbrechen")

        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout.addWidget(buttons)

    def _browse(self):
        target, _ = QFileDialog.getSaveFileName(
            self,
            "Sicherungsdatei auswählen",
            str(
                last_backup_directory()
                / (
                    Path(self.destination.text()).name
                    or "FunkGateway.fgbackup"
                )
            ),
            "FunkGateway-Sicherung (*.fgbackup)",
        )

        if target:
            self.destination.setText(target)
            remember_backup_directory(target)

    def _toggle_password(self, visible):
        mode = (
            QLineEdit.EchoMode.Normal
            if visible
            else QLineEdit.EchoMode.Password
        )

        self.password.setEchoMode(mode)
        self.repeat_password.setEchoMode(mode)

    def _validate_options(self):
        password = self.password.text()

        if len(password) < MIN_PASSWORD_LENGTH:
            raise ValueError(
                "Das Passwort ist zu kurz."
            )

        if len(password.encode("utf-8")) > MAX_PASSWORD_BYTES:
            raise ValueError(
                "Das Passwort ist zu lang."
            )

        if password != self.repeat_password.text():
            raise ValueError(
                "Die Passwörter stimmen nicht überein."
            )

        raw = self.destination.text().strip()

        if not raw:
            raise ValueError(
                "Bitte einen Speicherort auswählen."
            )

        destination = Path(raw).expanduser()

        if (
            not destination.is_absolute()
            or ".." in destination.parts
        ):
            raise ValueError(
                "Bitte einen absoluten Speicherort auswählen."
            )

        if destination.suffix.lower() != ".fgbackup":
            destination = destination.with_name(
                destination.name + ".fgbackup"
            )

        if not destination.parent.is_dir():
            raise ValueError(
                "Das Zielverzeichnis existiert nicht."
            )

        if any(
            path.is_symlink()
            for path in (
                destination,
                *destination.parents,
            )
        ):
            raise ValueError(
                "Symbolische Verknüpfungen sind "
                "als Sicherungsziel nicht erlaubt."
            )

        if (
            destination.exists()
            and not destination.is_file()
        ):
            raise ValueError(
                "Das Sicherungsziel ist keine Datei."
            )

        return BackupDialogOptions(
            destination=destination,
            password=password,
            include_zello=(
                self.include_zello.isEnabled()
                and self.include_zello.isChecked()
            ),
            overwrite=False,
        )

    def accept(self):
        self._options = None

        try:
            options = self._validate_options()

        except (ValueError, OSError, RuntimeError) as exc:
            self.error_label.setText(str(exc))
            return

        if options.destination.exists():
            answer = QMessageBox.question(
                self,
                "Sicherung überschreiben",
                "Die gewählte Sicherungsdatei existiert "
                "bereits. Soll sie ersetzt werden?",
                QMessageBox.StandardButton.Yes
                | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )

            if answer != QMessageBox.StandardButton.Yes:
                return

            options = BackupDialogOptions(
                destination=options.destination,
                password=options.password,
                include_zello=options.include_zello,
                overwrite=True,
            )

        self._options = options

        self.password.clear()
        self.repeat_password.clear()

        super().accept()

    def reject(self):
        self._options = None
        self.password.clear()
        self.repeat_password.clear()

        super().reject()

    def take_options(self):
        """Return accepted options once, then discard our reference."""
        options = self._options
        self._options = None
        return options
