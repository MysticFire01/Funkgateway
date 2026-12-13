"""Read-only planning tests for rollback snapshot retention."""

import json
import os
import tempfile
import unittest

from datetime import datetime, timedelta, timezone
from pathlib import Path

from funkgateway.backup_retention import (
    RESULT_FILENAME,
    BackupRetentionError,
    plan_snapshot_retention,
)

from funkgateway.backup_journal import (
    build_journal,
    create_journal,
)

from funkgateway.config_lock import ConfigLock
from funkgateway.config_backup import BackupError


class BackupRetentionPlanTests(unittest.TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.root = Path(self.temp.name)
        self.root.chmod(0o700)

        self.lock = ConfigLock(self.root)
        self.lock.acquire()
        self.addCleanup(self.lock.release)

        self.start = datetime(
            2026, 1, 1,
            tzinfo=timezone.utc,
        )

        self.data = b'{"artificial": true}'

    def snapshot(self, number, status="COMMITTED"):
        name = (
            f".fgrestore-rollback-test-{number}"
        )

        folder = self.root / name
        folder.mkdir(mode=0o700)

        config = folder / "config.json"
        config.write_bytes(self.data)
        config.chmod(0o600)

        if status != "UNKNOWN":
            marker = folder / RESULT_FILENAME

            result = {
                "version": 1,
                "snapshot": name,
                "status": status,
                "completed_at": (
                    self.start
                    + timedelta(days=number)
                ).isoformat(),
                "file_count": 1,
                "total_size": len(self.data),
            }

            marker.write_text(
                json.dumps(result),
                encoding="utf-8",
            )

            marker.chmod(0o600)

        return folder

    def plan(self, **kwargs):
        return plan_snapshot_retention(
            self.root,
            self.lock,
            **kwargs,
        )

    def populate(self):
        return [
            self.snapshot(number)
            for number in range(1, 6)
        ]

    def candidate_names(self, plan):
        return {
            item["name"]
            for item in plan["candidates"]
        }

    def test_empty_inventory(self):
        plan = self.plan()

        self.assertFalse(plan["blocked"])
        self.assertEqual(plan["candidates"], [])
        self.assertEqual(plan["reclaimable_bytes"], 0)

    def test_keep_three_newest(self):
        folders = self.populate()

        plan = self.plan()

        self.assertEqual(
            self.candidate_names(plan),
            {folders[0].name, folders[1].name},
        )

        self.assertEqual(len(plan["retained"]), 3)

    def test_custom_retention_count(self):
        self.populate()

        plan = self.plan(keep=4)

        self.assertEqual(len(plan["candidates"]), 1)

    def test_invalid_retention_count(self):
        for value in (0, -1, 101, True, "3"):
            with self.subTest(value=value):
                with self.assertRaises(
                    BackupRetentionError
                ):
                    self.plan(keep=value)

    def test_unknown_snapshot_always_retained(self):
        self.populate()

        unknown = self.snapshot(0, "UNKNOWN")

        self.assertNotIn(
            unknown.name,
            self.candidate_names(self.plan()),
        )

    def test_rolled_back_snapshot_counts_as_completed(self):
        self.snapshot(1, "ROLLED_BACK")

        for number in range(2, 5):
            self.snapshot(number)

        plan = self.plan()

        self.assertEqual(
            plan["candidates"][0]["status"],
            "ROLLED_BACK",
        )

    def test_active_journal_blocks_every_candidate(self):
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

        plan = self.plan()

        self.assertTrue(plan["blocked"])
        self.assertEqual(plan["candidates"], [])
        self.assertEqual(len(plan["retained"]), 5)

    def test_corrupted_journal_blocks_planning(self):
        journal = (
            self.root / ".fgrestore-journal.json"
        )

        journal.write_bytes(b"broken")
        journal.chmod(0o600)

        with self.assertRaises(BackupError):
            self.plan()

    def test_unknown_file_protects_snapshot(self):
        folders = self.populate()

        extra = folders[0] / "unknown.txt"
        extra.write_bytes(b"keep")
        extra.chmod(0o600)

        self.assertNotIn(
            folders[0].name,
            self.candidate_names(self.plan()),
        )

    def test_symlink_protects_snapshot(self):
        folders = self.populate()

        config = folders[0] / "config.json"
        config.unlink()

        config.symlink_to(
            folders[-1] / "config.json"
        )

        self.assertNotIn(
            folders[0].name,
            self.candidate_names(self.plan()),
        )

    def test_hardlink_protects_snapshot(self):
        folders = self.populate()

        os.link(
            folders[0] / "config.json",
            self.root / "other.json",
        )

        self.assertNotIn(
            folders[0].name,
            self.candidate_names(self.plan()),
        )

    def test_insecure_file_permissions_protect_snapshot(self):
        folders = self.populate()

        (folders[0] / "config.json").chmod(0o644)

        self.assertNotIn(
            folders[0].name,
            self.candidate_names(self.plan()),
        )

    def test_size_mismatch_protects_snapshot(self):
        folders = self.populate()

        (folders[0] / "config.json").write_bytes(
            b"different length"
        )

        self.assertNotIn(
            folders[0].name,
            self.candidate_names(self.plan()),
        )

    def test_nested_directory_protects_snapshot(self):
        folders = self.populate()

        nested = folders[0] / "profiles" / "nested"
        nested.mkdir(parents=True, mode=0o700)
        nested.parent.chmod(0o700)

        self.assertNotIn(
            folders[0].name,
            self.candidate_names(self.plan()),
        )

    def test_reclaimable_size(self):
        self.populate()

        self.assertEqual(
            self.plan()["reclaimable_bytes"],
            2 * len(self.data),
        )

    def test_unacquired_lock_rejected(self):
        with self.assertRaises(BackupRetentionError):
            plan_snapshot_retention(
                self.root,
                ConfigLock(self.root),
            )

    def test_planning_does_not_modify_files(self):
        self.populate()

        def inventory():
            return {
                path.relative_to(self.root).as_posix():
                    path.read_bytes()
                for path in self.root.rglob("*")
                if path.is_file()
            }

        before = inventory()

        self.plan()

        self.assertEqual(inventory(), before)


if __name__ == "__main__":
    unittest.main()
