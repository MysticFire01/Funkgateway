"""Headless tests for backup restoration preview."""

import tempfile
import unittest

from pathlib import Path
from types import MappingProxyType
from unittest.mock import patch, Mock

from PySide6.QtWidgets import QApplication, QDialog

from funkgateway.backup_crypto import BackupCryptoError

from funkgateway.backup_coordinator import PreparedRestore

from funkgateway.backup_restore_dialog import (
    BackupRestoreDialog,
    BackupRestoreInspectionWorker,
)


class BackupRestoreDialogTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.root = Path(self.temp.name)
        self.target = self.root / "target"
        self.target.mkdir(mode=0o700)

        self.source = self.root / "test.fgbackup"

        self.dialog = BackupRestoreDialog(self.target)
        self.addCleanup(self.dialog.deleteLater)

        self.secret = "artificial-test-password"

    def prepared(self, warnings=(), zello=None):
        return PreparedRestore(
            target=self.target,
            application_version="0.6.132",
            created_at="2026-12-12T12:00:00+00:00",
            file_count=1,
            total_size=2,
            warnings=tuple(warnings),
            has_mumble_settings=False,
            files=MappingProxyType({
                "config.json": b"{}",
            }),
            zello_credentials=zello,
        )

    def show_preview(self, **kwargs):
        self.dialog._show_prepared(
            self.prepared(**kwargs)
        )

    def test_restore_initially_disabled(self):
        self.assertFalse(
            self.dialog.restore_btn.isEnabled()
        )

    def test_cannot_accept_without_preview(self):
        self.dialog.confirmation.setChecked(True)
        self.dialog.accept()

        self.assertIsNone(self.dialog.take_options())

    def test_preview_requires_confirmation(self):
        self.show_preview()

        self.assertFalse(
            self.dialog.restore_btn.isEnabled()
        )

    def test_confirmed_preview_can_be_accepted(self):
        self.show_preview()
        self.dialog.confirmation.setChecked(True)
        self.dialog.accept()

        options = self.dialog.take_options()

        self.assertIsNotNone(options)
        self.assertTrue(options.confirmed)

        self.assertEqual(
            self.dialog.result(),
            QDialog.DialogCode.Accepted,
        )

    def test_options_are_taken_once(self):
        self.show_preview()
        self.dialog.confirmation.setChecked(True)
        self.dialog.accept()

        self.assertIsNotNone(self.dialog.take_options())
        self.assertIsNone(self.dialog.take_options())

    def test_warnings_shown_and_acknowledged(self):
        warning = {
            "category": "certificate",
            "name": "test",
            "reason": "certificate_expired",
        }

        self.show_preview(warnings=(warning,))

        self.assertIn(
            "Zertifikat abgelaufen",
            self.dialog.preview.toPlainText(),
        )

        self.dialog.confirmation.setChecked(True)
        self.dialog.accept()

        self.assertTrue(
            self.dialog.take_options().acknowledge_warnings
        )

    def test_all_warnings_visible(self):
        warnings = tuple(
            {
                "category": "certificate",
                "name": f"test-{index}",
                "reason": "certificate_expired",
            }
            for index in range(25)
        )

        self.show_preview(warnings=warnings)

        text = self.dialog.preview.toPlainText()

        self.assertIn("Sicherungshinweise (25)", text)
        self.assertIn("test-24", text)

    def test_custom_keyring_import_disabled(self):
        self.show_preview(zello=b"artificial-credentials")

        self.assertFalse(
            self.dialog.restore_zello.isEnabled()
        )

    def test_missing_zello_credentials_disable_import(self):
        self.dialog._allow_zello = True
        self.show_preview()

        self.assertFalse(
            self.dialog.restore_zello.isEnabled()
        )

    def test_zello_import_is_optional(self):
        self.dialog._allow_zello = True
        self.show_preview(zello=b"artificial-credentials")

        self.assertTrue(
            self.dialog.restore_zello.isEnabled()
        )

        self.assertFalse(
            self.dialog.restore_zello.isChecked()
        )

        self.assertFalse(
            self.dialog.overwrite_zello.isEnabled()
        )

    def test_overwrite_requires_zello_restore(self):
        self.dialog._allow_zello = True
        self.show_preview(zello=b"artificial-credentials")

        self.dialog.restore_zello.setChecked(True)
        self.dialog.overwrite_zello.setChecked(True)

        self.dialog.restore_zello.setChecked(False)

        self.assertFalse(
            self.dialog.overwrite_zello.isChecked()
        )

    def test_explicit_zello_options(self):
        self.dialog._allow_zello = True
        self.show_preview(zello=b"artificial-credentials")

        self.dialog.restore_zello.setChecked(True)
        self.dialog.overwrite_zello.setChecked(True)

        self.dialog.confirmation.setChecked(True)
        self.dialog.accept()

        options = self.dialog.take_options()

        self.assertTrue(options.restore_zello)
        self.assertTrue(options.overwrite_zello)

    def test_cleanup_off_by_default(self):
        self.show_preview()

        self.assertFalse(
            self.dialog.automatic_cleanup.isChecked()
        )

        self.assertEqual(
            self.dialog.retention_count.value(), 3
        )

    def test_explicit_retention_options(self):
        self.show_preview()

        self.dialog.automatic_cleanup.setChecked(True)
        self.dialog.retention_count.setValue(5)

        self.dialog.confirmation.setChecked(True)
        self.dialog.accept()

        options = self.dialog.take_options()

        self.assertTrue(options.automatic_cleanup)
        self.assertEqual(options.retention_count, 5)

    def test_source_change_invalidates_preview(self):
        self.show_preview()
        self.dialog.confirmation.setChecked(True)

        self.dialog.source.setText(str(self.source))

        self.assertIsNone(self.dialog._prepared)

        self.assertFalse(
            self.dialog.restore_btn.isEnabled()
        )

    def test_password_change_invalidates_preview(self):
        self.show_preview()

        self.dialog.password.setText(self.secret)

        self.assertIsNone(self.dialog._prepared)

    def test_cancel_discards_preview(self):
        self.show_preview()
        self.dialog.reject()

        self.assertIsNone(self.dialog._prepared)
        self.assertIsNone(self.dialog.take_options())

    def test_empty_password_rejected(self):
        self.dialog.source.setText(str(self.source))

        with self.assertRaises(ValueError):
            self.dialog._inspection_inputs()

    def test_relative_source_rejected(self):
        self.dialog.source.setText("relative.fgbackup")
        self.dialog.password.setText(self.secret)

        with self.assertRaises(ValueError):
            self.dialog._inspection_inputs()

    def test_preview_does_not_expose_credentials(self):
        self.show_preview(zello=b"artificial-secret")

        self.assertNotIn(
            "artificial-secret",
            self.dialog.preview.toPlainText(),
        )

    def test_confirmation_does_not_write_configuration(self):
        self.show_preview()
        self.dialog.confirmation.setChecked(True)
        self.dialog.accept()

        self.assertEqual(
            list(self.target.iterdir()), []
        )

    def test_close_blocked_during_inspection(self):
        self.dialog._worker = Mock()
        event = Mock()

        self.dialog.closeEvent(event)

        event.ignore.assert_called_once()

        self.dialog._worker = None

    def test_worker_success(self):
        prepared = self.prepared()

        worker = BackupRestoreInspectionWorker(
            self.source,
            self.secret,
            self.target,
        )

        with patch(
            "funkgateway.backup_restore_dialog.prepare_backup_restore",
            return_value=prepared,
        ):
            worker.run()

        self.assertIs(worker.take_prepared(), prepared)
        self.assertIsNone(worker.take_prepared())
        self.assertIsNone(worker._password)
        self.assertEqual(worker.error, "")

    def test_worker_crypto_failure(self):
        worker = BackupRestoreInspectionWorker(
            self.source,
            self.secret,
            self.target,
        )

        with patch(
            "funkgateway.backup_restore_dialog.prepare_backup_restore",
            side_effect=BackupCryptoError(self.secret),
        ):
            worker.run()

        self.assertIsNone(worker.prepared)
        self.assertIsNone(worker._password)
        self.assertNotIn(self.secret, worker.error)

    def test_worker_runs_in_background(self):
        worker = BackupRestoreInspectionWorker(
            self.source,
            self.secret,
            self.target,
        )

        with patch(
            "funkgateway.backup_restore_dialog.prepare_backup_restore",
            return_value=self.prepared(),
        ):
            worker.start()
            self.assertTrue(worker.wait(30000))

        self.assertIsNotNone(worker.take_prepared())
        self.assertIsNone(worker._password)

    def test_dialog_inspection_lifecycle(self):
        self.dialog.source.setText(str(self.source))
        self.dialog.password.setText(self.secret)

        with patch(
            "funkgateway.backup_restore_dialog.prepare_backup_restore",
            return_value=self.prepared(),
        ):
            self.dialog.start_inspection()

            worker = self.dialog._worker
            self.assertIsNotNone(worker)

            self.assertTrue(worker.wait(30000))

            self.app.processEvents()

        self.assertIsNone(self.dialog._worker)
        self.assertIsNotNone(self.dialog._prepared)
        self.assertEqual(self.dialog.password.text(), "")

        self.assertFalse(
            self.dialog.restore_btn.isEnabled()
        )


if __name__ == "__main__":
    unittest.main()
