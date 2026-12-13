"""Regression tests for optional Zello credential exports."""

import json
import unittest

from unittest.mock import Mock

from funkgateway.backup_zello_credentials import (
    export_zello_credentials,
    ZelloCredentialError,
)


class EmptyZelloKeyringTests(unittest.TestCase):

    def test_unconfigured_zello_without_credentials(self):
        backend = Mock()
        backend.get_password.return_value = None

        result = export_zello_credentials(
            include=True,
            expected_username="",
            backend=backend,
        )

        self.assertIsNone(result)
        backend.get_password.assert_called_once_with(
            "FunkGateway.Zello", "credentials"
        )

    def test_existing_credentials_without_username_rejected(self):
        backend = Mock()
        backend.get_password.return_value = json.dumps({
            "username": "testuser",
            "password": "testpassword",
            "token": "",
        })

        with self.assertRaises(ZelloCredentialError):
            export_zello_credentials(
                include=True,
                expected_username="",
                backend=backend,
            )

    def test_unreadable_keyring_still_rejected(self):
        backend = Mock()
        backend.get_password.side_effect = RuntimeError()

        with self.assertRaises(ZelloCredentialError):
            export_zello_credentials(
                include=True,
                expected_username="",
                backend=backend,
            )
