"""Tests for restoration with a persistent startup interlock."""

import json
import tempfile
import unittest

from pathlib import Path
from types import MappingProxyType
from unittest.mock import patch

from funkgateway.config_backup import BackupError
from funkgateway.config_lock import ConfigLock

from funkgateway.backup_coordinator import (
    PreparedRestore,
    execute_prepared_restore,
)

from funkgateway.backup_startup_guard import (
    StartupGuardError,
    activate_startup_guard,
    startup_guard_active,
)

from funkgateway.backup_transaction import (
    restore_transaction,
)


class BackupGuardedRestoreTests(unittest.TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.root = Path(self.temp.name)
        self.root.chmod(0o700)

        self.config = self.root / "config.json"

        self.original = b'{"original":true}'

        self.restored = (
            b'{"operating_mode":"pc",'
            b'"ptt_method":"Testmodus"}'
        )

        self.config.write_bytes(self.original)
        self.config.chmod(0o600)

        self.prepared = PreparedRestore(
            target=self.root,
            application_version="0.6.132",
            created_at="2026-12-12T12:00:00+00:00",
            file_count=1,
            total_size=len(self.restored),
            warnings=(),
            has_mumble_settings=False,
            files=MappingProxyType({
                "config.json": self.restored,
            }),
        )

    def restore(self, **overrides):
        options = {
            "confirmed": True,
            "require_startup_review": True,
        }

        options.update(overrides)

        return execute_prepared_restore(
            self.prepared,
            **options,
        )

    def test_successful_restore_keeps_guard(self):
        result = self.restore()

        self.assertTrue(
            result["startup_review_required"]
        )

        self.assertTrue(
            startup_guard_active(self.root)
        )

        self.assertEqual(
            self.config.read_bytes(),
            self.restored,
        )

    def test_guard_exists_before_transaction(self):

        def transaction(files, target, **kwargs):
            self.assertTrue(
                startup_guard_active(self.root)
            )

            self.assertEqual(
                self.config.read_bytes(),
                self.original,
            )

            return restore_transaction(
                files,
                target,
                **kwargs,
            )

        with patch(
            "funkgateway.backup_coordinator."
            "restore_transaction",
            side_effect=transaction,
        ):
            self.restore()

    def test_guard_uses_same_acquired_lock(self):

        def activate(target, lock):
            self.assertTrue(lock.acquired)
            self.assertEqual(
                lock.config_dir,
                self.root,
            )

            return activate_startup_guard(
                target,
                lock,
            )

        with patch(
            "funkgateway.backup_startup_guard."
            "activate_startup_guard",
            side_effect=activate,
        ) as activation:
            self.restore()

        activation.assert_called_once()

    def test_busy_configuration_does_not_create_guard(self):
        with ConfigLock(self.root):
            with self.assertRaises(Exception):
                self.restore()

        self.assertFalse(
            startup_guard_active(self.root)
        )

        self.assertEqual(
            self.config.read_bytes(),
            self.original,
        )

    def test_unconfirmed_restore_does_not_create_guard(self):
        with self.assertRaises(BackupError):
            self.restore(confirmed=False)

        self.assertFalse(
            startup_guard_active(self.root)
        )

    def test_invalid_guard_option_rejected(self):
        for value in (1, "yes", None):
            with self.assertRaises(BackupError):
                self.restore(
                    require_startup_review=value
                )

        self.assertFalse(
            startup_guard_active(self.root)
        )

    def test_failed_validation_does_not_create_guard(self):
        with patch(
            "funkgateway.backup_validation."
            "validate_backup_contents",
            side_effect=BackupError(
                "artificial validation failure"
            ),
        ):
            with self.assertRaises(BackupError):
                self.restore()

        self.assertFalse(
            startup_guard_active(self.root)
        )

        self.assertEqual(
            self.config.read_bytes(),
            self.original,
        )

    def test_guard_failure_prevents_transaction(self):
        with patch(
            "funkgateway.backup_startup_guard."
            "activate_startup_guard",
            side_effect=StartupGuardError(
                "artificial guard failure"
            ),
        ):
            with patch(
                "funkgateway.backup_coordinator."
                "restore_transaction"
            ) as transaction:
                with self.assertRaises(
                    StartupGuardError
                ):
                    self.restore()

                transaction.assert_not_called()

        self.assertEqual(
            self.config.read_bytes(),
            self.original,
        )

    def test_unknown_guard_result_prevents_restore(self):
        with patch(
            "funkgateway.backup_startup_guard."
            "activate_startup_guard",
            return_value=None,
        ):
            with patch(
                "funkgateway.backup_coordinator."
                "restore_transaction"
            ) as transaction:
                with self.assertRaises(BackupError):
                    self.restore()

                transaction.assert_not_called()

    def test_transaction_failure_preserves_guard(self):
        with patch(
            "funkgateway.backup_coordinator."
            "restore_transaction",
            side_effect=BackupError(
                "artificial transaction failure"
            ),
        ):
            with self.assertRaises(BackupError):
                self.restore()

        self.assertTrue(
            startup_guard_active(self.root)
        )

        self.assertEqual(
            self.config.read_bytes(),
            self.original,
        )

    def test_existing_guard_remains_active(self):
        with ConfigLock(self.root) as lock:
            activate_startup_guard(
                self.root,
                lock,
            )

        self.restore()

        self.assertTrue(
            startup_guard_active(self.root)
        )

    def test_pending_journal_prevents_restore(self):
        with patch(
            "funkgateway.backup_coordinator."
            "read_journal",
            return_value={"state": "APPLYING"},
        ):
            with patch(
                "funkgateway.backup_coordinator."
                "restore_transaction"
            ) as transaction:
                with self.assertRaises(BackupError):
                    self.restore()

                transaction.assert_not_called()

        self.assertFalse(
            startup_guard_active(self.root)
        )

    def test_legacy_internal_operation_unchanged(self):
        result = self.restore(
            require_startup_review=False
        )

        self.assertFalse(
            startup_guard_active(self.root)
        )

        self.assertNotIn(
            "startup_review_required",
            result,
        )

        self.assertEqual(
            self.config.read_bytes(),
            self.restored,
        )

    def test_lock_released_after_guarded_restore(self):
        self.restore()

        with ConfigLock(self.root) as lock:
            self.assertTrue(lock.acquired)

        self.assertTrue(
            startup_guard_active(self.root)
        )

    def test_rollback_snapshot_preserves_original(self):
        result = self.restore()

        snapshot = Path(
            result["rollback_directory"]
        )

        self.assertEqual(
            (snapshot / "config.json").read_bytes(),
            self.original,
        )


if __name__ == "__main__":
    unittest.main()
