"""Zello archive integration with artificial credentials."""

import json
import tempfile
import unittest

from pathlib import Path
from unittest.mock import Mock

from funkgateway.config_backup import (
    BackupError,
    build_manifest,
    create_backup,
    open_backup,
    pack_backup,
    unpack_backup,
)

from funkgateway.backup_restore import (
    prepare_restore_files,
)

from funkgateway.backup_storage import (
    write_backup_file,
)

from funkgateway.backup_coordinator import (
    prepare_backup_restore,
    restore_preview,
    execute_prepared_restore,
)

from funkgateway.backup_transaction import (
    restore_transaction,
)

from funkgateway.backup_zello_credentials import (
    ZELLO_CREDENTIALS_FILE,
    ZelloCredentialError,
)


class BackupZelloArchiveTests(unittest.TestCase):

    PASSWORD = "artificial-backup-password"
    SECRET = "artificial-zello-secret"

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.root = Path(self.temp.name)

        self.source = self.root / "source"
        self.target = self.root / "target"

        self.source.mkdir(mode=0o700)
        self.target.mkdir(mode=0o700)

        self.config = json.dumps({
            "zello": {
                "username": "TestUser",
                "channel": "TestChannel",
            }
        }).encode()

        config_path = self.source / "config.json"
        config_path.write_bytes(self.config)
        config_path.chmod(0o600)

        self.credentials = json.dumps({
            "username": "TestUser",
            "password": self.SECRET,
            "token": "artificial-token",
        }).encode()

        self.backend = Mock()
        self.backend.get_password.return_value = (
            self.credentials.decode()
        )

    def files(self):
        return {
            "config.json": self.config,
            ZELLO_CREDENTIALS_FILE: self.credentials,
        }

    def create(self, **kwargs):
        kwargs.setdefault("include_zello", True)

        return create_backup(
            self.source,
            self.PASSWORD,
            "test",
            zello_backend=self.backend,
            **kwargs,
        )

    def prepared(self):
        path = self.root / "test.fgbackup"

        write_backup_file(
            path,
            self.create(),
        )

        return prepare_backup_restore(
            path,
            self.PASSWORD,
            self.target,
        )

    def test_archive_roundtrip(self):
        _, restored = unpack_backup(
            pack_backup(self.files(), "test")
        )

        self.assertEqual(restored, self.files())

    def test_credentials_in_encrypted_archive(self):
        blob = self.create()

        self.assertNotIn(
            self.SECRET.encode(), blob
        )

        _, files = open_backup(
            blob, self.PASSWORD
        )

        self.assertEqual(
            json.loads(files[ZELLO_CREDENTIALS_FILE]),
            json.loads(self.credentials),
        )

    def test_default_export_does_not_read_keyring(self):
        blob = create_backup(
            self.source,
            self.PASSWORD,
            "test",
            zello_backend=self.backend,
        )

        self.backend.get_password.assert_not_called()

        _, files = open_backup(blob, self.PASSWORD)

        self.assertNotIn(
            ZELLO_CREDENTIALS_FILE, files
        )

    def test_missing_credentials_reported(self):
        self.backend.get_password.return_value = None
        report = {}

        blob = create_backup(
            self.source,
            self.PASSWORD,
            "test",
            include_zello=True,
            zello_backend=self.backend,
            report_callback=report.update,
        )

        _, files = open_backup(blob, self.PASSWORD)

        self.assertIn("config.json", files)
        self.assertNotIn(ZELLO_CREDENTIALS_FILE, files)
        self.assertFalse(report["has_zello_credentials"])

    def test_unconfigured_zello_empty_keyring_archive(self):
        self.backend.get_password.return_value = None

        config = self.source / "config.json"
        config.write_bytes(b'{"zello":{"username":""}}')

        blob = create_backup(
            self.source,
            self.PASSWORD,
            "test",
            include_zello=True,
            zello_backend=self.backend,
        )

        _, files = open_backup(blob, self.PASSWORD)

        self.assertIn("config.json", files)
        self.assertNotIn(ZELLO_CREDENTIALS_FILE, files)

    def test_mismatched_username_rejected(self):
        files = self.files()

        files["config.json"] = (
            b'{"zello":{"username":"OtherUser"}}'
        )

        with self.assertRaises(ZelloCredentialError):
            pack_backup(files, "test")

    def test_invalid_credentials_rejected(self):
        files = self.files()
        files[ZELLO_CREDENTIALS_FILE] = b"invalid"

        with self.assertRaises(ZelloCredentialError):
            pack_backup(files, "test")

    def test_default_manifest_rejects_archive_secret(self):
        with self.assertRaises(BackupError):
            build_manifest(self.files(), "test")

    def test_direct_transaction_rejects_secret(self):
        with self.assertRaises(BackupError):
            restore_transaction(
                self.files(),
                self.target,
                confirmed=True,
            )

        self.assertEqual(
            list(self.target.iterdir()), []
        )

    def test_restore_preparation_strips_secret(self):
        files, warnings = prepare_restore_files(
            self.files(),
            self.target,
        )

        self.assertEqual(
            files,
            {"config.json": self.config},
        )

        self.assertEqual(warnings, [])

    def test_prepared_secret_stored_separately(self):
        prepared = self.prepared()

        self.assertNotIn(
            ZELLO_CREDENTIALS_FILE,
            prepared.files,
        )

        self.assertEqual(
            json.loads(prepared.zello_credentials),
            json.loads(self.credentials),
        )

    def test_preview_and_repr_do_not_expose_secret(self):
        prepared = self.prepared()
        preview = restore_preview(prepared)

        self.assertTrue(
            preview["has_zello_credentials"]
        )

        self.assertNotIn(
            self.SECRET, repr(prepared)
        )

        self.assertNotIn(
            self.SECRET, repr(preview)
        )

    def test_file_restore_never_writes_credentials(self):
        prepared = self.prepared()

        previous = self.target / "config.json"
        previous.write_bytes(b'{"old":true}')
        previous.chmod(0o600)

        execute_prepared_restore(
            prepared,
            confirmed=True,
        )

        for path in self.target.rglob("*"):
            self.assertNotEqual(
                path.name,
                ZELLO_CREDENTIALS_FILE,
            )

            if path.is_file():
                self.assertNotIn(
                    self.SECRET.encode(),
                    path.read_bytes(),
                )

        self.backend.set_password.assert_not_called()

    def test_plaintext_source_secret_not_collected(self):
        secret_file = self.source / ZELLO_CREDENTIALS_FILE
        secret_file.write_bytes(self.credentials)
        secret_file.chmod(0o600)

        blob = self.create(include_zello=False)

        _, files = open_backup(blob, self.PASSWORD)

        self.assertNotIn(
            ZELLO_CREDENTIALS_FILE, files
        )

    def test_old_archive_remains_supported(self):
        files = {"config.json": self.config}

        _, restored = unpack_backup(
            pack_backup(files, "test")
        )

        self.assertEqual(restored, files)


if __name__ == "__main__":
    unittest.main()
