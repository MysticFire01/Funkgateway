"""Regression tests for live TeamSpeak speaker cache reuse."""

import ast
import unittest

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock


class LiveSpeakerCacheTests(unittest.TestCase):

    def setUp(self):
        path = Path(__file__).resolve().parents[1]
        path = path / "funkgateway" / "main_window.py"

        tree = ast.parse(path.read_text(encoding="utf-8"))

        method = next(
            node for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef)
            and node.name == "_confirmed_voip_speakers_now"
        )

        module = ast.Module(body=[method], type_ignores=[])

        namespace = {
            "time": SimpleNamespace(monotonic=lambda: 100.0)
        }

        exec(
            compile(module, str(path), "exec"),
            namespace
        )

        self.client = Mock()

        self.window = SimpleNamespace(
            ts_enabled=SimpleNamespace(
                isChecked=lambda: True
            ),
            ts_client=self.client,
            _configure_teamspeak=Mock(),
            voip_speaker_cache={
                "teamspeak": (None, 0.0)
            },
        )

        self.query = namespace[
            "_confirmed_voip_speakers_now"
        ].__get__(self.window)

    def test_confirmed_remote_speaker_cached(self):
        self.client.speakers.return_value = ["Remote"]
        self.client.remote_speakers.return_value = ("Remote",)

        confirmed, errors = self.query({"teamspeak"})

        self.assertEqual(confirmed, ["TeamSpeak: Remote"])
        self.assertEqual(errors, [])
        self.assertEqual(
            self.window.voip_speaker_cache["teamspeak"],
            (("Remote",), 100.0)
        )

        self.client.speakers.assert_called_once()
        self.client.remote_speakers.assert_called_once()

    def test_confirmed_silence_cached(self):
        self.client.speakers.return_value = []
        self.client.remote_speakers.return_value = ()

        self.query({"teamspeak"})

        self.assertEqual(
            self.window.voip_speaker_cache["teamspeak"],
            ((), 100.0)
        )

    def test_unknown_remote_status_preserved(self):
        self.client.speakers.return_value = ["Remote"]
        self.client.remote_speakers.return_value = None

        self.query({"teamspeak"})

        self.assertEqual(
            self.window.voip_speaker_cache["teamspeak"],
            (None, 100.0)
        )

    def test_own_speech_not_cached_as_remote(self):
        self.client.speakers.return_value = ["Local"]
        self.client.remote_speakers.return_value = ()

        self.query({"teamspeak"})

        self.assertEqual(
            self.window.voip_speaker_cache["teamspeak"],
            ((), 100.0)
        )

    def test_query_error_discards_old_cache(self):
        self.window.voip_speaker_cache["teamspeak"] = (
            ("Old speaker",), 99.0
        )

        self.client.speakers.side_effect = RuntimeError(
            "ClientQuery unavailable"
        )

        confirmed, errors = self.query({"teamspeak"})

        self.assertEqual(confirmed, [])
        self.assertTrue(errors)
        self.assertEqual(
            self.window.voip_speaker_cache["teamspeak"],
            (None, 100.0)
        )

    def test_unrelated_platform_does_not_query_teamspeak(self):
        self.query(set())

        self.client.speakers.assert_not_called()
        self.client.remote_speakers.assert_not_called()


if __name__ == "__main__":
    unittest.main()
