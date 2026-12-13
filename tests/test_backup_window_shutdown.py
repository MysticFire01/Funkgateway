"""Tests for the strict main-window shutdown adapter."""

import unittest

from types import SimpleNamespace
from unittest.mock import Mock, patch

from funkgateway.backup_resource_shutdown import (
    ResourceShutdownError,
)

from funkgateway.backup_window_shutdown import (
    WindowRestoreShutdown,
    AUDIO_PROCESS_FIELDS,
)


class BackupWindowShutdownTests(unittest.TestCase):

    def setUp(self):
        self.window = SimpleNamespace(
            ptt=None,
            tx=False,
            tx_since=None,
            tx_lbl=Mock(),
            findChildren=Mock(return_value=[]),
            _invalidate_voip_roger_routes=Mock(),
            _cancel_voip_tx_session=Mock(),
            _stop_pc_mic_monitor=Mock(),
            _stop_parrot_capture=Mock(),
            stop_voip_parrot=Mock(),
            stop_pc_parrot=Mock(),
        )

        def block():
            self.window._restore_transmission_blocked = True

        self.window._block_restore_transmission = Mock(
            side_effect=block
        )

        self.adapter = WindowRestoreShutdown(
            self.window
        )

    def block(self):
        self.adapter.block_transmission()

    def test_interlock_activated(self):
        self.assertIs(
            self.adapter.block_transmission(),
            True,
        )

        self.assertTrue(
            self.window._restore_transmission_blocked
        )

    def test_unconfirmed_interlock_rejected(self):
        self.window._block_restore_transmission = Mock()

        with self.assertRaises(
            ResourceShutdownError
        ):
            self.adapter.block_transmission()

    def test_ptt_release_requires_interlock(self):
        with self.assertRaises(
            ResourceShutdownError
        ):
            self.adapter.release_ptt()

    def test_inactive_ptt_confirmed(self):
        self.block()

        self.assertIs(
            self.adapter.release_ptt(),
            True,
        )

    def test_ptt_failure_propagated(self):
        self.block()

        with patch(
            "funkgateway.backup_window_shutdown."
            "shutdown_window_ptt",
            side_effect=RuntimeError(),
        ):
            with self.assertRaises(RuntimeError):
                self.adapter.release_ptt()

    def test_ptt_state_checked_after_release(self):
        self.block()
        self.window.tx = True

        with patch(
            "funkgateway.backup_window_shutdown."
            "shutdown_window_ptt",
            return_value="released",
        ):
            with self.assertRaises(
                ResourceShutdownError
            ):
                self.adapter.release_ptt()

    def test_timer_shutdown(self):
        self.block()

        timer = Mock()
        timer.isActive.return_value = False

        self.window.findChildren.return_value = [
            timer,
            timer,
        ]

        self.assertIs(
            self.adapter.stop_timers(),
            True,
        )

        timer.stop.assert_called_once()

    def test_active_timer_rejected(self):
        self.block()

        timer = Mock()
        timer.isActive.return_value = True

        self.window.findChildren.return_value = [
            timer,
        ]

        with self.assertRaises(
            ResourceShutdownError
        ):
            self.adapter.stop_timers()

    def test_audio_shutdown_requires_interlock(self):
        with self.assertRaises(
            ResourceShutdownError
        ):
            self.adapter.stop_audio()

    def test_audio_shutdown_without_resources(self):
        self.block()

        self.assertIs(
            self.adapter.stop_audio(),
            True,
        )

        self.window._stop_pc_mic_monitor.assert_called_once()
        self.window._stop_parrot_capture.assert_called_once()
        self.window._cancel_voip_tx_session.assert_called_once()

    def test_audio_stop_events_set(self):
        self.block()

        self.window.parrot_capture_stop = Mock()
        self.window.pc_mic_monitor_stop = Mock()
        self.window.voip_parrot_stop = Mock()

        self.adapter.stop_audio()

        for event in (
            self.window.parrot_capture_stop,
            self.window.pc_mic_monitor_stop,
            self.window.voip_parrot_stop,
        ):
            event.set.assert_called_once()

    def test_stop_events_precede_process_termination(self):
        self.block()
        events = []

        self.window.pc_mic_monitor_stop = Mock()
        self.window.pc_mic_monitor_stop.set.side_effect = (
            lambda: events.append("signal")
        )

        process = Mock()
        process.poll.side_effect = [None, 0]

        process.terminate.side_effect = (
            lambda: events.append("terminate")
        )

        self.window.pc_mic_monitor_proc = process

        self.adapter.stop_audio()

        self.assertEqual(
            events,
            ["signal", "terminate"],
        )

    def test_active_voip_parrot_stopped(self):
        self.block()
        self.window.voip_parrot_running = True

        self.adapter.stop_audio()

        self.window.stop_voip_parrot.assert_called_once()

    def test_active_pc_parrot_stopped(self):
        self.block()
        self.window.pc_parrot_running = True

        self.adapter.stop_audio()

        self.window.stop_pc_parrot.assert_called_once()

    def test_process_reference_preserved(self):
        self.block()

        process = Mock()
        process.poll.side_effect = [None, 0]

        self.window.pc_mic_monitor_proc = process

        def stop():
            self.window.pc_mic_monitor_proc = None

        self.window._stop_pc_mic_monitor.side_effect = (
            stop
        )

        self.adapter.stop_audio()

        process.terminate.assert_called_once()

        self.assertIn(
            process,
            self.adapter._processes,
        )

    def test_thread_reference_preserved(self):
        self.block()

        thread = Mock()
        thread.is_alive.side_effect = [True, False]

        self.window.pc_mic_monitor_thread = thread

        def stop():
            self.window.pc_mic_monitor_thread = None

        self.window._stop_pc_mic_monitor.side_effect = (
            stop
        )

        self.adapter.stop_audio()

        thread.join.assert_called_once()

    def test_all_known_process_fields_captured(self):
        self.block()

        resources = []

        for name in AUDIO_PROCESS_FIELDS:
            process = Mock()
            process.poll.return_value = 0

            setattr(
                self.window,
                name,
                process,
            )

            resources.append(process)

        self.adapter.stop_audio()

        self.assertEqual(
            self.adapter._processes,
            tuple(resources),
        )

    def test_audio_bridge_stopped(self):
        self.block()

        self.window.bridge = SimpleNamespace(
            stop=Mock(),
            proc_in=None,
            proc_out=None,
            thread=None,
        )

        self.adapter.stop_audio()

        self.window.bridge.stop.assert_called_once()

    def test_rx_detector_stopped(self):
        self.block()

        self.window.rx_detector = SimpleNamespace(
            stop=Mock(),
            proc=None,
            proc_out=None,
            thread=None,
        )

        self.adapter.stop_audio()

        self.window.rx_detector.stop.assert_called_once()

    def test_other_audio_stops_attempted_after_failure(self):
        self.block()

        self.window._stop_pc_mic_monitor.side_effect = (
            RuntimeError()
        )

        with self.assertRaises(
            ResourceShutdownError
        ):
            self.adapter.stop_audio()

        self.window._stop_parrot_capture.assert_called_once()

    def test_audio_failure_remains_recorded(self):
        self.block()

        self.window._stop_pc_mic_monitor.side_effect = (
            RuntimeError()
        )

        with self.assertRaises(
            ResourceShutdownError
        ):
            self.adapter.stop_audio()

        with self.assertRaises(
            ResourceShutdownError
        ):
            self.adapter.verify_audio_shutdown()

    def test_final_verification_success(self):
        self.block()
        self.adapter.release_ptt()
        self.adapter.stop_timers()
        self.adapter.stop_audio()

        self.assertIs(
            self.adapter.verify_audio_shutdown(),
            True,
        )

    def test_final_verification_detects_new_process(self):
        self.block()
        self.adapter.stop_audio()

        process = Mock()
        process.poll.return_value = None

        self.window.roger_proc = process

        with self.assertRaises(
            ResourceShutdownError
        ):
            self.adapter.verify_audio_shutdown()

    def test_final_verification_detects_new_thread(self):
        self.block()

        thread = Mock()
        thread.is_alive.return_value = True

        self.window.parrot_capture_thread = thread

        with self.assertRaises(
            ResourceShutdownError
        ):
            self.adapter.verify_audio_shutdown()

    def test_final_verification_detects_restarted_timer(self):
        self.block()

        timer = Mock()
        timer.isActive.return_value = False

        self.window.findChildren.return_value = [
            timer,
        ]

        self.adapter.stop_timers()

        timer.isActive.return_value = True

        with self.assertRaises(
            ResourceShutdownError
        ):
            self.adapter.verify_audio_shutdown()

    def test_final_verification_detects_active_ptt(self):
        self.block()
        self.window.ptt = Mock()

        with self.assertRaises(
            ResourceShutdownError
        ):
            self.adapter.verify_audio_shutdown()


if __name__ == "__main__":
    unittest.main()
