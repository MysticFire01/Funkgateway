"""Hardware-free graphical editor for restored settings."""

from PySide6.QtCore import Qt

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .backup_guard_dialog import (
    read_review_configuration,
    format_review_value,
)

from .backup_guard_editor import (
    EDITABLE_FIELDS,
    CHOICE_FIELDS,
    INTEGER_FIELDS,
    BOOLEAN_FIELDS,
    TEXT_FIELDS,
    validate_setting,
    save_guarded_settings,
)


FIELD_GROUPS = (
    (
        "Betriebsart / PTT",
        (
            ("operating_mode", "Betriebsart"),
            ("ptt_method", "PTT-Verfahren"),
            ("com_port", "COM-/USB-Port"),
            ("com_line", "Steuerleitung"),
            ("cm_dev", "CM108-/CM119-Gerät"),
            ("gpio_chip", "GPIO-Chip"),
            ("gpio_line", "GPIO-Leitung"),
            ("invert", "PTT invertieren"),
            ("lead", "PTT-Vorlauf (ms)"),
            ("tot", "Maximale Sendezeit (s)"),
        ),
    ),
    (
        "Audio",
        (
            ("rx_source", "RX-Audioquelle"),
            ("target_sink", "TX-Audioausgang"),
            ("pc_parrot_input", "PC-Audioeingang"),
            ("pc_parrot_output", "PC-Audioausgang"),
            ("voip_parrot_input", "VoIP-Papagei-Eingang"),
            ("voip_parrot_expert_source", "Experten-Audioquelle"),
        ),
    ),
    (
        "Hardware-Ports",
        (
            ("pc_hw_port", "PC-Hardware-Port"),
            ("pc_hw_port_enable", "PC-Hardware-Port aktiv"),
            ("pc_hw_port_restore", "PC-Port automatisch setzen"),
            ("pc_hw_port_watchdog", "PC-Port-Watchdog"),
            ("rx_hw_port", "RX-Hardware-Port"),
            ("rx_hw_port_enable", "RX-Hardware-Port aktiv"),
            ("rx_hw_port_restore", "RX-Port automatisch setzen"),
            ("rx_hw_port_watchdog", "RX-Port-Watchdog"),
        ),
    ),
    (
        "Automatik",
        (
            ("parrot_enabled", "Funk-Papagei"),
            ("parrot_beacon_enabled", "Papagei-Bake"),
            ("voip_parrot_enabled", "VoIP-Papagei"),
            ("voip_parrot_auto_route", "VoIP-Autorouting"),
            ("update_check_start", "Updateprüfung beim Start"),
            ("update_auto_install", "Automatische Updateinstallation"),
        ),
    ),
)


MODE_LABELS = {
    "gateway": "Funk-Gateway",
    "pc": "PC-User",
    "radio_parrot": "Funk-Papagei",
    "voip_parrot": "VoIP-Papagei",
}


