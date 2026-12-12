"""Regression tests for the shared VoIP speaker snapshot."""

import ast
import queue
import threading
import unittest

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock


class VoipSpeakerSnapshotTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        tree = ast.parse(
            Path("funkgateway/main_window.py").read_text(
                encoding="utf-8"
            )
        )

        methods = [
            node for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef)
            and node.name == "_voip_speaker_snapshot"
        ]

        assert len(methods) == 1

        module = ast.Module(
            body=methods,
            type_ignores=[]
        )

        namespace = {
            "time": SimpleNamespace(
                monotonic=lambda: 100.0
            )
        }

        exec(
            compile(module, "<speaker-snapshot>", "exec"),
            namespace
        )

        cls.snapshot = staticmethod(
            namespace["_voip_speaker_snapshot"]
        )

    def setUp(self):
        self.window = SimpleNamespace(
            ts_enabled=Mock(),
            mumble_enabled=Mock(),
            voip_speaker_cache={
                "teamspeak": (None, 0.0),
                "mumble_external": (None, 0.0),
            },
            mumble_native_panel=None,
            frn_panel=None,
            zello_panel=None,
        )

        self.window.ts_enabled.isChecked.return_value = True
        self.window.mumble_enabled.isChecked.return_value = True

    def state(self, platform):
        return self.snapshot(self.window)[platform]

    def native_mumble(self):
        client = SimpleNamespace(
            connected=True,
            _stop=threading.Event(),
            _playback_enabled=True,
            _playback_stream=SimpleNamespace(closed=False, active=True),
            _playback_volume=1.0,
            active_playback_speakers=Mock(return_value=[]),
        )

        self.window.mumble_native_panel = SimpleNamespace(
            client=client
        )

        return client

    def frn(self):
        client = SimpleNamespace(
            cfg=SimpleNamespace(audio_enabled=True),
            stop_evt=threading.Event(),
            local_deaf=False,
            output_stream=SimpleNamespace(closed=False, active=True),
            play_queue=queue.Queue(),
        )

        panel = SimpleNamespace(
            connected=True,
            client=client,
            talker_name="",
        )

        self.window.frn_panel = panel
        return panel

    def zello(self):
        panel = SimpleNamespace(
            connected=True,
            channel_online=True,
            _rx_deafened=False,
            _audio_stop=threading.Event(),
            _audio_thread=Mock(),
            playback_ready=Mock(return_value=True),
            _streams={},
            _audio_queue=queue.Queue(),
            talker_name="",
        )

        panel._audio_thread.is_alive.return_value = True
        self.window.zello_panel = panel
        return panel

    def test_all_unknown_initially(self):
        result = self.snapshot(self.window)

        self.assertEqual(len(result), 5)
        self.assertTrue(all(
            value is None for value in result.values()
        ))

    def test_teamspeak_active(self):
        self.window.voip_speaker_cache["teamspeak"] = (
            ("Thomas",), 99.0
        )
        self.assertIs(self.state("teamspeak"), True)

    def test_teamspeak_silent(self):
        self.window.voip_speaker_cache["teamspeak"] = (
            (), 99.0
        )
        self.assertIs(self.state("teamspeak"), False)

    def test_teamspeak_expired(self):
        self.window.voip_speaker_cache["teamspeak"] = (
            ("Thomas",), 97.9
        )
        self.assertIsNone(self.state("teamspeak"))

    def test_teamspeak_disabled(self):
        self.window.ts_enabled.isChecked.return_value = False
        self.window.voip_speaker_cache["teamspeak"] = (
            ("Thomas",), 99.0
        )
        self.assertIsNone(self.state("teamspeak"))

    def test_mumble_external_active(self):
        self.window.voip_speaker_cache["mumble_external"] = (
            ("Peter",), 98.0
        )
        self.assertIs(self.state("mumble_external"), True)

    def test_mumble_external_silent(self):
        self.window.voip_speaker_cache["mumble_external"] = (
            (), 98.0
        )
        self.assertIs(self.state("mumble_external"), False)

    def test_mumble_external_expired(self):
        self.window.voip_speaker_cache["mumble_external"] = (
            (), 96.9
        )
        self.assertIsNone(self.state("mumble_external"))

    def test_mumble_external_disabled(self):
        self.window.mumble_enabled.isChecked.return_value = False
        self.window.voip_speaker_cache["mumble_external"] = (
            ("Peter",), 99.0
        )
        self.assertIsNone(self.state("mumble_external"))

    def test_future_timestamp_rejected(self):
        self.window.voip_speaker_cache["teamspeak"] = (
            (), 101.0
        )
        self.assertIsNone(self.state("teamspeak"))

    def test_native_mumble_active(self):
        client = self.native_mumble()
        client.active_playback_speakers.return_value = ["Thomas"]
        self.assertIs(self.state("mumble_native"), True)

    def test_native_mumble_silent(self):
        self.native_mumble()
        self.assertIs(self.state("mumble_native"), False)

    def test_native_mumble_disconnected(self):
        client = self.native_mumble()
        client.connected = False
        self.assertIsNone(self.state("mumble_native"))

    def test_native_mumble_playback_disabled(self):
        client = self.native_mumble()
        client._playback_enabled = False
        self.assertIsNone(self.state("mumble_native"))

    def test_native_mumble_missing_stream(self):
        client = self.native_mumble()
        client._playback_stream = None
        self.assertIsNone(self.state("mumble_native"))

    def test_native_mumble_volume_zero(self):
        client = self.native_mumble()
        client._playback_volume = 0
        self.assertIsNone(self.state("mumble_native"))

    def test_native_mumble_stopped(self):
        client = self.native_mumble()
        client._stop.set()
        self.assertIsNone(self.state("mumble_native"))

    def test_native_mumble_status_error(self):
        client = self.native_mumble()
        client.active_playback_speakers.side_effect = RuntimeError()
        self.assertIsNone(self.state("mumble_native"))

    def test_frn_active(self):
        panel = self.frn()
        panel.talker_name = "Thomas"
        self.assertIs(self.state("frn"), True)

    def test_frn_silent(self):
        self.frn()
        self.assertIs(self.state("frn"), False)

    def test_frn_pending_audio(self):
        panel = self.frn()
        panel.client.play_queue.put(b"audio")
        self.assertIs(self.state("frn"), True)

    def test_frn_deaf(self):
        panel = self.frn()
        panel.client.local_deaf = True
        self.assertIsNone(self.state("frn"))

    def test_frn_audio_disabled(self):
        panel = self.frn()
        panel.client.cfg.audio_enabled = False
        self.assertIsNone(self.state("frn"))

    def test_frn_disconnected(self):
        panel = self.frn()
        panel.connected = False
        self.assertIsNone(self.state("frn"))

    def test_frn_missing_output(self):
        panel = self.frn()
        panel.client.output_stream = None
        self.assertIsNone(self.state("frn"))

    def test_frn_stopped(self):
        panel = self.frn()
        panel.client.stop_evt.set()
        self.assertIsNone(self.state("frn"))

    def test_zello_active(self):
        panel = self.zello()
        panel.talker_name = "Peter"
        self.assertIs(self.state("zello"), True)

    def test_zello_silent(self):
        self.zello()
        self.assertIs(self.state("zello"), False)

    def test_zello_pending_stream(self):
        panel = self.zello()
        panel._streams[1] = object()
        self.assertIs(self.state("zello"), True)

    def test_zello_pending_audio(self):
        panel = self.zello()
        panel._audio_queue.put((48000, b"audio"))
        self.assertIs(self.state("zello"), True)

    def test_zello_deaf(self):
        panel = self.zello()
        panel._rx_deafened = True
        self.assertIsNone(self.state("zello"))

    def test_zello_channel_offline(self):
        panel = self.zello()
        panel.channel_online = False
        self.assertIsNone(self.state("zello"))

    def test_zello_disconnected(self):
        panel = self.zello()
        panel.connected = False
        self.assertIsNone(self.state("zello"))

    def test_zello_worker_terminated(self):
        panel = self.zello()
        panel._audio_thread.is_alive.return_value = False
        self.assertIsNone(self.state("zello"))

    def test_zello_audio_stopped(self):
        panel = self.zello()
        panel._audio_stop.set()
        self.assertIsNone(self.state("zello"))

    def test_native_mumble_inactive_output(self):
        client = self.native_mumble()
        client._playback_stream.active = False
        client.active_playback_speakers.return_value = ["Thomas"]
        self.assertIsNone(self.state("mumble_native"))

    def test_native_mumble_closed_output(self):
        client = self.native_mumble()
        client._playback_stream.closed = True
        self.assertIsNone(self.state("mumble_native"))

    def test_frn_inactive_output(self):
        panel = self.frn()
        panel.client.output_stream.active = False
        panel.talker_name = "Thomas"
        self.assertIsNone(self.state("frn"))

    def test_frn_closed_output(self):
        panel = self.frn()
        panel.client.output_stream.closed = True
        self.assertIsNone(self.state("frn"))

    def test_zello_output_not_ready(self):
        panel = self.zello()
        panel.talker_name = "Thomas"
        panel.playback_ready.return_value = False
        self.assertIsNone(self.state("zello"))

    def test_zello_pending_audio_output_not_ready(self):
        panel = self.zello()
        panel._audio_queue.put((48000, b"audio"))
        panel.playback_ready.return_value = False
        self.assertIsNone(self.state("zello"))

    def test_zello_output_status_error(self):
        panel = self.zello()
        panel.playback_ready.side_effect = RuntimeError()
        self.assertIsNone(self.state("zello"))

    def test_zello_output_recovers(self):
        panel = self.zello()
        panel.talker_name = "Thomas"
        panel.playback_ready.return_value = False
        self.assertIsNone(self.state("zello"))
        panel.playback_ready.return_value = True
        self.assertIs(self.state("zello"), True)

    def test_platforms_independent(self):
        self.window.voip_speaker_cache["teamspeak"] = (
            ("Thomas",), 99.0
        )

        self.native_mumble()

        frn = self.frn()
        frn.client.play_queue.put(b"audio")

        zello = self.zello()
        zello._rx_deafened = True

        self.assertEqual(
            self.snapshot(self.window),
            {
                "teamspeak": True,
                "mumble_external": None,
                "mumble_native": False,
                "frn": True,
                "zello": None,
            }
        )


if __name__ == "__main__":
    unittest.main()
