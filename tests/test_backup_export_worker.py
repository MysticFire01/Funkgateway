"""Background backup export tests with temporary data."""

import json
import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch, Mock

from PySide6.QtCore import QCoreApplication

from funkgateway.backup_dialog import (
    BackupDialogOptions,
)

from funkgateway.backup_export_worker import (
    BackupExportWorker,
)

from funkgateway.config_backup import (
    BackupError,
    open_backup,
)


class BackupExportWorkerTests(unittest.TestCase):

    PASSWORD = "artificial-test-passphrase"

    @classmethod
    def setUpClass(cls):
        cls.app = (
            QCoreApplication.instance()
            or QCoreApplication([])
        )

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.root = Path(self.temp.name)
        self.source = self.root / "source"
        self.source.mkdir(mode=0o700)

        self.config = self.source / "config.json"
        self.config.write_bytes(b"{}")
        self.config.chmod(0o600)

        self.target = self.root / "backup.fgbackup"

        self.results = []
        self.errors = []
        self.phases = []

    def worker(self, **kwargs):
        options = BackupDialogOptions(
            destination=self.target,
            password=self.PASSWORD,
            **kwargs,
        )

        worker = BackupExportWorker(
            self.source,
            options,
            "test",
            zello_backend=Mock(),
        )

        worker.succeeded.connect(
            self.results.append
        )

        worker.failed.connect(
            self.errors.append
        )

        worker.phase_changed.connect(
            self.phases.append
        )

        return worker

    def test_successful_encrypted_export(self):
        worker = self.worker()
        worker.run()

        self.assertEqual(self.errors, [])
        self.assertEqual(len(self.results), 1)
        self.assertTrue(self.target.is_file())

        _, files = open_backup(
            self.target.read_bytes(),
            self.PASSWORD,
        )

        self.assertEqual(
            files["config.json"],
            b"{}",
        )

    def test_success_report(self):
        worker = self.worker()
        worker.run()

        report = self.results[0]

        self.assertEqual(
            report["destination"],
            str(self.target),
        )

        self.assertGreater(
            report["file_count"], 0
        )

        self.assertGreater(
            report["encrypted_size"], 0
        )

        self.assertFalse(
            report["has_zello_credentials"]
        )

    def test_missing_asset_warning_reported(self):
        self.config.write_text(
            json.dumps({
                "banner_path": str(
                    self.root / "missing.png"
                )
            }),
            encoding="utf-8",
        )

        worker = self.worker()
        worker.run()

        self.assertEqual(self.errors, [])

        self.assertTrue(any(
            warning["reason"] == "missing"
            for warning in self.results[0]["warnings"]
        ))

    def test_existing_file_protected(self):
        self.target.write_bytes(b"existing")

        worker = self.worker()
        worker.run()

        self.assertEqual(self.results, [])
        self.assertEqual(len(self.errors), 1)

        self.assertEqual(
            self.target.read_bytes(),
            b"existing",
        )

    def test_explicit_overwrite(self):
        self.target.write_bytes(b"existing")

        worker = self.worker(overwrite=True)
        worker.run()

        self.assertEqual(self.errors, [])

        self.assertNotEqual(
            self.target.read_bytes(),
            b"existing",
        )

    def test_export_failure_does_not_create_file(self):
        with patch(
            "funkgateway.backup_export_worker.create_backup",
            side_effect=BackupError("test failure"),
        ):
            worker = self.worker()
            worker.run()

        self.assertFalse(self.target.exists())
        self.assertEqual(len(self.errors), 1)
        self.assertEqual(self.results, [])

    def test_secret_not_exposed_in_error(self):
        with patch(
            "funkgateway.backup_export_worker.create_backup",
            side_effect=RuntimeError(self.PASSWORD),
        ):
            worker = self.worker()
            worker.run()

        self.assertNotIn(
            self.PASSWORD,
            repr(self.errors),
        )

    def test_options_discarded_after_success(self):
        worker = self.worker()
        worker.run()

        self.assertIsNone(worker._options)

    def test_options_discarded_after_failure(self):
        with patch(
            "funkgateway.backup_export_worker.create_backup",
            side_effect=BackupError("test"),
        ):
            worker = self.worker()
            worker.run()

        self.assertIsNone(worker._options)

    def test_progress_phases_reported(self):
        worker = self.worker()
        worker.run()

        self.assertEqual(len(self.phases), 3)

    def test_zello_not_accessed_by_default(self):
        worker = self.worker()
        backend = worker._zello_backend

        worker.run()

        backend.get_password.assert_not_called()

    def test_worker_runs_as_qthread(self):
        worker = self.worker()

        worker.start()

        self.assertTrue(worker.wait(30000))

        self.app.processEvents()

        self.assertFalse(worker.isRunning())
        self.assertTrue(self.target.exists())
        self.assertEqual(self.errors, [])
        self.assertEqual(len(self.results), 1)


if __name__ == "__main__":
    unittest.main()
