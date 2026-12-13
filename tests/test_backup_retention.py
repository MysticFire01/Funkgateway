"""Tests for local rollback snapshot completion metadata."""

import json
import stat
import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch

from funkgateway.backup_journal import (
    JOURNAL_FILENAME,
    build_journal,
    create_journal,
    change_journal_state,
)

from funkgateway.backup_retention import (
    RESULT_FILENAME,
    BackupRetentionError,
    mark_snapshot_completed,
    read_snapshot_result,
    list_rollback_snapshots,
    validate_result,
)

from funkgateway.config_lock import ConfigLock
from funkgateway.config_backup import BackupError


class BackupRetentionTests(unittest.TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.root = Path(self.temp.name)
        self.root.chmod(0o700)

        self.lock = ConfigLock(self.root)
        self.lock.acquire()
        self.addCleanup(self.lock.release)

        self.name = ".fgrestore-rollback-test"
        self.snapshot = self.root / self.name
        self.snapshot.mkdir(mode=0o700)

        self.secret = b"artificial-private-config"

        config = self.snapshot / "config.json"
        config.write_bytes(self.secret)
        config.chmod(0o600)

        self.result_path = (
            self.snapshot / RESULT_FILENAME
        )

    def make_transaction(self, state="COMMITTED"):
        journal = build_journal(
            self.name,
            {
                "config.json": (
                    self.secret,
                    0o600,
                ),
                "rufzeichen.wav": None,
            },
        )

        create_journal(self.root, journal)

        if state != "PREPARED":
            change_journal_state(
                self.root, "APPLYING"
            )

        if state in ("COMMITTED", "ROLLING_BACK"):
            change_journal_state(
                self.root, state
            )

    def mark(self, status="COMMITTED"):
        return mark_snapshot_completed(
            self.root, status
        )

    def inventory(self):
        return list_rollback_snapshots(self.root)

    def test_unmarked_snapshot_is_unknown(self):
        self.assertEqual(
            self.inventory()[0]["status"],
            "UNKNOWN",
        )

    def test_active_snapshot_is_protected(self):
        self.make_transaction("APPLYING")

        self.assertEqual(
            self.inventory()[0]["status"],
            "ACTIVE",
        )

    def test_committed_marker_created(self):
        self.make_transaction()

        result = self.mark()

        self.assertEqual(
            result["status"], "COMMITTED"
        )

        self.assertEqual(
            result["snapshot"], self.name
        )

    def test_rollback_marker_created(self):
        self.make_transaction("ROLLING_BACK")

        result = self.mark("ROLLED_BACK")

        self.assertEqual(
            result["status"], "ROLLED_BACK"
        )

    def test_marker_requires_journal(self):
        with self.assertRaises(BackupRetentionError):
            self.mark()

    def test_unfinished_transaction_cannot_be_marked(self):
        self.make_transaction("APPLYING")

        with self.assertRaises(BackupRetentionError):
            self.mark()

        self.assertFalse(
            self.result_path.exists()
        )

    def test_incorrect_completion_status_rejected(self):
        self.make_transaction()

        with self.assertRaises(BackupRetentionError):
            self.mark("ROLLED_BACK")

    def test_completion_marker_is_private(self):
        self.make_transaction()
        self.mark()

        self.assertEqual(
            stat.S_IMODE(
                self.result_path.stat().st_mode
            ),
            0o600,
        )

    def test_marker_does_not_contain_secret(self):
        self.make_transaction()
        self.mark()

        self.assertNotIn(
            self.secret,
            self.result_path.read_bytes(),
        )

    def test_marker_statistics(self):
        self.make_transaction()

        result = self.mark()

        self.assertEqual(
            result["file_count"], 1
        )

        self.assertEqual(
            result["total_size"],
            len(self.secret),
        )

    def test_marker_roundtrip(self):
        self.make_transaction()

        expected = self.mark()

        self.assertEqual(
            read_snapshot_result(
                self.root,
                self.name,
            ),
            expected,
        )

    def test_marker_is_idempotent(self):
        self.make_transaction()

        first = self.mark()
        second = self.mark()

        self.assertEqual(first, second)

    def test_active_status_has_priority_over_marker(self):
        self.make_transaction()
        self.mark()

        self.assertEqual(
            self.inventory()[0]["status"],
            "ACTIVE",
        )

    def test_completed_snapshot_recognized(self):
        self.make_transaction()
        self.mark()

        (self.root / JOURNAL_FILENAME).unlink()

        self.assertEqual(
            self.inventory()[0]["status"],
            "COMMITTED",
        )

    def test_rolled_back_snapshot_recognized(self):
        self.make_transaction("ROLLING_BACK")
        self.mark("ROLLED_BACK")

        (self.root / JOURNAL_FILENAME).unlink()

        self.assertEqual(
            self.inventory()[0]["status"],
            "ROLLED_BACK",
        )

    def test_corrupted_marker_remains_unknown(self):
        self.result_path.write_bytes(b"broken")
        self.result_path.chmod(0o600)

        self.assertEqual(
            self.inventory()[0]["status"],
            "UNKNOWN",
        )

    def test_symlink_snapshot_remains_unknown(self):
        link = (
            self.root
            / ".fgrestore-rollback-link"
        )

        link.symlink_to(
            self.snapshot,
            target_is_directory=True,
        )

        records = {
            item["name"]: item
            for item in self.inventory()
        }

        self.assertEqual(
            records[link.name]["status"],
            "UNKNOWN",
        )

    def test_symlink_marker_rejected(self):
        outside = self.root / "outside.json"
        outside.write_bytes(b"unchanged")

        self.result_path.symlink_to(outside)

        with self.assertRaises(BackupRetentionError):
            read_snapshot_result(
                self.root,
                self.name,
            )

        self.assertEqual(
            outside.read_bytes(),
            b"unchanged",
        )

    def test_insecure_marker_remains_unknown(self):
        self.make_transaction()
        self.mark()

        (self.root / JOURNAL_FILENAME).unlink()

        self.result_path.chmod(0o644)

        self.assertEqual(
            self.inventory()[0]["status"],
            "UNKNOWN",
        )

    def test_marker_cannot_be_used_for_other_snapshot(self):
        self.make_transaction()

        result = self.mark()

        with self.assertRaises(BackupRetentionError):
            validate_result(
                result,
                ".fgrestore-rollback-other",
            )

    def test_failed_marker_write_preserves_journal(self):
        self.make_transaction()

        with patch(
            "funkgateway.backup_retention.os.replace",
            side_effect=OSError("test failure"),
        ):
            with self.assertRaises(BackupRetentionError):
                self.mark()

        self.assertTrue(
            (self.root / JOURNAL_FILENAME).exists()
        )

        self.assertFalse(
            self.result_path.exists()
        )

    def test_corrupted_journal_blocks_inventory(self):
        path = self.root / JOURNAL_FILENAME

        path.write_bytes(b"broken")
        path.chmod(0o600)

        with self.assertRaises(BackupError):
            self.inventory()

    def test_inventory_does_not_delete_files(self):
        before = {
            str(path.relative_to(self.root))
            for path in self.root.rglob("*")
        }

        self.inventory()

        after = {
            str(path.relative_to(self.root))
            for path in self.root.rglob("*")
        }

        self.assertEqual(before, after)

    def test_unrelated_directories_are_ignored(self):
        other = self.root / "unrelated"
        other.mkdir()

        self.assertEqual(
            len(self.inventory()), 1
        )


if __name__ == "__main__":
    unittest.main()
