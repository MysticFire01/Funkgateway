"""Integration tests for the VoIP Rogerbeep controller."""

import ast
import unittest

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from funkgateway.voip_tx_session import VoipTxSession


class VoipRogerControllerTests(unittest.TestCase):

    def setUp(self):
        self.now = 100.0
        self.timers = []
        self.proc = Mock()
        self.proc.poll.return_value = None

        self.popen = Mock(return_value=self.proc)

        names = {
            "_voip_roger_context_allowed",
            "_voip_roger_active_platforms",
            "_stop_voip_roger_playback",
            "_voip_roger_release",
            "_schedule_voip_roger_tick",
            "_voip_roger_tick",
            "_update_voip_tx_session",
            "_try_arm_voip_tx_session",
            "_cancel_voip_tx_session",
            "on_audio_activity",
            "_on_bridge_audio_activity",
            "_on_bridge_audio_error",
        }

        tree = ast.parse(
            Path("funkgateway/main_window.py").read_text(
                encoding="utf-8"
            )
        )

        methods = [
            node for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef)
            and node.name in names
        ]

        assert len(methods) == len(names)

        namespace = {
            "time": SimpleNamespace(
                monotonic=lambda: self.now
            ),
            "QTimer": SimpleNamespace(
                singleShot=lambda ms, callback:
                    self.timers.append(callback)
            ),
            "subprocess": SimpleNamespace(
                Popen=self.popen,
                DEVNULL=-3,
            ),
            "get_audio_latency": lambda: SimpleNamespace(
                pacat_argument=lambda: "--latency-msec=50"
            ),
        }

        exec(
            compile(
                ast.Module(body=methods, type_ignores=[]),
                "<voip-roger-controller>",
                "exec",
            ),
            namespace,
        )

        def checkbox(value=True):
            return SimpleNamespace(
                isChecked=lambda: value
            )

        def spin(value):
            return SimpleNamespace(
                value=lambda: value
            )

        self.snapshot = {"mumble_native": True}
        self.routes = {"mumble_native"}

        self.window = SimpleNamespace(
            voip_tx_session=VoipTxSession(),
            voip_roger_proc=None,
            voip_roger_enabled=checkbox(),
            voip_roger_platforms={
                "mumble_native": checkbox(),
                "frn": checkbox(),
                "zello": checkbox(),
                "teamspeak": checkbox(),
                "mumble_external": checkbox(),
            },
            voip_roger_delay=spin(250),
            voip_roger_tail=spin(150),
            voip_roger_volume=spin(70),
            tot=spin(180),
            bridge=SimpleNamespace(signals=object()),
            _failed_audio_bridge=None,
            _invalidate_voip_roger_routes=Mock(),
            ptt=object(),
            tx=True,
            tx_since=99.0,
            tx_source_hint=None,
            active_tx_kind="voip",
            protection_muted=False,
            protection_announcement_busy=False,
            rf_exclusive_active=False,
            roger_busy=False,
            parrot_enabled=checkbox(False),
            mumble_room_guard_until=0,
            target_sink=SimpleNamespace(
                currentData=lambda: "test_sink"
            ),
            _mode=lambda: "gateway",
            _voip_roger_cached_routes=lambda: self.routes,
            _voip_speaker_snapshot=lambda: self.snapshot,
            _prepare_voip_roger_file=Mock(
                return_value=Path("test_voip_roger.wav")
            ),
            log=Mock(),
            outgoing_audio_active=False,
            diagnostic_mode=checkbox(False),
            parrot_mute_voip=checkbox(False),
            parrot_cycle_active=False,
            voip_hf_last_decision="",
            voip_hf_last_block_log=0.0,
            _voip_hf_voice_allowed=Mock(
                return_value=(True, "confirmed speech")
            ),
        )

        for name in names:
            setattr(
                self.window,
                name,
                namespace[name].__get__(self.window)
            )

        def set_ptt(on):
            if not on:
                self.window._cancel_voip_tx_session()

            if self.window.tx != on:
                self.window.tx_since = self.now if on else None

            self.window.tx = on

            if not on:
                self.window.active_tx_kind = None

        self.window.set_ptt = Mock(side_effect=set_ptt)
        self.session = self.window.voip_tx_session
        self.window.sender = lambda: self.window.bridge.signals

    def begin(self):
        self.window._update_voip_tx_session(True)
        self.assertEqual(self.session.phase, "speech")

    def silence(self):
        self.snapshot["mumble_native"] = False
        self.assertTrue(
            self.window._update_voip_tx_session(False)
        )
        self.assertEqual(self.session.phase, "waiting")

    def timer(self, seconds):
        self.now += seconds
        self.assertTrue(self.timers)
        self.timers.pop(0)()

    def start_roger(self):
        self.begin()
        self.silence()
        self.timer(0.30)
        self.assertEqual(self.session.phase, "roger")

    def test_complete_session(self):
        self.start_roger()

        self.popen.assert_called_once()
        self.window.set_ptt.assert_not_called()

        self.proc.poll.return_value = 0
        self.timer(0.05)

        self.assertEqual(self.session.phase, "tail")
        self.assertTrue(self.window.tx)

        self.timer(0.20)

        self.assertEqual(self.session.phase, "idle")
        self.window.set_ptt.assert_called_once_with(False)

    def test_no_roger_without_speech(self):
        self.snapshot["mumble_native"] = False
        self.window._update_voip_tx_session(True)
        self.assertFalse(self.session.active)
        self.popen.assert_not_called()

    def test_unknown_routing(self):
        self.routes = None
        self.window._update_voip_tx_session(True)
        self.assertFalse(self.session.active)

    def test_unknown_speaker(self):
        self.snapshot["mumble_native"] = None
        self.window._update_voip_tx_session(True)
        self.assertFalse(self.session.active)

    def test_disabled_platform(self):
        self.window.voip_roger_platforms[
            "mumble_native"
        ].isChecked = lambda: False

        self.window._update_voip_tx_session(True)
        self.assertFalse(self.session.active)

    def test_waiting_keeps_ptt(self):
        self.begin()
        self.silence()
        self.timer(0.05)
        self.assertEqual(self.session.phase, "waiting")
        self.window.set_ptt.assert_not_called()
        self.popen.assert_not_called()

    def test_new_audio_during_waiting(self):
        self.begin()
        self.silence()

        self.snapshot["mumble_native"] = True
        self.window._update_voip_tx_session(True)
        self.assertEqual(self.session.phase, "speech")

        self.timer(0.30)

        self.popen.assert_not_called()
        self.window.set_ptt.assert_not_called()

    def test_new_audio_during_roger(self):
        self.start_roger()

        self.snapshot["mumble_native"] = True
        self.window._update_voip_tx_session(True)

        self.proc.kill.assert_called_once()
        self.assertEqual(self.session.phase, "speech")

        self.timer(0.10)

        self.window.set_ptt.assert_not_called()
        self.assertTrue(self.window.tx)

    def test_new_audio_during_tail(self):
        self.start_roger()

        self.proc.poll.return_value = 0
        self.timer(0.05)
        self.assertEqual(self.session.phase, "tail")

        self.snapshot["mumble_native"] = True
        self.window._update_voip_tx_session(True)

        self.timer(0.20)

        self.assertEqual(self.session.phase, "speech")
        self.window.set_ptt.assert_not_called()

    def test_protection_during_waiting(self):
        self.begin()
        self.silence()

        self.window.protection_muted = True
        self.timer(0.05)

        self.assertFalse(self.session.active)
        self.window.set_ptt.assert_called_once_with(False)
        self.popen.assert_not_called()

    def test_protection_during_roger(self):
        self.start_roger()

        self.window.protection_muted = True
        self.timer(0.05)

        self.proc.kill.assert_called_once()
        self.window.set_ptt.assert_called_once_with(False)

    def test_cancel_invalidates_timer(self):
        self.begin()
        self.silence()

        self.window.set_ptt(False)
        self.timer(0.30)

        self.popen.assert_not_called()
        self.window.set_ptt.assert_called_once_with(False)

    def test_playback_failure_releases_ptt(self):
        self.start_roger()

        self.proc.poll.return_value = 1
        self.timer(0.05)

        self.assertFalse(self.session.active)
        self.window.set_ptt.assert_called_once_with(False)

    def test_process_start_failure_releases_ptt(self):
        self.begin()
        self.silence()

        self.popen.side_effect = RuntimeError("start failed")
        self.timer(0.30)

        self.assertFalse(self.session.active)
        self.window.set_ptt.assert_called_once_with(False)

    def test_missing_sink_releases_ptt(self):
        self.begin()
        self.silence()

        self.window.target_sink.currentData = lambda: None
        self.timer(0.30)

        self.popen.assert_not_called()
        self.window.set_ptt.assert_called_once_with(False)

    def test_original_tx_time_preserved(self):
        self.begin()
        self.silence()

        self.snapshot["mumble_native"] = True
        self.window._update_voip_tx_session(True)

        self.assertEqual(self.window.tx_since, 99.0)
        self.assertEqual(self.session.started_at, 100.0)

    def test_delayed_speaker_status_keeps_ptt(self):
        self.begin()
        self.silence()
        self.snapshot["mumble_native"] = True

        self.timer(0.30)

        self.assertEqual(self.session.phase, "waiting")
        self.window.set_ptt.assert_not_called()
        self.popen.assert_not_called()

        self.snapshot["mumble_native"] = False
        self.timer(0.10)

        self.assertEqual(self.session.phase, "roger")
        self.popen.assert_called_once()

    def test_stale_active_speaker_releases_ptt(self):
        self.begin()
        self.silence()
        self.snapshot["mumble_native"] = True

        self.timer(0.30)
        self.window.set_ptt.assert_not_called()

        self.timer(3.10)

        self.assertFalse(self.session.active)
        self.window.set_ptt.assert_called_once_with(False)
        self.popen.assert_not_called()

    def test_speaker_during_roger_keeps_ptt(self):
        self.start_roger()
        self.snapshot["mumble_native"] = True

        self.timer(0.05)

        self.proc.kill.assert_called_once()
        self.assertEqual(self.session.phase, "waiting")
        self.window.set_ptt.assert_not_called()

        self.window._update_voip_tx_session(True)

        self.assertEqual(self.session.phase, "speech")
        self.timer(0.30)
        self.window.set_ptt.assert_not_called()

    def test_speaker_during_tail_keeps_ptt(self):
        self.start_roger()
        self.proc.poll.return_value = 0
        self.timer(0.05)

        self.assertEqual(self.session.phase, "tail")

        self.snapshot["mumble_native"] = True
        self.timer(0.20)

        self.assertEqual(self.session.phase, "waiting")
        self.window.set_ptt.assert_not_called()

    def test_waiting_speaker_does_not_extend_deadline(self):
        self.begin()
        self.silence()

        deadline = self.session.deadline
        self.snapshot["mumble_native"] = True

        for _ in range(10):
            self.timer(0.10)
            self.assertEqual(self.session.deadline, deadline)

        self.window.set_ptt.assert_not_called()

    def test_tot_during_speaker_wait(self):
        self.begin()
        self.silence()
        self.snapshot["mumble_native"] = True

        self.timer(0.30)

        self.window.tx_since = self.now - 180
        self.timer(0.05)

        self.assertFalse(self.session.active)
        self.window.set_ptt.assert_called_once_with(False)
        self.popen.assert_not_called()

    def test_delayed_status_does_not_repeat_roger(self):
        self.start_roger()

        self.snapshot["mumble_native"] = True
        self.timer(0.05)

        self.assertEqual(self.session.phase, "waiting")
        self.assertTrue(self.session.roger_started)

        self.snapshot["mumble_native"] = False
        self.timer(0.30)

        self.popen.assert_called_once()
        self.window.set_ptt.assert_called_once_with(False)
        self.assertFalse(self.session.active)

    def test_delayed_tail_status_does_not_repeat_roger(self):
        self.start_roger()
        self.proc.poll.return_value = 0
        self.timer(0.05)

        self.snapshot["mumble_native"] = True
        self.timer(0.05)

        self.assertEqual(self.session.phase, "waiting")
        self.assertTrue(self.session.roger_started)

        self.snapshot["mumble_native"] = False
        self.timer(0.30)

        self.popen.assert_called_once()
        self.window.set_ptt.assert_called_once_with(False)

    def test_confirmed_new_audio_allows_next_roger(self):
        self.start_roger()

        self.snapshot["mumble_native"] = True
        self.timer(0.05)

        self.assertTrue(self.session.roger_started)

        self.window._update_voip_tx_session(True)

        self.assertFalse(self.session.roger_started)
        self.assertEqual(self.session.phase, "speech")

        self.snapshot["mumble_native"] = False
        self.window._update_voip_tx_session(False)

        self.timer(0.30)
        self.timer(0.05)

        self.assertEqual(self.session.phase, "roger")
        self.assertEqual(self.popen.call_count, 2)
        self.assertEqual(self.window.tx_since, 99.0)
        self.window.set_ptt.assert_not_called()

    def test_roger_marker_reset_on_cancel(self):
        self.start_roger()

        self.assertTrue(self.session.roger_started)
        self.window.set_ptt(False)

        self.assertFalse(self.session.roger_started)
        self.assertFalse(self.session.active)

    def start_audio_event(self):
        self.window.tx = False
        self.window.tx_since = None
        self.window.active_tx_kind = None
        self.snapshot["mumble_native"] = True

        self.window.on_audio_activity(True)

        self.assertTrue(self.window.tx)
        self.assertTrue(self.window.outgoing_audio_active)

    def end_audio_event(self):
        self.snapshot["mumble_native"] = False
        self.window.on_audio_activity(False)

    def test_audio_event_starts_session(self):
        self.start_audio_event()

        self.assertEqual(self.session.phase, "speech")
        self.assertEqual(self.window.tx_since, self.now)
        self.window.set_ptt.assert_called_once_with(True)

    def test_audio_event_complete_passage(self):
        self.start_audio_event()
        self.end_audio_event()

        self.assertEqual(self.session.phase, "waiting")
        self.assertTrue(self.window.tx)
        self.assertFalse(self.window.outgoing_audio_active)

        self.timer(0.30)
        self.assertEqual(self.session.phase, "roger")

        self.proc.poll.return_value = 0
        self.timer(0.05)
        self.assertEqual(self.session.phase, "tail")

        self.timer(0.20)
        self.assertFalse(self.window.tx)
        self.assertFalse(self.session.active)

        self.assertEqual(
            [c.args for c in self.window.set_ptt.call_args_list],
            [(True,), (False,)]
        )

    def test_audio_event_interrupts_roger(self):
        self.start_audio_event()
        started = self.window.tx_since
        self.end_audio_event()
        self.timer(0.30)

        self.snapshot["mumble_native"] = True
        self.window.on_audio_activity(True)

        self.proc.kill.assert_called_once()
        self.assertEqual(self.session.phase, "speech")
        self.assertEqual(self.window.tx_since, started)

        self.timer(0.10)
        self.assertTrue(self.window.tx)

        self.assertNotIn(
            (False,),
            [c.args for c in self.window.set_ptt.call_args_list]
        )

    def test_audio_event_interrupts_waiting(self):
        self.start_audio_event()
        self.end_audio_event()

        self.snapshot["mumble_native"] = True
        self.window.on_audio_activity(True)
        self.timer(0.30)

        self.assertEqual(self.session.phase, "speech")
        self.assertTrue(self.window.tx)
        self.popen.assert_not_called()

    def test_audio_event_interrupts_tail(self):
        self.start_audio_event()
        self.end_audio_event()
        self.timer(0.30)

        self.proc.poll.return_value = 0
        self.timer(0.05)

        self.snapshot["mumble_native"] = True
        self.window.on_audio_activity(True)
        self.timer(0.20)

        self.assertEqual(self.session.phase, "speech")
        self.assertTrue(self.window.tx)

    def test_audio_event_feature_disabled(self):
        self.window.voip_roger_enabled.isChecked = lambda: False

        self.start_audio_event()
        self.assertFalse(self.session.active)

        self.end_audio_event()
        self.assertFalse(self.window.tx)
        self.popen.assert_not_called()

    def test_audio_event_without_confirmed_speaker(self):
        self.window.tx = False
        self.snapshot["mumble_native"] = False

        self.window.on_audio_activity(True)
        self.assertTrue(self.window.tx)
        self.assertFalse(self.session.active)

        self.window.on_audio_activity(False)
        self.assertFalse(self.window.tx)
        self.popen.assert_not_called()

    def test_audio_event_voice_filter_blocks(self):
        self.window.tx = False
        self.window._voip_hf_voice_allowed.return_value = (
            False, "no speaker"
        )

        self.window.on_audio_activity(True)

        self.assertFalse(self.window.tx)
        self.assertFalse(self.session.active)
        self.popen.assert_not_called()

    def test_audio_event_protection_blocks(self):
        self.window.tx = False
        self.window.protection_muted = True

        self.window.on_audio_activity(True)

        self.assertFalse(self.window.tx)
        self.assertFalse(self.session.active)
        self.popen.assert_not_called()

    def test_audio_event_room_guard_blocks(self):
        self.window.tx = False
        self.window.mumble_room_guard_until = self.now + 10

        self.window.on_audio_activity(True)

        self.assertFalse(self.window.tx)
        self.assertFalse(self.session.active)

    def test_audio_event_internal_beacon_excluded(self):
        self.window.tx = False
        self.window.tx_source_hint = "beacon"

        self.window.on_audio_activity(True)

        self.assertFalse(self.session.active)
        self.assertEqual(self.window.active_tx_kind, "beacon")

        self.window.on_audio_activity(False)
        self.assertFalse(self.window.tx)
        self.popen.assert_not_called()

    def test_repeated_audio_end_does_not_extend_delay(self):
        self.start_audio_event()
        self.end_audio_event()

        deadline = self.session.deadline
        count = len(self.timers)

        self.window.on_audio_activity(False)
        self.window.on_audio_activity(False)

        self.assertEqual(self.session.deadline, deadline)
        self.assertEqual(len(self.timers), count)
        self.assertTrue(self.window.tx)

    def test_bridge_error_cancels_waiting(self):
        self.begin()
        self.silence()

        self.window._on_bridge_audio_error("capture failed")

        self.assertFalse(self.session.active)
        self.assertFalse(self.window.tx)
        self.window.set_ptt.assert_called_once_with(False)

        self.timer(0.30)
        self.popen.assert_not_called()

    def test_bridge_error_cancels_roger(self):
        self.start_roger()

        self.window._on_bridge_audio_error("playback failed")

        self.proc.kill.assert_called_once()
        self.assertFalse(self.session.active)
        self.assertFalse(self.window.tx)

    def test_failed_bridge_cannot_restart_ptt(self):
        self.window._on_bridge_audio_error("capture failed")

        self.window.set_ptt.reset_mock()
        self.window._on_bridge_audio_activity(True)
        self.window._on_bridge_audio_activity(False)

        self.window.set_ptt.assert_not_called()
        self.assertFalse(self.window.tx)
        self.popen.assert_not_called()

    def test_old_bridge_activity_ignored(self):
        self.window.sender = lambda: object()
        self.window._on_bridge_audio_activity(True)

        self.window.set_ptt.assert_not_called()
        self.assertFalse(self.session.active)

    def test_old_bridge_error_ignored(self):
        self.begin()
        self.window.sender = lambda: object()

        self.window._on_bridge_audio_error("old error")

        self.assertTrue(self.session.active)
        self.assertTrue(self.window.tx)
        self.window.set_ptt.assert_not_called()

    def test_current_bridge_activity_forwarded(self):
        self.window.tx = False
        self.window.tx_since = None

        self.window._on_bridge_audio_activity(True)

        self.assertTrue(self.window.tx)
        self.assertEqual(self.session.phase, "speech")

    def test_stopped_bridge_activity_ignored(self):
        self.window.bridge = None

        self.window._on_bridge_audio_activity(True)

        self.window.set_ptt.assert_not_called()
        self.assertFalse(self.session.active)

    def test_failed_bridge_context_rejected(self):
        self.window._failed_audio_bridge = self.window.bridge

        self.assertFalse(
            self.window._voip_roger_context_allowed()
        )

    def test_late_teamspeak_speaker_arms_session(self):
        self.routes = {"teamspeak"}
        self.snapshot = {"teamspeak": False}
        self.window.tx = False

        self.window.on_audio_activity(True)

        self.assertTrue(self.window.tx)
        self.assertFalse(self.session.active)

        self.snapshot["teamspeak"] = True
        self.window._try_arm_voip_tx_session()

        self.assertEqual(self.session.phase, "speech")
        self.assertEqual(self.session.platforms, {"teamspeak"})
        self.window.set_ptt.assert_called_once_with(True)

    def test_late_external_mumble_speaker_arms_session(self):
        self.routes = {"mumble_external"}
        self.snapshot = {"mumble_external": False}
        self.window.tx = False

        self.window.on_audio_activity(True)
        self.assertFalse(self.session.active)

        self.snapshot["mumble_external"] = True
        self.window._try_arm_voip_tx_session()

        self.assertEqual(self.session.phase, "speech")
        self.assertEqual(
            self.session.platforms, {"mumble_external"}
        )

        self.snapshot["mumble_external"] = False
        self.window.on_audio_activity(False)
        self.timer(0.30)

        self.assertEqual(self.session.phase, "roger")
        self.popen.assert_called_once()

    def test_late_routing_arms_session(self):
        self.routes = None
        self.window.tx = False

        self.window.on_audio_activity(True)
        self.assertFalse(self.session.active)

        self.routes = {"mumble_native"}
        self.window._try_arm_voip_tx_session()

        self.assertEqual(self.session.phase, "speech")

    def test_late_speaker_without_audio_rejected(self):
        self.window.outgoing_audio_active = False
        self.window._try_arm_voip_tx_session()

        self.assertFalse(self.session.active)
        self.window.set_ptt.assert_not_called()

    def test_late_speaker_without_ptt_rejected(self):
        self.window.outgoing_audio_active = True
        self.window.tx = False

        self.window._try_arm_voip_tx_session()

        self.assertFalse(self.session.active)
        self.window.set_ptt.assert_not_called()

    def test_late_speaker_during_protection_rejected(self):
        self.window.outgoing_audio_active = True
        self.window.protection_muted = True

        self.window._try_arm_voip_tx_session()

        self.assertFalse(self.session.active)
        self.window.set_ptt.assert_not_called()

    def test_late_speaker_disabled_platform_rejected(self):
        self.window.outgoing_audio_active = True
        self.routes = {"teamspeak"}
        self.snapshot = {"teamspeak": True}
        self.window.voip_roger_platforms[
            "teamspeak"
        ].isChecked = lambda: False

        self.window._try_arm_voip_tx_session()

        self.assertFalse(self.session.active)
        self.window.set_ptt.assert_not_called()

    def test_late_speaker_preserves_existing_session(self):
        self.begin()
        self.window.outgoing_audio_active = True

        generation = self.session.generation
        started = self.session.started_at

        self.window._try_arm_voip_tx_session()
        self.window._try_arm_voip_tx_session()

        self.assertEqual(self.session.generation, generation)
        self.assertEqual(self.session.started_at, started)
        self.window.set_ptt.assert_not_called()

    def test_late_speaker_after_audio_end_rejected(self):
        self.routes = {"teamspeak"}
        self.snapshot = {"teamspeak": False}
        self.window.tx = False

        self.window.on_audio_activity(True)
        self.window.on_audio_activity(False)

        self.snapshot["teamspeak"] = True
        self.window._try_arm_voip_tx_session()

        self.assertFalse(self.window.tx)
        self.assertFalse(self.session.active)
        self.popen.assert_not_called()

    def test_frn_roger_with_disabled_silent_mumble(self):
        self.routes = {"frn", "mumble_native"}
        self.snapshot = {
            "frn": True,
            "mumble_native": False,
        }

        self.window.voip_roger_platforms[
            "mumble_native"
        ].isChecked = lambda: False

        self.begin()

        self.assertEqual(self.session.platforms, {"frn"})

        self.snapshot["frn"] = False
        self.silence()
        self.timer(0.30)

        self.assertEqual(self.session.phase, "roger")
        self.popen.assert_called_once()

        self.proc.poll.return_value = 0
        self.timer(0.05)
        self.timer(0.20)

        self.assertFalse(self.window.tx)
        self.assertFalse(self.session.active)

    def test_mumble_roger_with_disabled_silent_frn(self):
        self.routes = {"mumble_native", "frn"}
        self.snapshot = {
            "mumble_native": True,
            "frn": False,
        }

        self.window.voip_roger_platforms[
            "frn"
        ].isChecked = lambda: False

        self.start_roger()

        self.assertEqual(
            self.session.platforms, {"mumble_native"}
        )
        self.popen.assert_called_once()

    def test_teamspeak_with_all_other_platforms_disabled(self):
        self.routes = set(self.window.voip_roger_platforms)

        self.snapshot = {
            key: key == "teamspeak"
            for key in self.routes
        }

        for key in self.routes - {"teamspeak"}:
            self.window.voip_roger_platforms[
                key
            ].isChecked = lambda: False

        self.begin()

        self.assertEqual(
            self.session.platforms, {"teamspeak"}
        )

        self.snapshot["teamspeak"] = False
        self.silence()
        self.timer(0.30)

        self.assertEqual(self.session.phase, "roger")
        self.popen.assert_called_once()

    def test_disabled_platform_normal_audio_without_roger(self):
        self.routes = {"mumble_native", "frn"}
        self.snapshot = {
            "mumble_native": True,
            "frn": False,
        }

        self.window.voip_roger_platforms[
            "mumble_native"
        ].isChecked = lambda: False

        self.start_audio_event()

        self.assertTrue(self.window.tx)
        self.assertFalse(self.session.active)

        self.end_audio_event()

        self.assertFalse(self.window.tx)
        self.popen.assert_not_called()

    def test_disabled_speaker_blocks_roger_while_active(self):
        self.routes = {"mumble_native", "frn"}
        self.snapshot["frn"] = False

        self.window.voip_roger_platforms[
            "frn"
        ].isChecked = lambda: False

        self.begin()
        self.silence()

        self.snapshot["frn"] = True
        self.timer(0.30)

        self.assertEqual(self.session.phase, "waiting")
        self.popen.assert_not_called()
        self.window.set_ptt.assert_not_called()

    def test_disabled_speaker_interrupts_running_roger(self):
        self.routes = {"mumble_native", "frn"}
        self.snapshot["frn"] = False

        self.window.voip_roger_platforms[
            "frn"
        ].isChecked = lambda: False

        self.start_roger()

        self.snapshot["frn"] = True
        self.timer(0.05)

        self.proc.kill.assert_called_once()
        self.assertEqual(self.session.phase, "waiting")
        self.assertTrue(self.window.tx)

    def test_disabled_platform_unknown_status_still_rejected(self):
        self.routes = {"mumble_native", "frn"}
        self.snapshot["frn"] = False

        self.window.voip_roger_platforms[
            "frn"
        ].isChecked = lambda: False

        self.begin()
        self.silence()

        self.snapshot["frn"] = None
        self.timer(0.30)

        self.assertFalse(self.session.active)
        self.popen.assert_not_called()

    def test_session_platform_disabled_during_waiting(self):
        self.begin()
        self.silence()

        self.window.voip_roger_platforms[
            "mumble_native"
        ].isChecked = lambda: False

        self.timer(0.30)

        self.assertFalse(self.session.active)
        self.assertFalse(self.window.tx)
        self.popen.assert_not_called()

    def test_session_platform_disabled_during_roger(self):
        self.start_roger()

        self.window.voip_roger_platforms[
            "mumble_native"
        ].isChecked = lambda: False

        self.timer(0.05)

        self.proc.kill.assert_called_once()
        self.assertFalse(self.session.active)
        self.assertFalse(self.window.tx)

    def test_global_disable_during_roger(self):
        self.start_roger()

        self.window.voip_roger_enabled.isChecked = lambda: False

        self.timer(0.05)

        self.proc.kill.assert_called_once()
        self.assertFalse(self.session.active)
        self.assertFalse(self.window.tx)

    def test_mixed_enabled_and_disabled_active_speakers(self):
        self.routes = {"mumble_native", "frn"}
        self.snapshot = {
            "mumble_native": True,
            "frn": True,
        }

        self.window.voip_roger_platforms[
            "mumble_native"
        ].isChecked = lambda: False

        self.window._update_voip_tx_session(True)

        self.assertFalse(self.session.active)
        self.popen.assert_not_called()

    def test_feature_disabled(self):
        self.window.voip_roger_enabled.isChecked = lambda: False
        self.window._update_voip_tx_session(True)
        self.assertFalse(self.session.active)

    def test_pc_mode_excluded(self):
        self.window._mode = lambda: "pc"
        self.window._update_voip_tx_session(True)
        self.assertFalse(self.session.active)


if __name__ == "__main__":
    unittest.main()
