"""Headless tests for the hardware-free startup review."""

import ast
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

from funkgateway.backup_guard_dialog import (
    BackupGuardDialog,
    GuardReviewError,
    read_review_configuration,
    build_review_text,
    format_review_value,
)


class BackupGuardDialogTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.root = Path(self.temp.name)
        self.root.chmod(0o700)

        self.config = self.root / "config.json"

        self.data = {
            "operating_mode": "gateway",
            "pc_hw_port_watchdog": True,
            "voip_parrot_enabled": False,
            "ts_api_key": "artificial-api-secret",
            "dtmf_totp_secret": "artificial-totp-secret",
            "zello": {
                "password": "artificial-password",
            },
        }

        self.config.write_text(
            json.dumps(self.data),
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
        dialog = BackupGuardDialog(
            self.root,
            self.lock,
        )

        self.addCleanup(dialog.deleteLater)

        return dialog

    def approve(self, dialog, answer):
        dialog.confirmation.setChecked(True)

        with patch.object(
            QMessageBox,
            "question",
            return_value=answer,
        ):
            dialog.approve_release()

    def test_configuration_read(self):
        self.assertEqual(
            read_review_configuration(self.root),
            self.data,
        )

    def test_operating_mode_displayed(self):
        text = build_review_text(self.data)

        self.assertIn("Betriebsart: gateway", text)

    def test_secret_values_not_displayed(self):
        text = build_review_text(self.data)

        self.assertNotIn("artificial-api-secret", text)
        self.assertNotIn("artificial-totp-secret", text)
        self.assertNotIn("artificial-password", text)

    def test_missing_value(self):
        self.assertEqual(
            format_review_value(None),
            "Nicht angegeben",
        )

    def test_boolean_values(self):
        self.assertEqual(format_review_value(True), "Ja")
        self.assertEqual(format_review_value(False), "Nein")

    def test_control_characters_removed(self):
        self.assertEqual(
            format_review_value("a\nb"),
            "a b",
        )

    def test_complex_value_not_displayed(self):
        text = format_review_value({
            "password": "artificial-secret",
        })

        self.assertNotIn("artificial-secret", text)

    def test_invalid_configuration_rejected(self):
        self.config.write_bytes(b"invalid JSON")

        with self.assertRaises(GuardReviewError):
            read_review_configuration(self.root)

    def test_missing_configuration_rejected(self):
        self.config.unlink()

        with self.assertRaises(GuardReviewError):
            read_review_configuration(self.root)

    def test_release_disabled_initially(self):
        dialog = self.dialog()

        self.assertTrue(dialog.review_valid)
        self.assertFalse(dialog.release_btn.isEnabled())

    def test_checkbox_enables_release(self):
        dialog = self.dialog()
        dialog.confirmation.setChecked(True)

        self.assertTrue(dialog.release_btn.isEnabled())

    def test_accept_without_confirmation_is_blocked(self):
        dialog = self.dialog()

        dialog.accept()

        self.assertFalse(dialog.released)
        self.assertTrue(startup_guard_active(self.root))

    def test_rejected_confirmation_keeps_guard(self):
        dialog = self.dialog()

        self.approve(
            dialog,
            QMessageBox.StandardButton.No,
        )

        self.assertFalse(dialog.released)
        self.assertTrue(startup_guard_active(self.root))

    def test_explicit_approval_removes_guard(self):
        dialog = self.dialog()

        self.approve(
            dialog,
            QMessageBox.StandardButton.Yes,
        )

        self.assertTrue(dialog.released)
        self.assertFalse(startup_guard_active(self.root))

    def test_guarded_exit_keeps_marker(self):
        dialog = self.dialog()

        dialog.reject()

        self.assertTrue(startup_guard_active(self.root))

    def test_invalid_configuration_blocks_release(self):
        self.config.write_bytes(b"invalid")

        dialog = self.dialog()

        self.assertFalse(dialog.review_valid)
        self.assertFalse(dialog.release_btn.isEnabled())

    def test_release_failure_keeps_guard(self):
        dialog = self.dialog()

        with patch(
            "funkgateway.backup_guard_dialog.release_startup_guard",
            side_effect=RuntimeError("test failure"),
        ):
            self.approve(
                dialog,
                QMessageBox.StandardButton.Yes,
            )

        self.assertFalse(dialog.released)
        self.assertFalse(dialog.release_btn.isEnabled())
        self.assertTrue(startup_guard_active(self.root))

    def test_review_and_release_preserve_config(self):
        original = self.config.read_bytes()

        dialog = self.dialog()

        self.approve(
            dialog,
            QMessageBox.StandardButton.Yes,
        )

        self.assertEqual(
            self.config.read_bytes(),
            original,
        )

    def test_no_operating_component_imports(self):
        source = Path(
            "funkgateway/backup_guard_dialog.py"
        ).read_text(encoding="utf-8")

        tree = ast.parse(source)

        for node in ast.walk(tree):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                statement = ast.unparse(node).lower()

                for forbidden in (
                    "main_window",
                    "integrations",
                    "serial",
                    "pyaudio",
                    "sounddevice",
                    "subprocess",
                ):
                    self.assertNotIn(
                        forbidden,
                        statement,
                    )


if __name__ == "__main__":
    unittest.main()
