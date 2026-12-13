"""Immutable backup snapshots and background export tests."""

import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch, Mock

from PySide6.QtCore import QCoreApplication

from funkgateway.config_backup import (
    BackupError,
    collect_backup_snapshot,
    encrypt_backup_snapshot,
    open_backup,
)

from funkgateway.backup_dialog import (
    BackupDialogOptions,
)

from funkgateway.backup_export_worker import (
    BackupExportWorker,
)


class BackupExportSnapshotTests(unittest.TestCase):

    PASSWORD = "artificial-snapshot-password"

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
        self.config.write_bytes(b'{"original":true}')
        self.config.chmod(0o600)

        self.target = self.root / "backup.fgbackup"

    def snapshot(self):
        return collect_backup_snapshot(
            self.source,
            include_assets=False,
        )

    def encrypt(self, snapshot, **kwargs):
        return encrypt_backup_snapshot(
            snapshot,
            self.PASSWORD,
            "test",
            **kwargs,
        )

    def worker(self, snapshot):
        options = BackupDialogOptions(
            destination=self.target,
            password=self.PASSWORD,
        )

        return BackupExportWorker(
            self.source,
            options,
            "test",
            snapshot=snapshot,
        )

    def test_snapshot_contains_original_data(self):
        snapshot = self.snapshot()

        self.assertEqual(
            snapshot["config.json"],
            b'{"original":true}',
        )

    def test_snapshot_is_immutable(self):
        snapshot = self.snapshot()

        with self.assertRaises(TypeError):
            snapshot["config.json"] = b"{}"

    def test_later_config_changes_not_in_snapshot(self):
        snapshot = self.snapshot()

        self.config.write_bytes(
            b'{"changed":true}'
        )

        _, files = open_backup(
            self.encrypt(snapshot),
            self.PASSWORD,
        )

        self.assertEqual(
            files["config.json"],
            b'{"original":true}',
        )

    def test_snapshot_survives_source_removal(self):
        snapshot = self.snapshot()

        self.config.unlink()

        _, files = open_backup(
            self.encrypt(snapshot),
            self.PASSWORD,
        )

        self.assertIn("config.json", files)

    def test_snapshot_reports_inventory(self):
        reports = []

        self.encrypt(
            self.snapshot(),
            report_callback=reports.append,
        )

        self.assertEqual(
            reports[0]["file_count"], 1
        )

        self.assertEqual(
            reports[0]["warnings"], []
        )

    def test_invalid_snapshot_rejected(self):
        with self.assertRaises(BackupError):
            self.encrypt({
                "config.json": b"{}",
                "unmanaged.txt": b"invalid",
            })

    def test_missing_main_config_rejected(self):
        self.config.unlink()

        with self.assertRaises(BackupError):
            self.snapshot()

    def test_worker_uses_captured_snapshot(self):
        snapshot = self.snapshot()

        self.config.write_bytes(b'{"changed":true}')

        worker = self.worker(snapshot)

        with patch(
            "funkgateway.backup_export_worker.create_backup",
            side_effect=AssertionError(
                "Unexpected live collection"
            ),
        ) as live_collection:
            worker.run()

        live_collection.assert_not_called()

        _, files = open_backup(
            self.target.read_bytes(),
            self.PASSWORD,
        )

        self.assertEqual(
            files["config.json"],
            b'{"original":true}',
        )

    def test_worker_copies_snapshot_mapping(self):
        snapshot = dict(self.snapshot())
        worker = self.worker(snapshot)

        snapshot["config.json"] = b'{"changed":true}'

        worker.run()

        _, files = open_backup(
            self.target.read_bytes(),
            self.PASSWORD,
        )

        self.assertEqual(
            files["config.json"],
            b'{"original":true}',
        )

    def test_worker_discards_snapshot_after_success(self):
        worker = self.worker(self.snapshot())

        worker.run()

        self.assertIsNone(worker._snapshot)
        self.assertIsNone(worker._options)

    def test_worker_discards_snapshot_after_failure(self):
        worker = self.worker(self.snapshot())

        with patch(
            "funkgateway.backup_export_worker.encrypt_backup_snapshot",
            side_effect=BackupError("test failure"),
        ):
            worker.run()

        self.assertIsNone(worker._snapshot)
        self.assertIsNone(worker._options)

        self.assertFalse(self.target.exists())

    def test_no_keyring_access_by_default(self):
        backend = Mock()

        collect_backup_snapshot(
            self.source,
            include_assets=False,
            zello_backend=backend,
        )

        backend.get_password.assert_not_called()

    def test_snapshot_worker_runs_in_background(self):
        worker = self.worker(self.snapshot())

        results = []
        errors = []

        worker.succeeded.connect(results.append)
        worker.failed.connect(errors.append)

        worker.start()

        self.assertTrue(worker.wait(30000))

        self.app.processEvents()

        self.assertEqual(errors, [])
        self.assertEqual(len(results), 1)
        self.assertTrue(self.target.exists())


if __name__ == "__main__":
    unittest.main()
