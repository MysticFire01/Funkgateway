"""Validation tests for complete backup content inventories."""

import hashlib
import unittest

from PySide6.QtGui import QImageWriter

import test_backup_validation as fixtures

from funkgateway.backup_validation import (
    BackupValidationError,
    validate_backup_contents,
    validate_image,
)


class BackupValidationInventoryTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        fixtures.BackupValidationTests.setUpClass()

        cls.fixture = fixtures.BackupValidationTests()

        cls.certificate = cls.fixture.certificate()
        cls.private = cls.fixture.private

    def files(self):
        return {
            "config.json": b"{}",
            "mumble_certificates/test.cert.pem":
                self.certificate,
            "mumble_certificates/test.key.pem":
                self.private,
        }

    def asset(self, data, suffix):
        digest = hashlib.sha256(data).hexdigest()
        return "assets/" + digest + suffix

    def test_empty_optional_inventory(self):
        self.assertEqual(
            validate_backup_contents({
                "config.json": b"{}"
            }),
            [],
        )

    def test_valid_certificate_inventory(self):
        self.assertEqual(
            validate_backup_contents(self.files()),
            [],
        )

    def test_missing_private_key(self):
        files = self.files()
        del files["mumble_certificates/test.key.pem"]

        with self.assertRaises(BackupValidationError):
            validate_backup_contents(files)

    def test_missing_certificate(self):
        files = self.files()
        del files["mumble_certificates/test.cert.pem"]

        with self.assertRaises(BackupValidationError):
            validate_backup_contents(files)

    def test_mismatched_certificate_pair(self):
        files = self.files()

        files["mumble_certificates/test.key.pem"] = (
            self.fixture.other_private
        )

        with self.assertRaises(BackupValidationError):
            validate_backup_contents(files)

    def test_expired_certificate_warning(self):
        files = self.files()

        files["mumble_certificates/test.cert.pem"] = (
            self.fixture.certificate(-10, -1)
        )

        warnings = validate_backup_contents(files)

        self.assertEqual(
            warnings[0]["reason"],
            "certificate_expired",
        )

    def test_selected_identity_exists(self):
        files = self.files()

        files["native-mumble.ini"] = (
            b"[General]\ncertificate_id=test\n"
        )

        self.assertEqual(
            validate_backup_contents(files),
            [],
        )

    def test_selected_identity_missing(self):
        files = self.files()

        files["native-mumble.ini"] = (
            b"[General]\ncertificate_id=missing\n"
        )

        warnings = validate_backup_contents(files)

        self.assertEqual(
            warnings[0]["reason"],
            "selected_certificate_missing",
        )

    def test_complete_media_inventory(self):
        files = self.files()

        wav = self.fixture.wav_data()
        png = self.fixture.image_data()

        files["rufzeichen.wav"] = wav
        files[self.asset(wav, ".wav")] = wav
        files[self.asset(png, ".png")] = png

        self.assertEqual(
            validate_backup_contents(files),
            [],
        )

    def test_invalid_root_recording(self):
        files = self.files()
        files["rufzeichen.wav"] = b"invalid"

        with self.assertRaises(BackupValidationError):
            validate_backup_contents(files)

    def test_invalid_audio_asset(self):
        files = self.files()
        data = b"invalid audio"

        files[self.asset(data, ".wav")] = data

        with self.assertRaises(BackupValidationError):
            validate_backup_contents(files)

    def test_invalid_image_asset(self):
        files = self.files()
        data = b"invalid image"

        files[self.asset(data, ".png")] = data

        with self.assertRaises(BackupValidationError):
            validate_backup_contents(files)

    def test_inventory_remains_unchanged(self):
        files = self.files()
        before = dict(files)

        validate_backup_contents(files)

        self.assertEqual(files, before)

    def test_webp_support(self):
        formats = {
            bytes(fmt).lower()
            for fmt in QImageWriter.supportedImageFormats()
        }

        if b"webp" not in formats:
            self.skipTest("Qt WebP encoder unavailable")

        data = self.fixture.image_data(fmt="WEBP")

        result = validate_image(data, ".webp")

        self.assertEqual(result["format"], "webp")
        self.assertEqual(result["width"], 32)
        self.assertEqual(result["height"], 16)


if __name__ == "__main__":
    unittest.main()
