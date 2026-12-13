"""Zello credential tests using an artificial keyring."""

import json
import unittest

from unittest.mock import Mock

from funkgateway.backup_zello_credentials import (
    ZELLO_SERVICE,
    ZELLO_ACCOUNT,
    ZelloCredentialError,
    read_zello_credentials,
    export_zello_credentials,
    restore_zello_credentials,
)


class FakeKeyring:

    def __init__(self, value=None):
        self.value = value
        self.writes = 0

    def get_password(self, service, account):
        assert service == ZELLO_SERVICE
        assert account == ZELLO_ACCOUNT
        return self.value

    def set_password(self, service, account, value):
        assert service == ZELLO_SERVICE
        assert account == ZELLO_ACCOUNT
        self.writes += 1
        self.value = value

    def delete_password(self, service, account):
        assert service == ZELLO_SERVICE
        assert account == ZELLO_ACCOUNT
        self.value = None


class BackupZelloCredentialsTests(unittest.TestCase):

    def setUp(self):
        self.values = {
            "username": "ArtificialTestUser",
            "password": "artificial-test-password",
            "token": "artificial-test-token",
        }

        self.payload = json.dumps(
            self.values
        ).encode("utf-8")

        self.backend = FakeKeyring()

    def export(self, **kwargs):
        kwargs.setdefault("include", True)
        kwargs.setdefault(
            "expected_username",
            self.values["username"],
        )

        return export_zello_credentials(
            backend=self.backend,
            **kwargs,
        )

    def restore(self, **kwargs):
        kwargs.setdefault("confirmed", True)
        kwargs.setdefault(
            "expected_username",
            self.values["username"],
        )

        return restore_zello_credentials(
            self.payload,
            backend=self.backend,
            **kwargs,
        )

    def test_export_disabled_by_default(self):
        backend = Mock()

        self.assertIsNone(
            export_zello_credentials(
                backend=backend
            )
        )

        backend.get_password.assert_not_called()

    def test_valid_payload(self):
        self.assertEqual(
            read_zello_credentials(self.payload),
            self.values,
        )

    def test_export_roundtrip(self):
        self.backend.value = self.payload.decode()

        self.assertEqual(
            read_zello_credentials(self.export()),
            self.values,
        )

        self.assertEqual(self.backend.writes, 0)

    def test_missing_credentials(self):
        self.assertIsNone(self.export())

    def test_wrong_export_username(self):
        self.backend.value = self.payload.decode()

        with self.assertRaises(ZelloCredentialError):
            self.export(expected_username="OtherUser")

    def test_invalid_payloads(self):
        for payload in (
            b"",
            b"broken",
            b"[]",
            b"{}",
            b"x" * 65537,
        ):
            with self.subTest(payload_size=len(payload)):
                with self.assertRaises(ZelloCredentialError):
                    read_zello_credentials(payload)

    def test_unknown_field_rejected(self):
        values = dict(self.values)
        values["unknown"] = "test"

        with self.assertRaises(ZelloCredentialError):
            read_zello_credentials(
                json.dumps(values).encode()
            )

    def test_duplicate_field_rejected(self):
        payload = (
            b'{"username":"a","username":"b",'
            b'"password":"test","token":""}'
        )

        with self.assertRaises(ZelloCredentialError):
            read_zello_credentials(payload)

    def test_empty_credentials_rejected(self):
        values = dict(self.values)
        values["password"] = ""
        values["token"] = ""

        with self.assertRaises(ZelloCredentialError):
            read_zello_credentials(
                json.dumps(values).encode()
            )

    def test_confirmation_required(self):
        with self.assertRaises(ZelloCredentialError):
            self.restore(confirmed=False)

        self.assertEqual(self.backend.writes, 0)

    def test_restore_new_credentials(self):
        self.assertEqual(
            self.restore(),
            "restored",
        )

        self.assertEqual(
            json.loads(self.backend.value),
            self.values,
        )

    def test_wrong_restore_username(self):
        with self.assertRaises(ZelloCredentialError):
            self.restore(
                expected_username="OtherUser"
            )

        self.assertEqual(self.backend.writes, 0)

    def test_existing_credentials_protected(self):
        self.backend.value = "previous artificial entry"

        with self.assertRaises(ZelloCredentialError):
            self.restore()

        self.assertEqual(
            self.backend.value,
            "previous artificial entry",
        )

    def test_explicit_overwrite(self):
        self.backend.value = "previous artificial entry"

        self.assertEqual(
            self.restore(overwrite=True),
            "restored",
        )

    def test_identical_credentials_not_rewritten(self):
        self.backend.value = self.payload.decode()

        self.assertEqual(
            self.restore(),
            "unchanged",
        )

        self.assertEqual(self.backend.writes, 0)

    def test_backend_error_does_not_expose_secret(self):
        backend = Mock()

        backend.get_password.side_effect = (
            RuntimeError(self.values["password"])
        )

        with self.assertRaises(ZelloCredentialError) as error:
            export_zello_credentials(
                include=True,
                expected_username=self.values["username"],
                backend=backend,
            )

        self.assertNotIn(
            self.values["password"],
            str(error.exception),
        )

    def test_failure_after_write_restores_previous_entry(self):
        previous = "previous artificial entry"
        self.backend.value = previous

        original_write = self.backend.set_password

        def failing_write(service, account, value):
            original_write(service, account, value)

            if self.backend.writes == 1:
                raise RuntimeError("artificial failure")

        self.backend.set_password = failing_write

        with self.assertRaisesRegex(
            ZelloCredentialError,
            "wiederhergestellt",
        ):
            self.restore(overwrite=True)

        self.assertEqual(self.backend.value, previous)

    def test_failed_new_entry_removed(self):
        original_write = self.backend.set_password

        def failing_write(service, account, value):
            original_write(service, account, value)
            raise RuntimeError("artificial failure")

        self.backend.set_password = failing_write

        with self.assertRaises(ZelloCredentialError):
            self.restore()

        self.assertIsNone(self.backend.value)


if __name__ == "__main__":
    unittest.main()
