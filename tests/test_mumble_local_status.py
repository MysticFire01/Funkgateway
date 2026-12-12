"""Regression tests for local Mumble D-Bus speaker status."""

import unittest
from unittest.mock import Mock

from funkgateway.integrations.mumble import MumbleLocalBackend


class MumbleLocalStatusTests(unittest.TestCase):

    def setUp(self):
        self.client = MumbleLocalBackend()

    def speakers(self, response):
        self.client._call = Mock(return_value=response)
        return self.client.talking_users()

    def deaf(self, response):
        self.client._call = Mock(return_value=response)
        return self.client.is_deaf()

    def test_confirmed_silence(self):
        self.assertEqual(self.speakers("as 0"), [])

    def test_single_speaker(self):
        self.assertEqual(
            self.speakers('as 1 "Thomas"'),
            ["Thomas"]
        )

    def test_multiple_speakers(self):
        self.assertEqual(
            self.speakers('as 2 "Thomas" "Peter"'),
            ["Thomas", "Peter"]
        )

    def test_spaces_in_names(self):
        self.assertEqual(
            self.speakers('as 1 "Thomas Mueller"'),
            ["Thomas Mueller"]
        )

    def test_unicode_names(self):
        self.assertEqual(
            self.speakers('as 2 "Jürgen" "Müller"'),
            ["Jürgen", "Müller"]
        )

    def test_special_characters(self):
        self.assertEqual(
            self.speakers('as 1 "DD1JP [Gateway] / Test"'),
            ["DD1JP [Gateway] / Test"]
        )

    def test_wrong_signature(self):
        with self.assertRaises(RuntimeError):
            self.speakers("s 0")

    def test_missing_count(self):
        with self.assertRaises(RuntimeError):
            self.speakers("as")

    def test_invalid_count(self):
        with self.assertRaises(RuntimeError):
            self.speakers("as invalid")

    def test_negative_count(self):
        with self.assertRaises(RuntimeError):
            self.speakers("as -1")

    def test_incomplete_speaker_list(self):
        with self.assertRaises(RuntimeError):
            self.speakers('as 2 "Thomas"')

    def test_excess_speaker_names(self):
        with self.assertRaises(RuntimeError):
            self.speakers('as 0 "Thomas"')

    def test_empty_speaker_name(self):
        with self.assertRaises(RuntimeError):
            self.speakers('as 1 ""')

    def test_invalid_quotation(self):
        with self.assertRaises(RuntimeError):
            self.speakers('as 1 "Thomas')

    def test_invalid_response_type(self):
        with self.assertRaises(RuntimeError):
            self.speakers(None)

    def test_deaf_enabled(self):
        self.assertTrue(self.deaf("b true"))

    def test_deaf_disabled(self):
        self.assertFalse(self.deaf("b false"))

    def test_invalid_deaf_replies(self):
        for response in (
            "",
            "b",
            "b unknown",
            "b false extra",
            "s false",
            'b "false',
            None,
        ):
            with self.subTest(response=response):
                with self.assertRaises(RuntimeError):
                    self.deaf(response)

    def test_no_additional_queries(self):
        self.speakers('as 1 "Thomas"')
        self.client._call.assert_called_once_with(
            "getTalkingUsers"
        )

    def mock_connected_client(self, speakers, deaf):
        self.client.installed = Mock(return_value=True)
        self.client.running = Mock(return_value=True)

        replies = {
            "getCurrentUrl":
                's "mumble://Gateway@localhost:64738/Test"',
            "getTalkingUsers": speakers,
            "isSelfMuted": "b false",
            "isSelfDeaf": deaf,
            "getTransmitMode": "u 1",
        }

        self.client._call = Mock(
            side_effect=lambda method: replies[method]
        )

    def test_valid_combined_status(self):
        self.mock_connected_client(
            'as 1 "Thomas"', "b false"
        )

        status = self.client.status()

        self.assertTrue(status["connected"])
        self.assertEqual(status["user"], "Gateway")
        self.assertEqual(status["speakers"], ["Thomas"])
        self.assertFalse(status["deaf"])
        self.assertNotIn("detail_errors", status)

    def test_speaker_error_in_combined_status(self):
        self.mock_connected_client(
            'as 2 "Thomas"', "b false"
        )

        status = self.client.status()

        self.assertTrue(status["connected"])
        self.assertEqual(status["speakers"], [])
        self.assertTrue(any(
            error.startswith("speakers:")
            for error in status["detail_errors"]
        ))

    def test_deaf_error_in_combined_status(self):
        self.mock_connected_client(
            "as 0", "b invalid"
        )

        status = self.client.status()

        self.assertTrue(status["connected"])
        self.assertIsNone(status["deaf"])
        self.assertTrue(any(
            error.startswith("deaf:")
            for error in status["detail_errors"]
        ))

    def test_both_status_fields_invalid(self):
        self.mock_connected_client(
            "invalid", "invalid"
        )

        status = self.client.status()

        self.assertTrue(status["connected"])
        self.assertIsNone(status["deaf"])

        errors = status["detail_errors"]

        self.assertTrue(any(
            error.startswith("speakers:")
            for error in errors
        ))

        self.assertTrue(any(
            error.startswith("deaf:")
            for error in errors
        ))

    def test_transport_error(self):
        self.client._call = Mock(
            side_effect=TimeoutError("D-Bus timeout")
        )

        with self.assertRaises(TimeoutError):
            self.client.talking_users()


if __name__ == "__main__":
    unittest.main()