class BackupGuardEditorDialog(QDialog):

    def __init__(self, target, lock, parent=None):
        super().__init__(parent)

        self.target = target
        self.lock = lock
        self.saved = False
        self.controls = {}

        self.setWindowTitle(
            "FunkGateway – Geschützte Einrichtung"
        )

        self.resize(820, 650)

        layout = QVBoxLayout(self)

        intro = QLabel(
            "Wählen Sie ausdrücklich die Einstellungen aus, "
            "die Sie ändern möchten. Nicht ausgewählte Felder "
            "bleiben unverändert. Es werden keine Geräte "
            "geöffnet und keine Funkverbindungen gestartet."
        )

        intro.setWordWrap(True)
        layout.addWidget(intro)

        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)

        self.status = QLabel(
            "Startsicherung bleibt aktiv."
        )

        self.status.setTextFormat(
            Qt.TextFormat.PlainText
        )

        self.status.setWordWrap(True)
        layout.addWidget(self.status)

        actions = QHBoxLayout()

        self.cancel_btn = QPushButton("Abbrechen")
        self.cancel_btn.clicked.connect(self.reject)

        self.save_btn = QPushButton(
            "Änderungen sicher speichern"
        )

        self.save_btn.clicked.connect(self.save_changes)
        self.save_btn.setEnabled(False)

        actions.addWidget(self.cancel_btn)
        actions.addWidget(self.save_btn)

        layout.addLayout(actions)

        try:
            configuration = read_review_configuration(
                self.target
            )

            for title, fields in FIELD_GROUPS:
                self._build_group(
                    title,
                    fields,
                    configuration,
                )

        except Exception:
            self.controls.clear()
            self.tabs.clear()
            self.status.setText(
                "Konfiguration konnte nicht sicher gelesen werden."
            )

    def _build_group(self, title, fields, configuration):
        page = QWidget()
        form = QFormLayout(page)

        for name, label in fields:
            present = name in configuration
            value = configuration.get(name)

            widget = self._create_editor(name, value)

            enabled = QCheckBox("Ändern")
            enabled.setChecked(False)

            widget.setEnabled(False)

            row = QWidget()
            line = QHBoxLayout(row)
            line.setContentsMargins(0, 0, 0, 0)
            line.addWidget(enabled)
            line.addWidget(widget, 1)

            current = QLabel(
                "Gespeichert: "
                + (
                    format_review_value(value)
                    if present
                    else "Nicht vorhanden"
                )
            )

            current.setTextFormat(
                Qt.TextFormat.PlainText
            )

            current.setWordWrap(True)

            field_box = QWidget()
            field_layout = QVBoxLayout(field_box)
            field_layout.setContentsMargins(0, 0, 0, 0)
            field_layout.addWidget(current)
            field_layout.addWidget(row)

            form.addRow(label + ":", field_box)

            self.controls[name] = (
                enabled,
                widget,
            )

            enabled.toggled.connect(
                widget.setEnabled
            )

            enabled.toggled.connect(
                self._update_controls
            )

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(page)

        self.tabs.addTab(scroll, title)

    def _create_editor(self, name, value):
        try:
            validate_setting(name, value)
            valid = True

        except Exception:
            valid = False

        if name in CHOICE_FIELDS:
            widget = QComboBox()

            widget.addItem(
                "Bitte ausdrücklich auswählen",
                None,
            )

            for choice in CHOICE_FIELDS[name]:
                widget.addItem(
                    MODE_LABELS.get(choice, choice),
                    choice,
                )

            if valid:
                widget.setCurrentIndex(
                    widget.findData(value)
                )

            return widget

        if name in BOOLEAN_FIELDS:
            widget = QComboBox()

            widget.addItem(
                "Bitte auswählen",
                None,
            )

            widget.addItem("Nein", False)
            widget.addItem("Ja", True)

            if valid:
                widget.setCurrentIndex(
                    2 if value else 1
                )

            return widget

        if name in INTEGER_FIELDS:
            minimum, maximum = INTEGER_FIELDS[name]

            widget = QSpinBox()

            # Reserve a distinct value for an unset field.
            widget.setRange(minimum - 1, maximum)

            widget.setSpecialValueText(
                "Bitte Wert wählen"
            )

            widget.setValue(
                value if valid else minimum - 1
            )

            return widget

        if name in TEXT_FIELDS:
            widget = QLineEdit()
            widget.setMaxLength(1024)

            if valid:
                widget.setText(value)

            return widget

        raise ValueError(
            "Unbekanntes Konfigurationsfeld."
        )

    def _update_controls(self, *args):
        self.save_btn.setEnabled(
            any(
                checkbox.isChecked()
                for checkbox, _ in self.controls.values()
            )
            and not self.saved
        )

    def collect_changes(self):
        changes = {}

        for name, (enabled, widget) in self.controls.items():
            if not enabled.isChecked():
                continue

            if isinstance(widget, QComboBox):
                value = widget.currentData()

            elif isinstance(widget, QSpinBox):
                value = widget.value()

            elif isinstance(widget, QLineEdit):
                value = widget.text()

            else:
                raise ValueError(
                    "Unbekanntes Eingabefeld."
                )

            changes[name] = validate_setting(
                name,
                value,
            )

        return changes

    def save_changes(self):
        if self.saved:
            return

        try:
            changes = self.collect_changes()

        except Exception:
            self.status.setText(
                "Mindestens ein ausgewählter Wert ist ungültig. "
                "Bitte überprüfen Sie Ihre Eingaben."
            )
            return

        if not changes:
            return

        answer = QMessageBox.question(
            self,
            "Einstellungen speichern",
            f"{len(changes)} ausgewählte Einstellungen speichern?"
            "\n\n"
            "Die Startsicherung bleibt aktiv. "
            "Es wird keine Hardware initialisiert.",
            QMessageBox.StandardButton.Yes
            | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )

        if answer != QMessageBox.StandardButton.Yes:
            return

        try:
            result = save_guarded_settings(
                self.target,
                self.lock,
                changes,
                confirmed=True,
            )

            if result["status"] not in (
                "saved",
                "unchanged",
            ):
                raise ValueError(
                    "Speicherung nicht bestätigt."
                )

        except Exception:
            self.status.setText(
                "Speicherung konnte nicht sicher bestätigt "
                "werden. Die Startsicherung bleibt aktiv."
            )
            return

        self.saved = True
        self._update_controls()

        super().accept()

    def accept(self):
        self.save_changes()
