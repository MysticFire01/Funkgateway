"""Hardware-free review dialog for restored configurations."""

import json

from pathlib import Path

from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QHBoxLayout,
)

from PySide6.QtCore import Qt

from .config_backup import (
    BackupError,
    MAX_FILE_SIZE,
    _read_regular_file,
    _unique_json_object,
)

from .backup_startup_guard import (
    startup_guard_active,
    release_startup_guard,
)


REVIEW_FIELDS = (
    ("operating_mode", "Betriebsart"),
    ("ptt_method", "PTT-Verfahren"),
    ("com_port", "COM-/USB-Port"),
    ("com_line", "PTT-Steuerleitung"),
    ("cm_dev", "CM108-/CM119-Gerät"),
    ("gpio_chip", "GPIO-Chip"),
    ("gpio_line", "GPIO-Leitung"),
    ("invert", "PTT invertiert"),
    ("lead", "PTT-Vorlauf (ms)"),
    ("tot", "Maximale Sendezeit (s)"),
    ("rx_source", "RX-Audioquelle"),
    ("target_sink", "TX-Audioausgang"),
    ("voip_parrot_expert_source", "Experten-Audioquelle"),
    ("pc_parrot_input", "PC-Audioeingang"),
    ("pc_parrot_output", "PC-Audioausgang"),
    ("pc_hw_port_enable", "PC-Hardware-Port aktiviert"),
    ("pc_hw_port", "PC-Hardware-Port"),
    ("pc_hw_port_restore", "PC-Port automatisch setzen"),
    ("pc_hw_port_watchdog", "PC-Port-Watchdog"),
    ("rx_hw_port_enable", "RX-Hardware-Port aktiviert"),
    ("rx_hw_port", "RX-Hardware-Port"),
    ("rx_hw_port_restore", "RX-Port automatisch setzen"),
    ("rx_hw_port_watchdog", "RX-Port-Watchdog"),
    ("voip_parrot_enabled", "VoIP-Papagei aktiviert"),
    ("voip_parrot_input", "VoIP-Papagei-Eingang"),
    ("voip_parrot_auto_route", "VoIP-Autorouting"),
    ("parrot_enabled", "Funk-Papagei aktiviert"),
    ("parrot_beacon_enabled", "Papagei-Bake aktiviert"),
    ("update_check_start", "Automatische Updateprüfung"),
    ("update_auto_install", "Automatische Updateinstallation"),
)


class GuardReviewError(BackupError):
    """Restored configuration could not be reviewed."""


def read_review_configuration(target):
    """Read configuration without initializing operating components."""

    path = Path(target) / "config.json"

    try:
        payload = _read_regular_file(
            path,
            MAX_FILE_SIZE,
        )

        data = json.loads(
            payload.decode("utf-8"),
            object_pairs_hook=_unique_json_object,
        )

        if not isinstance(data, dict):
            raise ValueError()

    except (
        BackupError,
        ValueError,
        OSError,
        UnicodeError,
        RecursionError,
    ):
        raise GuardReviewError(
            "Die wiederhergestellte Konfiguration "
            "konnte nicht sicher gelesen werden."
        ) from None

    return data


def format_review_value(value):
    if value is None:
        return "Nicht angegeben"

    if type(value) is bool:
        return "Ja" if value else "Nein"

    if type(value) in (str, int, float):
        text = str(value)

        return "".join(
            char if char.isprintable() else " "
            for char in text
        )[:300]

    return "Komplexer Wert – nicht dargestellt"


def build_review_text(data):
    """Display only explicitly allowed operational settings."""

    lines = [
        "Wiederhergestellte Betriebseinstellungen",
        "",
    ]

    for key, label in REVIEW_FIELDS:
        lines.append(
            f"{label}: "
            + format_review_value(data.get(key))
        )

    lines.extend([
        "",
        "Diese Übersicht zeigt ausgewählte Einstellungen.",
        "Sie ersetzt keine vollständige Prüfung der "
        "Hardware- und PTT-Konfiguration.",
        "",
        "Zugangsdaten, PINs, Tokens und andere "
        "Authentifizierungsdaten werden nicht angezeigt.",
    ])

    return "\n".join(lines)


