"""Tests for authenticated configuration backup encryption."""

import unittest
from unittest.mock import patch

from funkgateway.backup_crypto import (
    BackupCryptoError,
    FORMAT_VERSION,
    HEADER_SIZE,
    MAGIC,
    decrypt_backup,
    encrypt_backup,
)


class BackupCryptoTests(unittest.TestCase):

    PASSWORD = "Test-Passwort-2026!"
    PAYLOAD = b"FunkGateway configuration and certificate test"

    @classmethod
    def setUpClass(cls):
        cls.encrypted = encrypt_backup(
            cls.PAYLOAD, cls.PASSWORD
        )

    def test_roundtrip(self):
        self.assertEqual(
            decrypt_backup(
                self.encrypted, self.PASSWORD
            ),
            self.PAYLOAD,
        )

    def test_payload_not_visible(self):
        self.assertNotIn(
            self.PAYLOAD, self.encrypted
        )

        self.assertNotIn(
            self.PASSWORD.encode("utf-8"),
            self.encrypted,
        )

    def test_unique_encryption(self):
        second = encrypt_backup(
            self.PAYLOAD, self.PASSWORD
        )

        self.assertNotEqual(
            self.encrypted, second
        )

        self.assertNotEqual(
            self.encrypted[:HEADER_SIZE],
            second[:HEADER_SIZE],
        )

    def test_wrong_password(self):
        with self.assertRaises(BackupCryptoError):
            decrypt_backup(
                self.encrypted,
                "Falsches-Passwort-2026!",
            )

    def test_modified_ciphertext(self):
        modified = bytearray(self.encrypted)
        modified[-1] ^= 1

        with self.assertRaises(BackupCryptoError):
            decrypt_backup(
                bytes(modified), self.PASSWORD
            )

    def test_modified_header(self):
        modified = bytearray(self.encrypted)
        modified[HEADER_SIZE - 1] ^= 1

        with self.assertRaises(BackupCryptoError):
            decrypt_backup(
                bytes(modified), self.PASSWORD
            )

    def test_short_password_rejected(self):
        with self.assertRaises(BackupCryptoError):
            encrypt_backup(self.PAYLOAD, "kurz")

    def test_empty_password_rejected(self):
        with self.assertRaises(BackupCryptoError):
            decrypt_backup(self.encrypted, "")

    def test_invalid_magic_rejected(self):
        modified = bytearray(self.encrypted)
        modified[0] ^= 1

        with patch(
            "funkgateway.backup_crypto._derive_key"
        ) as derive:
            with self.assertRaises(BackupCryptoError):
                decrypt_backup(
                    bytes(modified), self.PASSWORD
                )

            derive.assert_not_called()

    def test_unknown_version_rejected(self):
        modified = bytearray(self.encrypted)
        modified[len(MAGIC)] = FORMAT_VERSION + 1

        with patch(
            "funkgateway.backup_crypto._derive_key"
        ) as derive:
            with self.assertRaises(BackupCryptoError):
                decrypt_backup(
                    bytes(modified), self.PASSWORD
                )

            derive.assert_not_called()

    def test_truncated_backup_rejected(self):
        with self.assertRaises(BackupCryptoError):
            decrypt_backup(
                self.encrypted[:HEADER_SIZE],
                self.PASSWORD,
            )

    def test_empty_payload_rejected(self):
        with self.assertRaises(BackupCryptoError):
            encrypt_backup(b"", self.PASSWORD)

    def test_oversized_payload_rejected(self):
        with patch(
            "funkgateway.backup_crypto.MAX_PAYLOAD_SIZE",
            8,
        ):
            with self.assertRaises(BackupCryptoError):
                encrypt_backup(
                    self.PAYLOAD, self.PASSWORD
                )

    def test_oversized_backup_rejected(self):
        with patch(
            "funkgateway.backup_crypto.MAX_PAYLOAD_SIZE",
            8,
        ):
            with self.assertRaises(BackupCryptoError):
                decrypt_backup(
                    self.encrypted, self.PASSWORD
                )

    def test_unicode_password(self):
        password = "Sichere-Funkstation-" + chr(252)

        encrypted = encrypt_backup(
            self.PAYLOAD, password
        )

        self.assertEqual(
            decrypt_backup(encrypted, password),
            self.PAYLOAD,
        )


if __name__ == "__main__":
    unittest.main()
