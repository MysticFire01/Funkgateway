"""Controlled rollback snapshot cleanup tests."""

from unittest.mock import patch

import test_backup_retention_plan as plan_tests

from funkgateway.backup_retention import (
    BackupRetentionError,
    cleanup_rollback_snapshots,
)

from funkgateway.backup_journal import (
    build_journal,
    create_journal,
)

from funkgateway.config_lock import ConfigLock

import unittest


class BackupRetentionCleanupTests(unittest.TestCase):

    setUp = plan_tests.BackupRetentionPlanTests.setUp
    snapshot = plan_tests.BackupRetentionPlanTests.snapshot
    populate = plan_tests.BackupRetentionPlanTests.populate
    plan = plan_tests.BackupRetentionPlanTests.plan
    candidate_names = plan_tests.BackupRetentionPlanTests.candidate_names

    def cleanup(self, **kwargs):
        kwargs.setdefault("confirmed", True)

        return cleanup_rollback_snapshots(
            self.root,
            self.lock,
            **kwargs,
        )

    def test_confirmation_required(self):
        folders = self.populate()

        with self.assertRaises(BackupRetentionError):
            self.cleanup(confirmed=False)

        self.assertTrue(
            all(folder.exists() for folder in folders)
        )

    def test_keep_three_newest(self):
        folders = self.populate()

        result = self.cleanup()

        self.assertFalse(folders[0].exists())
        self.assertFalse(folders[1].exists())

        self.assertTrue(
            all(folder.exists() for folder in folders[2:])
        )

        self.assertEqual(len(result["removed"]), 2)
        self.assertEqual(result["errors"], [])

    def test_oldest_removed_first(self):
        folders = self.populate()

        result = self.cleanup()

        self.assertEqual(
            result["removed"],
            [folders[0].name, folders[1].name],
        )

    def test_custom_keep_count(self):
        folders = self.populate()

        self.cleanup(keep=4)

        self.assertFalse(folders[0].exists())

        self.assertTrue(
            all(folder.exists() for folder in folders[1:])
        )

    def test_unknown_snapshot_preserved(self):
        self.populate()

        unknown = self.snapshot(0, "UNKNOWN")

        self.cleanup()

        self.assertTrue(unknown.exists())

    def test_unrelated_directory_preserved(self):
        self.populate()

        other = self.root / "unrelated"
        other.mkdir()

        sentinel = other / "important.txt"
        sentinel.write_bytes(b"keep")

        self.cleanup()

        self.assertEqual(
            sentinel.read_bytes(), b"keep"
        )

    def test_active_journal_blocks_cleanup(self):
        folders = self.populate()

        journal = build_journal(
            folders[-1].name,
            {
                "config.json": (
                    self.data, 0o600
                ),
            },
        )

        create_journal(self.root, journal)

        result = self.cleanup()

        self.assertTrue(result["blocked"])
        self.assertEqual(result["removed"], [])

        self.assertTrue(
            all(folder.exists() for folder in folders)
        )

    def test_unknown_file_preserves_snapshot(self):
        folders = self.populate()

        extra = folders[0] / "important.txt"
        extra.write_bytes(b"keep")
        extra.chmod(0o600)

        self.cleanup()

        self.assertTrue(folders[0].exists())

        self.assertEqual(
            extra.read_bytes(), b"keep"
        )

    def test_symlink_preserves_snapshot_and_target(self):
        folders = self.populate()

        outside = self.root / "important.json"
        outside.write_bytes(self.data)

        config = folders[0] / "config.json"
        config.unlink()
        config.symlink_to(outside)

        self.cleanup()

        self.assertTrue(config.is_symlink())

        self.assertEqual(
            outside.read_bytes(), self.data
        )

    def test_cleanup_reports_payload_size(self):
        self.populate()

        result = self.cleanup()

        self.assertEqual(
            result["removed_payload_bytes"],
            2 * len(self.data),
        )

    def test_repeated_cleanup_is_empty(self):
        self.populate()

        self.cleanup()

        result = self.cleanup()

        self.assertEqual(result["removed"], [])
        self.assertEqual(result["errors"], [])

    def test_unacquired_lock_rejected(self):
        folders = self.populate()

        with self.assertRaises(BackupRetentionError):
            cleanup_rollback_snapshots(
                self.root,
                ConfigLock(self.root),
                confirmed=True,
            )

        self.assertTrue(
            all(folder.exists() for folder in folders)
        )

    def test_deletion_error_stops_cleanup(self):
        folders = self.populate()

        with patch(
            "funkgateway.backup_retention.shutil.rmtree",
            side_effect=OSError("artificial failure"),
        ):
            result = self.cleanup()

        self.assertEqual(result["removed"], [])
        self.assertEqual(len(result["errors"]), 1)

        self.assertTrue(
            all(folder.exists() for folder in folders)
        )

    def test_eligibility_checked_again(self):
        folders = self.populate()

        from funkgateway.backup_retention import (
            plan_snapshot_retention,
        )

        calls = []

        def plan(target, lock, **kwargs):
            calls.append(1)

            if len(calls) == 2:
                extra = folders[0] / "important.txt"
                extra.write_bytes(b"keep")
                extra.chmod(0o600)

            return plan_snapshot_retention(
                target,
                lock,
                **kwargs,
            )

        with patch(
            "funkgateway.backup_retention.plan_snapshot_retention",
            side_effect=plan,
        ):
            result = self.cleanup()

        self.assertTrue(folders[0].exists())
        self.assertFalse(folders[1].exists())

        self.assertEqual(
            result["skipped"][0]["reason"],
            "eligibility_changed",
        )

    def test_fewer_than_three_snapshots_preserved(self):
        folders = [
            self.snapshot(number)
            for number in range(1, 3)
        ]

        result = self.cleanup()

        self.assertEqual(result["removed"], [])

        self.assertTrue(
            all(folder.exists() for folder in folders)
        )


if __name__ == "__main__":
    unittest.main()
