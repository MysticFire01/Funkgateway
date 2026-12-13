"""Headless tests for the guarded graphical editor."""

import json
import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch

from PySide6.QtWidgets import (
    QApplication,
    QMessageBox,
)

from funkgateway.config_lock import ConfigLock

from funkgateway.backup_startup_guard import (
    activate_startup_guard,
    startup_guard_active,
)

from funkgateway.backup_guard_editor import (
    EDITABLE_FIELDS,
    GuardEditorError,
)

from funkgateway.backup_guard_editor_dialog import (
    BackupGuardEditorDialog,
    FIELD_GROUPS,
)

from funkgateway.backup_guard_dialog import (
    BackupGuardDialog,
)


class BackupGuardEditorDialogTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = (
            QApplication.instance()
            or QApplication([])
        )

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.root = Path(self.temp.name)
        self.root.chmod(0o700)

        self.config = self.root / "config.json"

        self.original = {
            "operating_mode": "gateway",
            "ptt_method": "Testmodus",
            "com_port": "/dev/ttyUSB0",
            "com_line": "RTS",
            "invert": False,
            "lead": 250,
            "tot": 180,
            "ts_api_key": "artificial-secret",
            "unknown_setting": {"keep": True},
        }

        self.config.write_text(
            json.dumps(self.original),
            encoding="utf-8",
        )

        self.lock = ConfigLock(self.root)
        self.lock.acquire()

        self.addCleanup(self.lock.release)

        activate_startup_guard(
            self.root,
            self.lock,
        )

    def dialog(self):
        dialog = BackupGuardEditorDialog(
            self.root,
            self.lock,
        )

        self.addCleanup(dialog.deleteLater)

        return dialog

    def read(self):
        return json.loads(
            self.config.read_text(
                encoding="utf-8"
            )
        )

    def approve(self, dialog, answer=None):
        if answer is None:
            answer = QMessageBox.StandardButton.Yes

        with patch.object(
            QMessageBox,
            "question",
            return_value=answer,
        ):
            dialog.save_changes()

    def test_all_fields_available(self):
        dialog = self.dialog()

        self.assertEqual(
            set(dialog.controls),
            set(EDITABLE_FIELDS),
        )

    def test_no_duplicate_fields(self):
        fields = [
            name
            for _, group in FIELD_GROUPS
            for name, _ in group
        ]

        self.assertEqual(
            len(fields),
            len(set(fields)),
        )

    def test_initial_save_disabled(self):
        dialog = self.dialog()

        self.assertFalse(
            dialog.save_btn.isEnabled()
        )

    def test_initial_changes_empty(self):
        self.assertEqual(
            self.dialog().collect_changes(),
            {},
        )

    def test_secret_fields_not_available(self):
        dialog = self.dialog()

        self.assertNotIn(
            "ts_api_key",
            dialog.controls,
        )

    def test_existing_choice_preserved(self):
        dialog = self.dialog()

        _, widget = dialog.controls[
            "operating_mode"
        ]

        self.assertEqual(
            widget.currentData(),
            "gateway",
        )

    def test_only_selected_fields_collected(self):
        dialog = self.dialog()

        checkbox, widget = dialog.controls["com_port"]

        checkbox.setChecked(True)
        widget.setText("/dev/ttyUSB1")

        self.assertEqual(
            dialog.collect_changes(),
            {"com_port": "/dev/ttyUSB1"},
        )

    def test_missing_boolean_requires_selection(self):
        dialog = self.dialog()

        checkbox, _ = dialog.controls[
            "update_auto_install"
        ]

        checkbox.setChecked(True)

        with self.assertRaises(GuardEditorError):
            dialog.collect_changes()

    def test_missing_integer_requires_value(self):
        dialog = self.dialog()

        checkbox, _ = dialog.controls["gpio_line"]

        checkbox.setChecked(True)

        with self.assertRaises(GuardEditorError):
            dialog.collect_changes()

    def test_selected_boolean_saved(self):
        dialog = self.dialog()

        checkbox, widget = dialog.controls["invert"]

        checkbox.setChecked(True)
        widget.setCurrentIndex(2)

        self.approve(dialog)

        self.assertTrue(dialog.saved)
        self.assertIs(self.read()["invert"], True)

    def test_selected_device_saved(self):
        dialog = self.dialog()

        checkbox, widget = dialog.controls["com_port"]

        checkbox.setChecked(True)
        widget.setText("/dev/ttyUSB1")

        self.approve(dialog)

        self.assertEqual(
            self.read()["com_port"],
            "/dev/ttyUSB1",
        )

    def test_confirmation_rejected(self):
        dialog = self.dialog()

        checkbox, widget = dialog.controls["com_port"]

        checkbox.setChecked(True)
        widget.setText("/dev/ttyUSB1")

        self.approve(
            dialog,
            QMessageBox.StandardButton.No,
        )

        self.assertFalse(dialog.saved)
        self.assertEqual(self.read(), self.original)

    def test_cancel_does_not_save(self):
        dialog = self.dialog()

        checkbox, widget = dialog.controls["com_port"]

        checkbox.setChecked(True)
        widget.setText("/dev/ttyUSB1")

        dialog.reject()

        self.assertEqual(self.read(), self.original)

    def test_save_preserves_secrets_and_guard(self):
        dialog = self.dialog()

        checkbox, widget = dialog.controls["lead"]

        checkbox.setChecked(True)
        widget.setValue(350)

        self.approve(dialog)

        self.assertEqual(
            self.read()["ts_api_key"],
            self.original["ts_api_key"],
        )

        self.assertEqual(
            self.read()["unknown_setting"],
            self.original["unknown_setting"],
        )

        self.assertTrue(
            startup_guard_active(self.root)
        )

    def test_invalid_configuration_blocks_save(self):
        self.config.write_bytes(b"invalid JSON")

        dialog = self.dialog()

        self.assertFalse(
            dialog.save_btn.isEnabled()
        )

        self.assertEqual(dialog.controls, {})

    def test_save_failure_keeps_guard(self):
        dialog = self.dialog()

        checkbox, widget = dialog.controls["lead"]

        checkbox.setChecked(True)
        widget.setValue(350)

        with patch(
            "funkgateway.backup_guard_editor_dialog."
            "save_guarded_settings",
            side_effect=RuntimeError("test failure"),
        ):
            self.approve(dialog)

        self.assertFalse(dialog.saved)

        self.assertTrue(
            startup_guard_active(self.root)
        )

    def test_review_contains_editor_button(self):
        dialog = BackupGuardDialog(
            self.root,
            self.lock,
        )

        self.addCleanup(dialog.deleteLater)

        self.assertTrue(
            dialog.edit_btn.isEnabled()
        )

    def test_editor_resets_operating_approval(self):
        dialog = BackupGuardDialog(
            self.root,
            self.lock,
        )

        self.addCleanup(dialog.deleteLater)

        dialog.confirmation.setChecked(True)

        with patch(
            "funkgateway.backup_guard_editor_dialog."
            "BackupGuardEditorDialog"
        ):
            dialog.open_guard_editor()

        self.assertFalse(
            dialog.confirmation.isChecked()
        )

        self.assertFalse(
            dialog.release_btn.isEnabled()
        )

        self.assertTrue(
            startup_guard_active(self.root)
        )


if __name__ == "__main__":
    unittest.main()
