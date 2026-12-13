"""Tests for optional post-restore Zello credentials."""

import json
import tempfile
import unittest

from pathlib import Path
from types import MappingProxyType
from unittest.mock import patch

from funkgateway.backup_coordinator import (
    PreparedRestore,
    execute_prepared_restore,
)

from funkgateway.config_backup import BackupError
from funkgateway.backup_transaction import (
    RestoreTransactionError,
)

from test_backup_zello_credentials import FakeKeyring


class BackupZelloRestoreTests(unittest.TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.root = Path(self.temp.name)
        self.root.chmod(0o700)

        self.config = self.root / "config.json"
        self.old = b'{"previous":true}'

        self.config.write_bytes(self.old)
        self.config.chmod(0o600)

        self.new = json.dumps({
            "zello": {
                "username": "TestUser",
            },
        }).encode()

        self.secret = json.dumps({
            "username": "TestUser",
            "password": "artificial-password",
            "token": "artificial-token",
        }).encode()

        self.backend = FakeKeyring()

    def prepared(self, credentials=True):
        return PreparedRestore(
            target=self.root,
            application_version="test",
            created_at="2026-01-01T00:00:00+00:00",
            file_count=1,
            total_size=len(self.new),
            warnings=(),
            has_mumble_settings=False,
            files=MappingProxyType({
                "config.json": self.new,
            }),
            zello_credentials=(
                self.secret if credentials else None
            ),
        )

    def restore(self, **kwargs):
        kwargs.setdefault("confirmed", True)
        kwargs.setdefault("zello_backend", self.backend)

        return execute_prepared_restore(
            self.prepared(),
            **kwargs,
        )

    def test_default_does_not_restore_credentials(self):
        result = self.restore()

        self.assertNotIn("zello", result)
        self.assertEqual(self.backend.writes, 0)
        self.assertEqual(self.config.read_bytes(), self.new)

    def test_explicit_restore(self):
        result = self.restore(restore_zello=True)

        self.assertEqual(
            result["zello"]["status"],
            "restored",
        )

        self.assertEqual(
            json.loads(self.backend.value),
            json.loads(self.secret),
        )

    def test_existing_credentials_protected(self):
        self.backend.value = "previous artificial entry"

        result = self.restore(restore_zello=True)

        self.assertEqual(
            result["zello"]["status"],
            "warning",
        )

        self.assertEqual(
            self.backend.value,
            "previous artificial entry",
        )

        self.assertEqual(
            self.config.read_bytes(),
            self.new,
        )

    def test_explicit_overwrite(self):
        self.backend.value = "previous artificial entry"

        result = self.restore(
            restore_zello=True,
            overwrite_zello=True,
        )

        self.assertEqual(
            result["zello"]["status"],
            "restored",
        )

    def test_no_credentials_after_failed_file_restore(self):
        with patch(
            "funkgateway.backup_coordinator.restore_transaction",
            side_effect=RestoreTransactionError("test"),
        ):
            with self.assertRaises(RestoreTransactionError):
                self.restore(restore_zello=True)

        self.assertEqual(self.backend.writes, 0)

    def test_real_keyring_blocked_for_custom_target(self):
        with self.assertRaises(BackupError):
            self.restore(
                restore_zello=True,
                zello_backend=None,
            )

        self.assertEqual(self.config.read_bytes(), self.old)

    def test_missing_credentials_rejected(self):
        with self.assertRaises(BackupError):
            execute_prepared_restore(
                self.prepared(credentials=False),
                confirmed=True,
                restore_zello=True,
                zello_backend=self.backend,
            )

        self.assertEqual(self.config.read_bytes(), self.old)

    def test_overwrite_requires_restore_option(self):
        with self.assertRaises(BackupError):
            self.restore(overwrite_zello=True)

        self.assertEqual(self.backend.writes, 0)

    def test_invalid_option_rejected(self):
        with self.assertRaises(BackupError):
            self.restore(restore_zello="yes")

    def test_mismatched_username_rejected(self):
        self.secret = json.dumps({
            "username": "DifferentUser",
            "password": "artificial",
            "token": "",
        }).encode()

        with self.assertRaises(BackupError):
            self.restore(restore_zello=True)

        self.assertEqual(self.config.read_bytes(), self.old)

    def test_changed_configuration_blocks_keyring_write(self):
        with patch(
            "funkgateway.backup_coordinator._read_regular_file",
            return_value=self.old,
        ):
            result = self.restore(restore_zello=True)

        self.assertEqual(
            result["zello"]["status"],
            "warning",
        )

        self.assertEqual(self.backend.writes, 0)

    def test_pending_journal_blocks_keyring_write(self):
        with patch(
            "funkgateway.backup_coordinator.read_journal",
            return_value={"state": "APPLYING"},
        ):
            result = self.restore(restore_zello=True)

        self.assertEqual(
            result["zello"]["status"],
            "warning",
        )

        self.assertEqual(self.backend.writes, 0)

    def test_keyring_failure_does_not_undo_file_restore(self):
        with patch.object(
            self.backend,
            "set_password",
            side_effect=RuntimeError("artificial failure"),
        ):
            result = self.restore(restore_zello=True)

        self.assertEqual(
            result["zello"]["status"],
            "warning",
        )

        self.assertEqual(
            self.config.read_bytes(),
            self.new,
        )

        self.assertTrue(
            result["rollback_directory"].exists()
        )

    def test_no_plaintext_credential_file(self):
        result = self.restore(restore_zello=True)

        for path in self.root.rglob("*"):
            if path.is_file():
                self.assertNotIn(
                    b"artificial-password",
                    path.read_bytes(),
                )

        self.assertNotIn(
            "artificial-password",
            repr(result),
        )


if __name__ == "__main__":
    unittest.main()
