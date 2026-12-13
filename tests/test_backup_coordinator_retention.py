"""Integration tests for automatic post-restore retention."""

import tempfile
import unittest

from pathlib import Path
from types import MappingProxyType
from unittest.mock import patch

from funkgateway.backup_coordinator import (
    PreparedRestore,
    execute_prepared_restore,
)

from funkgateway.backup_retention import (
    list_rollback_snapshots,
)

from funkgateway.backup_transaction import (
    RestoreTransactionError,
)

from funkgateway.config_backup import BackupError
from funkgateway.config_lock import ConfigLock


class BackupCoordinatorRetentionTests(unittest.TestCase):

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

        self.prepared = PreparedRestore(
            target=self.root,
            application_version="test",
            created_at="2026-01-01T00:00:00+00:00",
            file_count=1,
            total_size=len(self.NEW),
            warnings=(),
            has_mumble_settings=False,
            files=MappingProxyType({
                "config.json": self.NEW,
            }),
        )

    def restore(self, **kwargs):
        kwargs.setdefault("confirmed", True)

        return execute_prepared_restore(
            self.prepared,
            **kwargs,
        )

    def inventory(self):
        return list_rollback_snapshots(self.root)

    def test_cleanup_disabled_by_default(self):
        for _ in range(4):
            result = self.restore()

        self.assertEqual(len(self.inventory()), 4)
        self.assertNotIn("cleanup", result)

    def test_enabled_cleanup_keeps_three_snapshots(self):
        for _ in range(5):
            result = self.restore(
                automatic_cleanup=True
            )

        self.assertEqual(len(self.inventory()), 3)

        self.assertEqual(
            result["cleanup"]["status"],
            "completed",
        )

    def test_custom_retention_count(self):
        for _ in range(4):
            self.restore(
                automatic_cleanup=True,
                retention_count=2,
            )

        self.assertEqual(len(self.inventory()), 2)

    def test_latest_snapshot_preserved(self):
        for _ in range(5):
            result = self.restore(
                automatic_cleanup=True
            )

        self.assertTrue(
            result["rollback_directory"].is_dir()
        )

    def test_cleanup_holds_configuration_lock(self):
        observed = []

        def cleanup(target, lock, **kwargs):
            self.assertIsInstance(lock, ConfigLock)
            self.assertTrue(lock.acquired)
            self.assertEqual(lock.config_dir, self.root)

            observed.append(True)

            return {
                "blocked": False,
                "removed": [],
                "errors": [],
            }

        with patch(
            "funkgateway.backup_coordinator.cleanup_rollback_snapshots",
            side_effect=cleanup,
        ):
            self.restore(automatic_cleanup=True)

        self.assertEqual(observed, [True])

    def test_cleanup_not_called_after_restore_failure(self):
        with patch(
            "funkgateway.backup_coordinator.restore_transaction",
            side_effect=RestoreTransactionError(
                "artificial restore failure"
            ),
        ):
            with patch(
                "funkgateway.backup_coordinator.cleanup_rollback_snapshots"
            ) as cleanup:

                with self.assertRaises(
                    RestoreTransactionError
                ):
                    self.restore(
                        automatic_cleanup=True
                    )

                cleanup.assert_not_called()

    def test_cleanup_exception_does_not_invalidate_restore(self):
        with patch(
            "funkgateway.backup_coordinator.cleanup_rollback_snapshots",
            side_effect=OSError("artificial cleanup failure"),
        ):
            result = self.restore(
                automatic_cleanup=True
            )

        self.assertEqual(
            self.config.read_bytes(),
            self.NEW,
        )

        self.assertEqual(
            result["cleanup"]["status"],
            "warning",
        )

        self.assertTrue(
            result["rollback_directory"].exists()
        )

    def test_reported_cleanup_error_is_warning(self):
        with patch(
            "funkgateway.backup_coordinator.cleanup_rollback_snapshots",
            return_value={
                "blocked": False,
                "removed": [],
                "errors": [
                    {"reason": "cleanup_failed"}
                ],
            },
        ):
            result = self.restore(
                automatic_cleanup=True
            )

        self.assertEqual(
            result["cleanup"]["status"],
            "warning",
        )

        self.assertEqual(
            self.config.read_bytes(),
            self.NEW,
        )

    def test_unprotected_current_snapshot_blocks_cleanup(self):
        with patch(
            "funkgateway.backup_coordinator.plan_snapshot_retention",
            return_value={
                "blocked": False,
                "retained": [],
                "candidates": [],
            },
        ):
            with patch(
                "funkgateway.backup_coordinator.cleanup_rollback_snapshots"
            ) as cleanup:

                result = self.restore(
                    automatic_cleanup=True
                )

                cleanup.assert_not_called()

        self.assertEqual(
            result["cleanup"]["status"],
            "skipped",
        )

        self.assertTrue(
            result["rollback_directory"].exists()
        )

    def test_unknown_snapshot_preserved(self):
        unknown = (
            self.root / ".fgrestore-rollback-unknown"
        )

        unknown.mkdir(mode=0o700)

        for _ in range(5):
            self.restore(
                automatic_cleanup=True
            )

        self.assertTrue(unknown.exists())
        self.assertEqual(len(self.inventory()), 4)

    def test_invalid_cleanup_option_rejected(self):
        with self.assertRaises(BackupError):
            self.restore(automatic_cleanup="yes")

        self.assertEqual(
            self.config.read_bytes(),
            self.OLD,
        )

    def test_invalid_retention_count_rejected(self):
        for value in (0, 101, True, "3"):
            with self.subTest(value=value):
                with self.assertRaises(BackupError):
                    self.restore(
                        automatic_cleanup=True,
                        retention_count=value,
                    )

        self.assertEqual(
            self.config.read_bytes(),
            self.OLD,
        )


if __name__ == "__main__":
    unittest.main()
