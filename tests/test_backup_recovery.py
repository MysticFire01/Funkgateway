"""Tests for recovery of interrupted restore transactions."""

import stat
import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch

from funkgateway.backup_journal import (
    JOURNAL_FILENAME,
    build_journal,
    create_journal,
    read_journal,
    change_journal_state,
)

from funkgateway.backup_recovery import (
    BackupRecoveryError,
    recover_configuration,
    recover_locked_configuration,
)

from funkgateway.backup_transaction import _atomic_replace

from funkgateway.config_lock import (
    ConfigLock,
    ConfigLockBusy,
)


class BackupRecoveryTests(unittest.TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.root = Path(self.temp.name)
        self.root.chmod(0o700)

        self.config = self.root / "config.json"

        self.old = b'{"previous": true}'
        self.new = b'{"restored": true}'

        self.config.write_bytes(self.old)
        self.config.chmod(0o600)

        self.rollback = (
            self.root / ".fgrestore-rollback-test"
        )

        self.journal_path = self.root / JOURNAL_FILENAME

        self.profile = (
            self.root / "profiles" / "New.json"
        )

    def make_transaction(self, state="APPLYING"):
        self.rollback.mkdir(mode=0o700)

        snapshot = self.rollback / "config.json"
        snapshot.write_bytes(self.old)
        snapshot.chmod(0o600)

        journal = build_journal(
            self.rollback.name,
            {
                "config.json": (self.old, 0o600),
                "profiles/New.json": None,
            },
            ["profiles"],
        )

        create_journal(self.root, journal)

        if state != "PREPARED":
            change_journal_state(
                self.root, "APPLYING"
            )

            self.config.write_bytes(self.new)

            self.profile.parent.mkdir(mode=0o700)
            self.profile.write_bytes(b"{}")

        if state in ("ROLLING_BACK", "COMMITTED"):
            change_journal_state(
                self.root, state
            )

    def recover(self):
        return recover_configuration(self.root)

    def test_no_journal(self):
        result = self.recover()

        self.assertEqual(result["status"], "clean")
        self.assertEqual(self.config.read_bytes(), self.old)

    def test_prepared_transaction(self):
        self.make_transaction("PREPARED")

        result = self.recover()

        self.assertEqual(
            result["status"], "rolled_back"
        )

        self.assertEqual(self.config.read_bytes(), self.old)

        self.assertIsNone(read_journal(self.root))

    def test_applying_transaction(self):
        self.make_transaction()

        result = self.recover()

        self.assertEqual(
            result["status"], "rolled_back"
        )

        self.assertEqual(self.config.read_bytes(), self.old)

    def test_new_file_removed(self):
        self.make_transaction()

        result = self.recover()

        self.assertFalse(self.profile.exists())
        self.assertEqual(result["removed_files"], 1)

    def test_new_empty_directory_removed(self):
        self.make_transaction()

        self.recover()

        self.assertFalse(
            self.profile.parent.exists()
        )

    def test_unrelated_file_preserved(self):
        self.make_transaction()

        unrelated = self.profile.parent / "Other.json"
        unrelated.write_bytes(b'{"keep": true}')

        result = self.recover()

        self.assertEqual(
            unrelated.read_bytes(),
            b'{"keep": true}',
        )

        self.assertEqual(
            result["preserved_directories"],
            ["profiles"],
        )

    def test_committed_transaction_not_rolled_back(self):
        self.make_transaction("COMMITTED")

        result = self.recover()

        self.assertEqual(result["status"], "committed")

        self.assertEqual(self.config.read_bytes(), self.new)
        self.assertTrue(self.profile.exists())

        self.assertIsNone(read_journal(self.root))

    def test_rolling_back_transaction_resumed(self):
        self.make_transaction("ROLLING_BACK")

        self.config.write_bytes(self.old)

        self.profile.unlink()

        result = self.recover()

        self.assertEqual(
            result["status"], "rolled_back"
        )

        self.assertEqual(self.config.read_bytes(), self.old)
        self.assertFalse(self.profile.parent.exists())

    def test_corrupted_snapshot_blocks_all_changes(self):
        self.make_transaction()

        snapshot = self.rollback / "config.json"

        snapshot.write_bytes(b"corrupted")

        with self.assertRaises(BackupRecoveryError):
            self.recover()

        self.assertEqual(self.config.read_bytes(), self.new)
        self.assertTrue(self.profile.exists())

        self.assertEqual(
            read_journal(self.root)["state"],
            "APPLYING",
        )

    def test_missing_snapshot_blocks_recovery(self):
        self.make_transaction()

        (self.rollback / "config.json").unlink()

        with self.assertRaises(BackupRecoveryError):
            self.recover()

        self.assertEqual(self.config.read_bytes(), self.new)

        self.assertTrue(self.journal_path.exists())

    def test_symlink_snapshot_rejected(self):
        self.make_transaction()

        snapshot = self.rollback / "config.json"
        snapshot.unlink()
        snapshot.symlink_to(self.config)

        with self.assertRaises(BackupRecoveryError):
            self.recover()

        self.assertEqual(self.config.read_bytes(), self.new)

    def test_insecure_snapshot_permissions_rejected(self):
        self.make_transaction()

        (self.rollback / "config.json").chmod(0o644)

        with self.assertRaises(BackupRecoveryError):
            self.recover()

        self.assertEqual(self.config.read_bytes(), self.new)

    def test_corrupted_journal_rejected(self):
        self.make_transaction()

        self.journal_path.write_bytes(b"broken")

        with self.assertRaises(BackupRecoveryError):
            self.recover()

        self.assertEqual(self.config.read_bytes(), self.new)

    def test_failed_recovery_can_be_repeated(self):
        self.make_transaction()

        with patch(
            "funkgateway.backup_recovery._atomic_replace",
            side_effect=OSError("simulated write failure"),
        ):
            with self.assertRaises(BackupRecoveryError):
                self.recover()

        self.assertEqual(
            read_journal(self.root)["state"],
            "ROLLING_BACK",
        )

        result = self.recover()

        self.assertEqual(
            result["status"], "rolled_back"
        )

        self.assertEqual(self.config.read_bytes(), self.old)
        self.assertIsNone(read_journal(self.root))

    def test_failure_after_file_replacement(self):
        self.make_transaction()

        def replace_then_fail(path, data):
            _atomic_replace(path, data)
            raise OSError("failure after replacement")

        with patch(
            "funkgateway.backup_recovery._atomic_replace",
            side_effect=replace_then_fail,
        ):
            with self.assertRaises(BackupRecoveryError):
                self.recover()

        self.assertEqual(self.config.read_bytes(), self.old)

        self.assertEqual(
            read_journal(self.root)["state"],
            "ROLLING_BACK",
        )

        self.recover()

        self.assertEqual(self.config.read_bytes(), self.old)
        self.assertIsNone(read_journal(self.root))

    def test_private_restored_permissions(self):
        self.make_transaction()

        self.recover()

        self.assertEqual(
            stat.S_IMODE(self.config.stat().st_mode),
            0o600,
        )

    def test_snapshot_retained_after_recovery(self):
        self.make_transaction()

        self.recover()

        self.assertEqual(
            (self.rollback / "config.json").read_bytes(),
            self.old,
        )

    def test_active_configuration_rejected(self):
        self.make_transaction()

        with ConfigLock(self.root):
            with self.assertRaises(ConfigLockBusy):
                self.recover()

        self.assertEqual(self.config.read_bytes(), self.new)

    def test_recovery_with_existing_lock(self):
        self.make_transaction()

        with ConfigLock(self.root) as lock:
            result = recover_locked_configuration(
                self.root, lock
            )

            self.assertTrue(lock.acquired)

        self.assertEqual(
            result["status"], "rolled_back"
        )

    def test_unacquired_lock_rejected(self):
        self.make_transaction()

        with self.assertRaises(BackupRecoveryError):
            recover_locked_configuration(
                self.root,
                ConfigLock(self.root),
            )

        self.assertEqual(self.config.read_bytes(), self.new)

    def test_second_recovery_is_clean(self):
        self.make_transaction()

        self.recover()

        result = self.recover()

        self.assertEqual(result["status"], "clean")


if __name__ == "__main__":
    unittest.main()
