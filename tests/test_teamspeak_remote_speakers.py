"""Regression tests for TeamSpeak remote speaker detection."""

import unittest
from unittest.mock import Mock

from funkgateway.integrations.teamspeak import TeamSpeakClientQuery


class TeamSpeakRemoteSpeakerTests(unittest.TestCase):

    def setUp(self):
        self.client = TeamSpeakClientQuery()
        self.client.clid = 10
        self.client._remote_channel_id = 20

    def record(self, clid, cid, name, talking):
        return (
            f"clid={clid} cid={cid} "
            f"client_nickname={name} client_type=0 "
            f"client_flag_talking={talking}"
        )

    def respond(self, *records):
        self.client.command = Mock(
            return_value=(["|".join(records)], 0, "ok")
        )
        return self.client.speakers()

    def own(self, talking=0):
        return self.record(10, 20, "Gateway", talking)

    def test_remote_speaker(self):
        result = self.respond(
            self.own(),
            self.record(11, 20, "Thomas", 1)
        )
        self.assertEqual(result, ["Thomas"])
        self.assertEqual(
            self.client.remote_speakers(), ("Thomas",)
        )

    def test_own_speech_excluded(self):
        result = self.respond(self.own(1))
        self.assertEqual(result, ["Gateway"])
        self.assertTrue(self.client.self_talking())
        self.assertEqual(self.client.remote_speakers(), ())

    def test_other_channel_excluded(self):
        result = self.respond(
            self.own(),
            self.record(11, 99, "Other", 1)
        )
        self.assertEqual(result, ["Other"])
        self.assertEqual(self.client.remote_speakers(), ())

    def test_multiple_remote_speakers(self):
        self.respond(
            self.own(1),
            self.record(11, 20, "Thomas", 1),
            self.record(12, 20, "Peter", 1),
            self.record(13, 99, "Other", 1)
        )
        self.assertEqual(
            self.client.remote_speakers(),
            ("Thomas", "Peter")
        )

    def test_confirmed_silence(self):
        self.respond(
            self.own(),
            self.record(11, 20, "Thomas", 0)
        )
        self.assertEqual(self.client.remote_speakers(), ())
        self.assertFalse(self.client.self_talking())

    def test_unknown_channel(self):
        self.client._remote_channel_id = None
        self.respond(self.own())
        self.assertIsNone(self.client.remote_speakers())

    def test_unknown_own_client(self):
        self.client.clid = None
        self.respond(self.own())
        self.assertIsNone(self.client.remote_speakers())

    def test_missing_own_client(self):
        self.respond(self.record(11, 20, "Thomas", 1))
        self.assertIsNone(self.client.remote_speakers())

    def test_channel_changed(self):
        self.respond(self.record(10, 30, "Gateway", 0))
        self.assertIsNone(self.client.remote_speakers())

    def test_missing_talking_flag(self):
        self.respond(
            self.own(),
            "clid=11 cid=20 client_nickname=Thomas client_type=0"
        )
        self.assertIsNone(self.client.remote_speakers())

    def test_invalid_client_id(self):
        self.respond(
            self.own(),
            self.record("invalid", 20, "Thomas", 1)
        )
        self.assertIsNone(self.client.remote_speakers())

    def test_invalid_channel_id(self):
        self.respond(
            self.own(),
            self.record(11, "invalid", "Thomas", 1)
        )
        self.assertIsNone(self.client.remote_speakers())

    def test_empty_response(self):
        self.client.command = Mock(
            return_value=([], 0, "ok")
        )
        self.client.speakers()
        self.assertIsNone(self.client.remote_speakers())

    def test_query_error_discards_old_state(self):
        self.respond(
            self.own(),
            self.record(11, 20, "Thomas", 1)
        )
        self.client.command = Mock(
            return_value=([], 1, "Query error")
        )
        with self.assertRaises(RuntimeError):
            self.client.speakers()
        self.assertIsNone(self.client.remote_speakers())

    def test_disconnect_discards_state(self):
        self.respond(
            self.own(),
            self.record(11, 20, "Thomas", 1)
        )
        self.client.close()
        self.assertIsNone(self.client.remote_speakers())
        self.assertIsNone(self.client._remote_channel_id)

    def test_no_additional_network_queries(self):
        self.respond(
            self.own(),
            self.record(11, 20, "Thomas", 1)
        )
        for _ in range(10):
            self.client.remote_speakers()

        self.client.command.assert_called_once_with(
            "clientlist -voice"
        )

    def test_whoami_updates_channel(self):
        self.client.command = Mock(
            return_value=(["clid=15 cid=30"], 0, "ok")
        )
        self.client.whoami()
        self.assertEqual(self.client.clid, 15)
        self.assertEqual(self.client._remote_channel_id, 30)
        self.assertIsNone(self.client.remote_speakers())


if __name__ == "__main__":
    unittest.main()
