"""Headless tests for the encrypted backup export dialog."""

import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch

from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QLineEdit,
    QMessageBox,
)

from funkgateway.backup_dialog import (
    BackupExportDialog,
)


class BackupExportDialogTests(unittest.TestCase):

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

        self.dialog = BackupExportDialog(
            version="test"
        )

        self.addCleanup(self.dialog.deleteLater)

        self.target = self.root / "backup.fgbackup"

        self.dialog.destination.setText(
            str(self.target)
        )

        self.secret = "artificial-test-passphrase"

        self.dialog.password.setText(
            self.secret
        )

        self.dialog.repeat_password.setText(
            self.secret
        )

    def test_password_hidden_by_default(self):
        self.assertEqual(
            self.dialog.password.echoMode(),
            QLineEdit.EchoMode.Password,
        )

    def test_password_visibility_toggle(self):
        self.dialog.show_password.setChecked(True)

        self.assertEqual(
            self.dialog.password.echoMode(),
            QLineEdit.EchoMode.Normal,
        )

        self.dialog.show_password.setChecked(False)

        self.assertEqual(
            self.dialog.repeat_password.echoMode(),
            QLineEdit.EchoMode.Password,
        )

    def test_zello_disabled_by_default(self):
        self.assertFalse(
            self.dialog.include_zello.isChecked()
        )

    def test_valid_options(self):
        self.dialog.accept()

        options = self.dialog.take_options()

        self.assertEqual(
            self.dialog.result(),
            QDialog.DialogCode.Accepted,
        )

        self.assertEqual(
            options.destination,
            self.target,
        )

        self.assertEqual(
            options.password,
            self.secret,
        )

        self.assertFalse(options.overwrite)

    def test_password_not_in_repr(self):
        self.dialog.accept()

        options = self.dialog.take_options()

        self.assertNotIn(
            self.secret, repr(options)
        )

    def test_options_can_only_be_taken_once(self):
        self.dialog.accept()

        self.assertIsNotNone(
            self.dialog.take_options()
        )

        self.assertIsNone(
            self.dialog.take_options()
        )

    def test_short_password_rejected(self):
        self.dialog.password.setText("short")
        self.dialog.repeat_password.setText("short")

        self.dialog.accept()

        self.assertIsNone(
            self.dialog.take_options()
        )

    def test_mismatched_password_rejected(self):
        self.dialog.repeat_password.setText(
            "different-password"
        )

        self.dialog.accept()

        self.assertIsNone(
            self.dialog.take_options()
        )

    def test_password_fields_cleared_after_accept(self):
        self.dialog.accept()

        self.assertEqual(
            self.dialog.password.text(), ""
        )

        self.assertEqual(
            self.dialog.repeat_password.text(), ""
        )

    def test_cancel_clears_password(self):
        self.dialog.reject()

        self.assertEqual(
            self.dialog.password.text(), ""
        )

        self.assertEqual(
            self.dialog.repeat_password.text(), ""
        )

        self.assertIsNone(
            self.dialog.take_options()
        )

    def test_extension_added(self):
        self.dialog.destination.setText(
            str(self.root / "backup")
        )

        self.dialog.accept()

        self.assertEqual(
            self.dialog.take_options().destination,
            self.target,
        )

    def test_relative_destination_rejected(self):
        self.dialog.destination.setText(
            "relative.fgbackup"
        )

        self.dialog.accept()

        self.assertIsNone(
            self.dialog.take_options()
        )

    def test_missing_directory_rejected(self):
        self.dialog.destination.setText(
            str(
                self.root
                / "missing"
                / "backup.fgbackup"
            )
        )

        self.dialog.accept()

        self.assertIsNone(
            self.dialog.take_options()
        )

    def test_overwrite_rejected_by_default(self):
        self.target.write_bytes(b"existing")

        with patch.object(
            QMessageBox,
            "question",
            return_value=QMessageBox.StandardButton.No,
        ):
            self.dialog.accept()

        self.assertIsNone(
            self.dialog.take_options()
        )

        self.assertEqual(
            self.target.read_bytes(),
            b"existing",
        )

    def test_explicit_overwrite(self):
        self.target.write_bytes(b"existing")

        with patch.object(
            QMessageBox,
            "question",
            return_value=QMessageBox.StandardButton.Yes,
        ):
            self.dialog.accept()

        self.assertTrue(
            self.dialog.take_options().overwrite
        )

        self.assertEqual(
            self.target.read_bytes(),
            b"existing",
        )

    def test_symlink_rejected(self):
        original = self.root / "original"
        original.write_bytes(b"existing")

        self.target.symlink_to(original)

        self.dialog.accept()

        self.assertIsNone(
            self.dialog.take_options()
        )

    def test_explicit_zello_selection(self):
        self.dialog.include_zello.setChecked(True)

        self.dialog.accept()

        self.assertTrue(
            self.dialog.take_options().include_zello
        )

    def test_custom_configuration_can_disable_zello(self):
        dialog = BackupExportDialog(
            allow_zello=False
        )

        self.addCleanup(dialog.deleteLater)

        dialog.destination.setText(str(self.target))
        dialog.password.setText(self.secret)
        dialog.repeat_password.setText(self.secret)

        dialog.include_zello.setChecked(True)
        dialog.accept()

        self.assertFalse(
            dialog.take_options().include_zello
        )

    def test_dialog_does_not_create_backup_file(self):
        self.dialog.accept()

        self.assertFalse(self.target.exists())


if __name__ == "__main__":
    unittest.main()
