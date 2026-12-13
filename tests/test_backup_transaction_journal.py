"""Integration tests for persistent restoration transactions."""

import hashlib
import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch

from funkgateway.backup_transaction import (
    RestoreTransactionError,
    restore_transaction,
    _atomic_replace,
)

from funkgateway.backup_journal import (
    JOURNAL_FILENAME,
    build_journal,
    create_journal,
    read_journal,
    change_journal_state,
)

from funkgateway.config_lock import ConfigLock


class BackupTransactionJournalTests(unittest.TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.root = Path(self.temp.name)
        self.root.chmod(0o700)

        self.config = self.root / "config.json"
        self.original = b'{"old": true}'

        self.config.write_bytes(self.original)
        self.config.chmod(0o600)

        self.files = {
            "config.json": b'{"new": true}',
            "profiles/Test.json": b'{"profile": true}',
        }

        self.journal_path = self.root / JOURNAL_FILENAME

    def restore(self):
        with ConfigLock(self.root):
            return restore_transaction(
                self.files,
                self.root,
                confirmed=True,
            )

    def snapshots(self):
        return list(
            self.root.glob(".fgrestore-rollback-*")
        )

    def test_journal_exists_before_first_replacement(self):
        observed = []

        def replace(path, data):
            journal = read_journal(self.root)

            self.assertEqual(
                journal["state"], "APPLYING"
            )

            observed.append(path)

            return _atomic_replace(path, data)

        with patch(
            "funkgateway.backup_transaction._atomic_replace",
            side_effect=replace,
        ):
            self.restore()

        self.assertEqual(len(observed), 2)

    def test_original_snapshot_exists_before_replacement(self):
        def replace(path, data):
            journal = read_journal(self.root)

            snapshot = (
                self.root
                / journal["rollback"]
                / "config.json"
            )

            self.assertEqual(
                snapshot.read_bytes(),
                self.original,
            )

            return _atomic_replace(path, data)

        with patch(
            "funkgateway.backup_transaction._atomic_replace",
            side_effect=replace,
        ):
            self.restore()

    def test_journal_contains_original_checksum(self):
        def replace(path, data):
            journal = read_journal(self.root)

            entry = next(
                item for item in journal["entries"]
                if item["path"] == "config.json"
            )

            self.assertEqual(
                entry["sha256"],
                hashlib.sha256(self.original).hexdigest(),
            )

            return _atomic_replace(path, data)

        with patch(
            "funkgateway.backup_transaction._atomic_replace",
            side_effect=replace,
        ):
            self.restore()

    def test_new_directory_recorded(self):
        def replace(path, data):
            journal = read_journal(self.root)

            self.assertEqual(
                journal["new_directories"],
                ["profiles"],
            )

            return _atomic_replace(path, data)

        with patch(
            "funkgateway.backup_transaction._atomic_replace",
            side_effect=replace,
        ):
            self.restore()

    def test_existing_directory_not_recorded_as_new(self):
        (self.root / "profiles").mkdir()

        def replace(path, data):
            journal = read_journal(self.root)

            self.assertEqual(
                journal["new_directories"], []
            )

            return _atomic_replace(path, data)

        with patch(
            "funkgateway.backup_transaction._atomic_replace",
            side_effect=replace,
        ):
            self.restore()

    def test_successful_restore_removes_journal(self):
        self.restore()

        self.assertIsNone(read_journal(self.root))

    def test_successful_restore_preserves_snapshot(self):
        result = self.restore()

        snapshot = (
            result["rollback_directory"] / "config.json"
        )

        self.assertEqual(
            snapshot.read_bytes(),
            self.original,
        )

    def test_existing_journal_blocks_new_restore(self):
        journal = build_journal(
            ".fgrestore-rollback-existing",
            {"config.json": (self.original, 0o600)},
        )

        create_journal(self.root, journal)

        with self.assertRaises(RestoreTransactionError):
            self.restore()

        self.assertEqual(
            read_journal(self.root),
            journal,
        )

        self.assertEqual(
            self.config.read_bytes(),
            self.original,
        )

    def test_normal_rollback_removes_journal(self):
        calls = []

        def replace(path, data):
            calls.append(path)

            if len(calls) == 2:
                raise OSError("simulated failure")

            return _atomic_replace(path, data)

        with patch(
            "funkgateway.backup_transaction._atomic_replace",
            side_effect=replace,
        ):
            with self.assertRaises(RestoreTransactionError):
                self.restore()

        self.assertIsNone(read_journal(self.root))

        self.assertEqual(
            self.config.read_bytes(),
            self.original,
        )

        self.assertFalse(
            (self.root / "profiles").exists()
        )

    def test_failed_rollback_retains_journal(self):
        self.files = {
            "config.json": b'{"new": true}',
        }

        with patch(
            "funkgateway.backup_transaction._atomic_replace",
            side_effect=OSError("persistent disk failure"),
        ):
            with self.assertRaises(RestoreTransactionError):
                self.restore()

        journal = read_journal(self.root)

        self.assertEqual(
            journal["state"],
            "ROLLING_BACK",
        )

        snapshot = (
            self.root
            / journal["rollback"]
            / "config.json"
        )

        self.assertEqual(
            snapshot.read_bytes(),
            self.original,
        )

    def test_failed_journal_creation_prevents_file_changes(self):
        with patch(
            "funkgateway.backup_transaction.create_journal",
            side_effect=OSError("journal failure"),
        ):
            with self.assertRaises(RestoreTransactionError):
                self.restore()

        self.assertEqual(
            self.config.read_bytes(),
            self.original,
        )

        self.assertFalse(
            (self.root / "profiles").exists()
        )

        self.assertEqual(len(self.snapshots()), 1)

    def test_uncertain_journal_publication_retains_snapshot(self):
        def create_then_fail(target, journal):
            create_journal(target, journal)
            raise OSError("failure after publication")

        with patch(
            "funkgateway.backup_transaction.create_journal",
            side_effect=create_then_fail,
        ):
            with self.assertRaises(RestoreTransactionError):
                self.restore()

        journal = read_journal(self.root)

        self.assertEqual(
            journal["state"], "PREPARED"
        )

        self.assertTrue(
            (self.root / journal["rollback"]).is_dir()
        )

        self.assertEqual(
            self.config.read_bytes(),
            self.original,
        )

    def test_applying_transition_failure_prevents_writes(self):
        with patch(
            "funkgateway.backup_transaction.change_journal_state",
            side_effect=OSError("transition failure"),
        ):
            with self.assertRaises(RestoreTransactionError):
                self.restore()

        self.assertEqual(
            read_journal(self.root)["state"],
            "PREPARED",
        )

        self.assertEqual(
            self.config.read_bytes(),
            self.original,
        )

    def test_commit_failure_preserves_recovery_information(self):
        def change(target, state):
            if state == "COMMITTED":
                raise OSError("commit failure")

            return change_journal_state(target, state)

        with patch(
            "funkgateway.backup_transaction.change_journal_state",
            side_effect=change,
        ):
            with self.assertRaises(RestoreTransactionError):
                self.restore()

        journal = read_journal(self.root)

        self.assertEqual(
            journal["state"], "APPLYING"
        )

        self.assertEqual(
            self.config.read_bytes(),
            self.files["config.json"],
        )

        self.assertTrue(
            (self.root / journal["rollback"]).is_dir()
        )

    def test_uncertain_commit_does_not_trigger_blind_rollback(self):
        def change(target, state):
            result = change_journal_state(target, state)

            if state == "COMMITTED":
                raise OSError("failure after commit publication")

            return result

        with patch(
            "funkgateway.backup_transaction.change_journal_state",
            side_effect=change,
        ):
            with self.assertRaises(RestoreTransactionError):
                self.restore()

        self.assertEqual(
            read_journal(self.root)["state"],
            "COMMITTED",
        )

        self.assertEqual(
            self.config.read_bytes(),
            self.files["config.json"],
        )

    def test_commit_recorded_after_all_files_written(self):
        def change(target, state):
            if state == "COMMITTED":
                for name, data in self.files.items():
                    self.assertEqual(
                        (self.root / name).read_bytes(),
                        data,
                    )

            return change_journal_state(target, state)

        with patch(
            "funkgateway.backup_transaction.change_journal_state",
            side_effect=change,
        ):
            self.restore()


if __name__ == "__main__":
    unittest.main()
