"""Integration tests for backup content validation."""

import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch

import test_backup_validation as fixtures

from funkgateway.config_backup import (
    BackupError,
    create_backup,
    pack_backup,
    open_backup,
)

from funkgateway.backup_crypto import encrypt_backup
from funkgateway.backup_storage import write_backup_file

from funkgateway.backup_coordinator import (
    prepare_backup_restore,
    restore_preview,
    execute_prepared_restore,
)

from funkgateway.backup_validation import (
    BackupValidationError,
)


class BackupValidationIntegrationTests(unittest.TestCase):

    PASSWORD = "artificial-backup-password"

    @classmethod
    def setUpClass(cls):
        fixtures.BackupValidationTests.setUpClass()
        cls.fixture = fixtures.BackupValidationTests()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.root = Path(self.temp.name)
        self.source = self.root / "source"
        self.target = self.root / "target"

        self.source.mkdir(mode=0o700)
        self.target.mkdir(mode=0o700)

        (self.source / "config.json").write_bytes(b"{}")

    def create(self):
        return create_backup(
            self.source,
            self.PASSWORD,
            "test",
            include_assets=False,
        )

    def prepare(self, files):
        path = self.root / "test.fgbackup"

        blob = encrypt_backup(
            pack_backup(files, "test"),
            self.PASSWORD,
        )

        write_backup_file(
            path,
            blob,
            overwrite=True,
        )

        return prepare_backup_restore(
            path,
            self.PASSWORD,
            self.target,
        )

    def certificate_files(self, start=-1, end=1):
        return {
            "config.json": b"{}",
            "mumble_certificates/test.cert.pem":
                self.fixture.certificate(start, end),
            "mumble_certificates/test.key.pem":
                self.fixture.private,
        }

    def test_valid_recording_export(self):
        recording = self.fixture.wav_data()

        (self.source / "rufzeichen.wav").write_bytes(
            recording
        )

        _, files = open_backup(
            self.create(), self.PASSWORD
        )

        self.assertEqual(
            files["rufzeichen.wav"],
            recording,
        )

    def test_invalid_recording_blocks_export(self):
        (self.source / "rufzeichen.wav").write_bytes(
            b"invalid"
        )

        with self.assertRaises(BackupValidationError):
            self.create()

    def test_valid_certificate_preparation(self):
        prepared = self.prepare(
            self.certificate_files()
        )

        self.assertEqual(prepared.warnings, ())

    def test_invalid_certificate_blocks_preparation(self):
        files = self.certificate_files()

        files["mumble_certificates/test.cert.pem"] = (
            b"invalid"
        )

        with self.assertRaises(BackupValidationError):
            self.prepare(files)

        self.assertEqual(
            list(self.target.iterdir()), []
        )

    def test_expired_certificate_visible_in_preview(self):
        prepared = self.prepare(
            self.certificate_files(-10, -1)
        )

        preview = restore_preview(prepared)

        self.assertEqual(
            preview["warnings"][0]["reason"],
            "certificate_expired",
        )

    def test_missing_selected_certificate_warning(self):
        prepared = self.prepare({
            "config.json": b"{}",
            "native-mumble.ini":
                b"[General]\ncertificate_id=missing\n",
        })

        self.assertEqual(
            prepared.warnings[0]["reason"],
            "selected_certificate_missing",
        )

    def test_warning_requires_acknowledgement(self):
        prepared = self.prepare(
            self.certificate_files(-10, -1)
        )

        with self.assertRaises(BackupError):
            execute_prepared_restore(
                prepared,
                confirmed=True,
            )

    def test_acknowledged_warning_allows_restore(self):
        prepared = self.prepare(
            self.certificate_files(-10, -1)
        )

        result = execute_prepared_restore(
            prepared,
            confirmed=True,
            acknowledge_warnings=True,
        )

        self.assertEqual(result["restored_files"], 3)

    def test_new_warning_requires_new_preview(self):
        prepared = self.prepare({
            "config.json": b"{}",
        })

        warning = {
            "category": "certificate",
            "name": "test",
            "reason": "certificate_expired",
        }

        with patch(
            "funkgateway.backup_validation.validate_backup_contents",
            return_value=[warning],
        ):
            with self.assertRaises(BackupError):
                execute_prepared_restore(
                    prepared,
                    confirmed=True,
                    acknowledge_warnings=True,
                )

        self.assertFalse(
            (self.target / "config.json").exists()
        )

    def test_invalid_media_blocks_preparation(self):
        with self.assertRaises(BackupValidationError):
            self.prepare({
                "config.json": b"{}",
                "rufzeichen.wav": b"invalid",
            })

    def test_backup_without_optional_media(self):
        _, files = open_backup(
            self.create(), self.PASSWORD
        )

        self.assertEqual(
            files, {"config.json": b"{}"}
        )

    def test_execution_revalidates_content(self):
        prepared = self.prepare({
            "config.json": b"{}",
        })

        with patch(
            "funkgateway.backup_validation.validate_backup_contents",
            side_effect=BackupValidationError(
                "artificial validation failure"
            ),
        ):
            with self.assertRaises(BackupValidationError):
                execute_prepared_restore(
                    prepared,
                    confirmed=True,
                )

        self.assertFalse(
            (self.target / "config.json").exists()
        )


if __name__ == "__main__":
    unittest.main()