class BackupGuardDialog(QDialog):

    def __init__(
        self,
        target,
        lock,
        parent=None,
    ):
        super().__init__(parent)

        self.target = Path(target)
        self.lock = lock

        self.released = False
        self.review_valid = False

        self.setWindowTitle(
            "FunkGateway – Geschützter Start"
        )

        self.resize(720, 680)

        layout = QVBoxLayout(self)

        title = QLabel(
            "<h2>Sicherheitsmodus nach Wiederherstellung</h2>"
        )

        title.setWordWrap(True)
        layout.addWidget(title)

        intro = QLabel(
            "Die normale Betriebsinitialisierung ist gesperrt. "
            "Dieses Fenster startet keine Funk-, Audio-, "
            "PTT- oder VoIP-Komponenten."
        )

        intro.setWordWrap(True)
        layout.addWidget(intro)

        location = QLabel(str(self.target))

        location.setTextFormat(
            Qt.TextFormat.PlainText
        )

        location.setWordWrap(True)
        layout.addWidget(location)

        self.review = QPlainTextEdit()
        self.review.setReadOnly(True)

        layout.addWidget(self.review, 1)

        notice = QLabel(
            "Prüfen Sie insbesondere die Audioanschlüsse, "
            "PTT-Schaltlogik, seriellen Schnittstellen, "
            "COS-/RX-Erkennung und automatischen Betriebsfunktionen. "
            "Die Freigabe startet FunkGateway nicht automatisch."
        )

        notice.setWordWrap(True)
        layout.addWidget(notice)

        self.confirmation = QCheckBox(
            "Ich bestätige die Betriebsfreigabe und "
            "übernehme die Verantwortung für die "
            "Prüfung der Hardwarezuordnungen."
        )

        self.confirmation.toggled.connect(
            self._update_controls
        )

        layout.addWidget(self.confirmation)

        self.status = QLabel()

        self.status.setTextFormat(
            Qt.TextFormat.PlainText
        )

        self.status.setWordWrap(True)

        layout.addWidget(self.status)

        actions = QHBoxLayout()

        self.edit_btn = QPushButton(
            "Einstellungen bearbeiten"
        )

        self.edit_btn.clicked.connect(
            self.open_guard_editor
        )

        actions.addWidget(self.edit_btn)

        self.exit_btn = QPushButton(
            "Geschützt beenden"
        )

        self.exit_btn.clicked.connect(
            self.reject
        )

        self.release_btn = QPushButton(
            "Betrieb freigeben und beenden"
        )

        self.release_btn.clicked.connect(
            self.approve_release
        )

        actions.addWidget(self.exit_btn)
        actions.addWidget(self.release_btn)

        layout.addLayout(actions)

        self._load_review()

    def _load_review(self):
        try:
            if not startup_guard_active(self.target):
                raise GuardReviewError(
                    "Keine aktive Startsicherung vorhanden."
                )

            data = read_review_configuration(
                self.target
            )

            self.review.setPlainText(
                build_review_text(data)
            )

            self.review_valid = True

            self.status.setText(
                "Startsicherung aktiv."
            )

        except Exception:
            self.review_valid = False

            self.review.setPlainText(
                "Die Konfiguration konnte nicht "
                "sicher zur Prüfung geöffnet werden."
            )

            self.status.setText(
                "Betriebsfreigabe gesperrt."
            )

        self._update_controls()

    def open_guard_editor(self):
        if not self.review_valid or self.released:
            return

        # Lazy import avoids a circular module dependency.
        from .backup_guard_editor_dialog import (
            BackupGuardEditorDialog,
        )

        self.confirmation.setChecked(False)

        try:
            editor = BackupGuardEditorDialog(
                self.target,
                self.lock,
                self,
            )

            editor.exec()

        finally:
            self.confirmation.setChecked(False)
            self._load_review()

    def _update_controls(self, *args):
        self.edit_btn.setEnabled(
            self.review_valid and not self.released
        )

        self.confirmation.setEnabled(
            self.review_valid
        )

        self.release_btn.setEnabled(
            self.review_valid
            and self.confirmation.isChecked()
            and not self.released
        )

    def approve_release(self):
        if (
            not self.review_valid
            or not self.confirmation.isChecked()
            or self.released
        ):
            return

        answer = QMessageBox.question(
            self,
            "Betriebsfreigabe bestätigen",
            "Die Startsicherung wird entfernt. "
            "Beim nächsten manuellen Start gelten "
            "wieder die gespeicherten Betriebseinstellungen."
            "\n\n"
            "Sind die Hardwarezuordnungen geprüft "
            "und ist der Normalbetrieb freigegeben?",
            QMessageBox.StandardButton.Yes
            | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )

        if answer != QMessageBox.StandardButton.Yes:
            return

        try:
            result = release_startup_guard(
                self.target,
                self.lock,
                confirmed=True,
            )

            if result != "released":
                raise GuardReviewError(
                    "Freigabe nicht bestätigt."
                )

        except Exception:
            self.review_valid = False

            self.status.setText(
                "Die Startsicherung konnte nicht "
                "sicher freigegeben werden. "
                "Bitte FunkGateway geschützt beenden."
            )

            self._update_controls()
            return

        self.released = True
        self._update_controls()

        super().accept()

    def accept(self):
        # Enter and ordinary dialog acceptance must
        # never bypass explicit operating approval.
        self.approve_release()
