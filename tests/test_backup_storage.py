"""Tests for protected and atomic backup file storage."""

import os
import stat
import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch

from funkgateway.backup_crypto import (
    encrypt_backup,
    decrypt_backup,
)

from funkgateway.config_backup import (
    BackupError,
    create_backup,
    open_backup,
)

from funkgateway.backup_storage import (
    read_backup_file,
    write_backup_file,
)


class BackupStorageTests(unittest.TestCase):

    PASSWORD = "FunkGateway-Test-2026!"

    @classmethod
    def setUpClass(cls):
        cls.blob = encrypt_backup(
            b"test backup", cls.PASSWORD
        )

        cls.second_blob = encrypt_backup(
            b"second backup", cls.PASSWORD
        )

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.root = Path(self.temp.name)
        self.target = self.root / "test.fgbackup"

    def test_write_and_read(self):
        write_backup_file(self.target, self.blob)

        self.assertEqual(
            read_backup_file(self.target),
            self.blob,
        )

    def test_private_permissions(self):
        write_backup_file(self.target, self.blob)

        self.assertEqual(
            stat.S_IMODE(self.target.stat().st_mode),
            0o600,
        )

    def test_existing_backup_protected(self):
        write_backup_file(self.target, self.blob)

        with self.assertRaises(BackupError):
            write_backup_file(
                self.target, self.second_blob
            )

        self.assertEqual(
            self.target.read_bytes(), self.blob
        )

    def test_explicit_overwrite(self):
        write_backup_file(self.target, self.blob)

        write_backup_file(
            self.target,
            self.second_blob,
            overwrite=True,
        )

        self.assertEqual(
            self.target.read_bytes(), self.second_blob
        )

    def test_no_temporary_files_after_success(self):
        write_backup_file(self.target, self.blob)

        self.assertEqual(
            list(self.root.iterdir()), [self.target]
        )

    def test_replace_failure_preserves_existing_backup(self):
        write_backup_file(self.target, self.blob)

        with patch(
            "funkgateway.backup_storage.os.replace",
            side_effect=OSError("simulated failure"),
        ):
            with self.assertRaises(BackupError):
                write_backup_file(
                    self.target,
                    self.second_blob,
                    overwrite=True,
                )

        self.assertEqual(
            self.target.read_bytes(), self.blob
        )

        self.assertEqual(
            list(self.root.iterdir()), [self.target]
        )

    def test_write_sync_failure(self):
        with patch(
            "funkgateway.backup_storage.os.fsync",
            side_effect=OSError("simulated disk failure"),
        ):
            with self.assertRaises(BackupError):
                write_backup_file(
                    self.target, self.blob
                )

        self.assertFalse(self.target.exists())
        self.assertEqual(list(self.root.iterdir()), [])

    def test_sync_failure_preserves_existing_backup(self):
        write_backup_file(self.target, self.blob)

        with patch(
            "funkgateway.backup_storage.os.fsync",
            side_effect=OSError("simulated disk failure"),
        ):
            with self.assertRaises(BackupError):
                write_backup_file(
                    self.target,
                    self.second_blob,
                    overwrite=True,
                )

        self.assertEqual(
            self.target.read_bytes(), self.blob
        )

    def test_directory_sync_failure_reported(self):
        with patch(
            "funkgateway.backup_storage._sync_directory",
            side_effect=OSError("simulated sync failure"),
        ):
            with self.assertRaisesRegex(
                BackupError, "wurde geschrieben"
            ):
                write_backup_file(
                    self.target, self.blob
                )

        self.assertEqual(
            self.target.read_bytes(), self.blob
        )

    def test_symlink_destination_rejected(self):
        original = self.root / "original.fgbackup"
        original.write_bytes(self.blob)

        self.target.symlink_to(original)

        with self.assertRaises(BackupError):
            write_backup_file(
                self.target,
                self.second_blob,
                overwrite=True,
            )

        self.assertEqual(
            original.read_bytes(), self.blob
        )

    def test_symlink_source_rejected(self):
        original = self.root / "original.fgbackup"
        original.write_bytes(self.blob)

        self.target.symlink_to(original)

        with self.assertRaises(BackupError):
            read_backup_file(self.target)

    def test_symlink_parent_rejected(self):
        original = self.root / "original"
        original.mkdir()

        link = self.root / "link"
        link.symlink_to(
            original, target_is_directory=True
        )

        with self.assertRaises(BackupError):
            write_backup_file(
                link / "test.fgbackup", self.blob
            )

        self.assertEqual(list(original.iterdir()), [])

    def test_directory_as_file_rejected(self):
        self.target.mkdir()

        with self.assertRaises(BackupError):
            read_backup_file(self.target)

    def test_fifo_rejected(self):
        os.mkfifo(self.target)

        with self.assertRaises(BackupError):
            read_backup_file(self.target)

    def test_invalid_extension(self):
        with self.assertRaises(BackupError):
            write_backup_file(
                self.root / "test.json",
                self.blob,
            )

    def test_relative_path_rejected(self):
        with self.assertRaises(BackupError):
            write_backup_file(
                "relative.fgbackup", self.blob
            )

    def test_parent_traversal_rejected(self):
        with self.assertRaises(BackupError):
            write_backup_file(
                self.root / ".." / "test.fgbackup",
                self.blob,
            )

    def test_missing_parent_rejected(self):
        with self.assertRaises(BackupError):
            write_backup_file(
                self.root / "missing" / "test.fgbackup",
                self.blob,
            )

    def test_missing_source_rejected(self):
        with self.assertRaises(BackupError):
            read_backup_file(self.target)

    def test_invalid_blob_rejected(self):
        with self.assertRaises(BackupError):
            write_backup_file(
                self.target, b"not encrypted"
            )

        self.assertFalse(self.target.exists())

    def test_invalid_header_rejected_on_read(self):
        self.target.write_bytes(b"x" * len(self.blob))

        with self.assertRaises(BackupError):
            read_backup_file(self.target)

    def test_oversized_file_rejected(self):
        self.target.write_bytes(self.blob)

        with patch(
            "funkgateway.backup_storage.MAX_BACKUP_SIZE",
            8,
        ):
            with self.assertRaises(BackupError):
                read_backup_file(self.target)

    def test_decrypt_after_disk_roundtrip(self):
        write_backup_file(self.target, self.blob)

        result = decrypt_backup(
            read_backup_file(self.target),
            self.PASSWORD,
        )

        self.assertEqual(result, b"test backup")

    def test_complete_archive_roundtrip(self):
        config = self.root / "config"
        config.mkdir()

        (config / "config.json").write_bytes(
            b'{"test": true}'
        )

        blob = create_backup(
            config,
            self.PASSWORD,
            "0.6.132",
        )

        write_backup_file(self.target, blob)

        manifest, files = open_backup(
            read_backup_file(self.target),
            self.PASSWORD,
        )

        self.assertEqual(
            files["config.json"],
            b'{"test": true}',
        )

        self.assertEqual(
            manifest["application_version"],
            "0.6.132",
        )


if __name__ == "__main__":
    unittest.main()
