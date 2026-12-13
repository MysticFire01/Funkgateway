"""Integration tests for persistent rollback completion markers."""

import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch

from funkgateway.backup_transaction import (
    RestoreTransactionError,
    restore_transaction,
)

from funkgateway.backup_recovery import (
    BackupRecoveryError,
    recover_configuration,
)

from funkgateway.backup_retention import (
    BackupRetentionError,
    mark_snapshot_completed,
    read_snapshot_result,
    list_rollback_snapshots,
)

from funkgateway.backup_journal import (
    JOURNAL_FILENAME,
    build_journal,
    create_journal,
    change_journal_state,
    read_journal,
)

from funkgateway.config_lock import ConfigLock


class BackupRetentionIntegrationTests(unittest.TestCase):

    OLD = b'{"state": "old"}'
    NEW = b'{"state": "new"}'

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.root = Path(self.temp.name)
        self.root.chmod(0o700)

        self.config = self.root / "config.json"
        self.config.write_bytes(self.OLD)
        self.config.chmod(0o600)

        self.journal_path = self.root / JOURNAL_FILENAME

        self.files = {
            "config.json": self.NEW,
            "profiles/New.json": b"{}",
        }

    def restore(self):
        with ConfigLock(self.root):
            return restore_transaction(
                self.files,
                self.root,
                confirmed=True,
            )

    def make_interrupted_transaction(
        self,
        state="APPLYING",
    ):
        snapshot = (
            self.root / ".fgrestore-rollback-test"
        )

        snapshot.mkdir(mode=0o700)

        original = snapshot / "config.json"
        original.write_bytes(self.OLD)
        original.chmod(0o600)

        with ConfigLock(self.root):
            journal = build_journal(
                snapshot.name,
                {
                    "config.json": (
                        self.OLD,
                        0o600,
                    ),
                    "profiles/New.json": None,
                },
                ["profiles"],
            )

            create_journal(self.root, journal)

            change_journal_state(
                self.root, "APPLYING"
            )

            self.config.write_bytes(self.NEW)

            profiles = self.root / "profiles"
            profiles.mkdir(mode=0o700)

            (profiles / "New.json").write_bytes(
                b"{}"
            )

            if state != "APPLYING":
                change_journal_state(
                    self.root, state
                )

        return snapshot

    def test_successful_restore_marked_committed(self):
        result = self.restore()

        marker = read_snapshot_result(
            self.root,
            result["rollback_directory"].name,
        )

        self.assertEqual(
            marker["status"], "COMMITTED"
        )

    def test_marker_written_before_journal_removal(self):
        def mark(target, status):
            journal = read_journal(target)

            self.assertEqual(
                journal["state"], "COMMITTED"
            )

            self.assertTrue(
                self.journal_path.exists()
            )

            return mark_snapshot_completed(
                target, status
            )

        with patch(
            "funkgateway.backup_transaction.mark_snapshot_completed",
            side_effect=mark,
        ):
            self.restore()

        self.assertFalse(
            self.journal_path.exists()
        )

    def test_completed_restore_visible_in_inventory(self):
        self.restore()

        inventory = list_rollback_snapshots(
            self.root
        )

        self.assertEqual(len(inventory), 1)

        self.assertEqual(
            inventory[0]["status"],
            "COMMITTED",
        )

    def test_marker_failure_retains_committed_journal(self):
        with patch(
            "funkgateway.backup_transaction.mark_snapshot_completed",
            side_effect=BackupRetentionError(
                "artificial failure"
            ),
        ):
            with self.assertRaises(
                RestoreTransactionError
            ):
                self.restore()

        self.assertEqual(
            read_journal(self.root)["state"],
            "COMMITTED",
        )

        self.assertEqual(
            self.config.read_bytes(), self.NEW
        )

    def test_marker_failure_repaired_on_recovery(self):
        with patch(
            "funkgateway.backup_transaction.mark_snapshot_completed",
            side_effect=BackupRetentionError(
                "artificial failure"
            ),
        ):
            with self.assertRaises(
                RestoreTransactionError
            ):
                self.restore()

        result = recover_configuration(
            self.root
        )

        self.assertEqual(
            result["status"], "committed"
        )

        self.assertEqual(
            self.config.read_bytes(), self.NEW
        )

        marker = read_snapshot_result(
            self.root,
            result["rollback_directory"].name,
        )

        self.assertEqual(
            marker["status"], "COMMITTED"
        )

        self.assertIsNone(
            read_journal(self.root)
        )

    def test_recovery_marks_rolled_back_snapshot(self):
        snapshot = (
            self.make_interrupted_transaction()
        )

        result = recover_configuration(
            self.root
        )

        self.assertEqual(
            result["status"], "rolled_back"
        )

        marker = read_snapshot_result(
            self.root,
            snapshot.name,
        )

        self.assertEqual(
            marker["status"], "ROLLED_BACK"
        )

        self.assertEqual(
            self.config.read_bytes(), self.OLD
        )

    def test_recovery_marks_committed_snapshot(self):
        snapshot = (
            self.make_interrupted_transaction(
                "COMMITTED"
            )
        )

        recover_configuration(self.root)

        marker = read_snapshot_result(
            self.root,
            snapshot.name,
        )

        self.assertEqual(
            marker["status"], "COMMITTED"
        )

        self.assertEqual(
            self.config.read_bytes(), self.NEW
        )

    def test_rollback_marker_failure_retains_journal(self):
        self.make_interrupted_transaction()

        with patch(
            "funkgateway.backup_recovery.mark_snapshot_completed",
            side_effect=BackupRetentionError(
                "artificial failure"
            ),
        ):
            with self.assertRaises(
                BackupRecoveryError
            ):
                recover_configuration(self.root)

        self.assertEqual(
            read_journal(self.root)["state"],
            "ROLLING_BACK",
        )

        self.assertEqual(
            self.config.read_bytes(), self.OLD
        )

    def test_rollback_marker_failure_is_recoverable(self):
        self.make_interrupted_transaction()

        with patch(
            "funkgateway.backup_recovery.mark_snapshot_completed",
            side_effect=BackupRetentionError(
                "artificial failure"
            ),
        ):
            with self.assertRaises(
                BackupRecoveryError
            ):
                recover_configuration(self.root)

        result = recover_configuration(
            self.root
        )

        self.assertEqual(
            result["status"], "rolled_back"
        )

        self.assertIsNone(
            read_journal(self.root)
        )

        self.assertEqual(
            list_rollback_snapshots(
                self.root
            )[0]["status"],
            "ROLLED_BACK",
        )

    def test_existing_committed_marker_reused(self):
        snapshot = (
            self.make_interrupted_transaction(
                "COMMITTED"
            )
        )

        with ConfigLock(self.root):
            first = mark_snapshot_completed(
                self.root,
                "COMMITTED",
            )

        recover_configuration(self.root)

        second = read_snapshot_result(
            self.root,
            snapshot.name,
        )

        self.assertEqual(first, second)

    def test_unknown_snapshot_preserved(self):
        unknown = (
            self.root / ".fgrestore-rollback-unknown"
        )

        unknown.mkdir(mode=0o700)

        self.restore()

        inventory = {
            item["name"]: item
            for item in list_rollback_snapshots(
                self.root
            )
        }

        self.assertEqual(
            inventory[unknown.name]["status"],
            "UNKNOWN",
        )

        self.assertTrue(unknown.is_dir())

    def test_multiple_completed_snapshots_preserved(self):
        for _ in range(4):
            self.restore()

        inventory = list_rollback_snapshots(
            self.root
        )

        self.assertEqual(len(inventory), 4)

        self.assertTrue(
            all(
                item["status"] == "COMMITTED"
                for item in inventory
            )
        )


if __name__ == "__main__":
    unittest.main()
