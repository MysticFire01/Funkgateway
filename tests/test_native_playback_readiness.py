"""Tests for native audio playback readiness."""

import threading
import unittest

from types import SimpleNamespace
from unittest.mock import Mock, PropertyMock

from funkgateway.native_audio_output import (
    NativeAudioOutput,
    playback_output_ready,
)


class NativePlaybackReadinessTests(unittest.TestCase):

    def setUp(self):
        self.output = NativeAudioOutput("mumble_native")
        self.proc = Mock()
        self.proc.poll.return_value = None
        self.proc.stdin.closed = False
        self.output._proc = self.proc

    def test_running_process(self):
        self.assertTrue(self.output.playback_ready())

    def test_native_helper(self):
        self.assertTrue(playback_output_ready(self.output))

    def test_missing_process(self):
        self.output._proc = None
        self.assertFalse(self.output.playback_ready())

    def test_terminated_process(self):
        self.proc.poll.return_value = 0
        self.assertFalse(self.output.playback_ready())

    def test_crashed_process(self):
        self.proc.poll.return_value = -9
        self.assertFalse(self.output.playback_ready())

    def test_missing_pipe(self):
        self.proc.stdin = None
        self.assertFalse(self.output.playback_ready())

    def test_closed_pipe(self):
        self.proc.stdin.closed = True
        self.assertFalse(self.output.playback_ready())

    def test_process_status_error(self):
        self.proc.poll.side_effect = RuntimeError("test")
        self.assertFalse(self.output.playback_ready())

    def test_missing_output(self):
        self.assertFalse(playback_output_ready(None))

    def test_sounddevice_active(self):
        stream = SimpleNamespace(closed=False, active=True)
        self.assertTrue(playback_output_ready(stream))

    def test_sounddevice_inactive(self):
        stream = SimpleNamespace(closed=False, active=False)
        self.assertFalse(playback_output_ready(stream))

    def test_sounddevice_closed(self):
        stream = SimpleNamespace(closed=True, active=False)
        self.assertFalse(playback_output_ready(stream))

    def test_sounddevice_status_error(self):
        stream = Mock()
        stream.closed = False
        type(stream).active = PropertyMock(
            side_effect=RuntimeError("test")
        )
        self.assertFalse(playback_output_ready(stream))

    def test_unknown_output_object(self):
        self.assertFalse(playback_output_ready(object()))

    def test_independent_platforms(self):
        for platform in ("frn", "zello"):
            other = NativeAudioOutput(platform)
            self.assertFalse(playback_output_ready(other))

        self.assertTrue(playback_output_ready(self.output))

    def test_lifecycle_lock_is_nonblocking(self):
        acquired = threading.Event()
        release = threading.Event()
        completed = threading.Event()
        results = []

        def hold_lock():
            with self.output._lock:
                acquired.set()
                release.wait(timeout=5.0)

        def check_status():
            results.append(self.output.playback_ready())
            completed.set()

        owner = threading.Thread(target=hold_lock)
        checker = threading.Thread(target=check_status)

        owner.start()

        try:
            self.assertTrue(acquired.wait(timeout=1.0))
            checker.start()

            self.assertTrue(
                completed.wait(timeout=0.5),
                "Readiness check blocked on lifecycle lock"
            )

            self.assertEqual(results, [False])

        finally:
            release.set()
            owner.join(timeout=2.0)

            if checker.ident is not None:
                checker.join(timeout=2.0)

        self.assertTrue(self.output.playback_ready())

    def test_status_does_not_restart_process(self):
        self.proc.poll.return_value = -9

        for _ in range(10):
            self.assertFalse(self.output.playback_ready())

        self.proc.terminate.assert_not_called()
        self.proc.kill.assert_not_called()
        self.proc.wait.assert_not_called()

    def test_status_keeps_process_reference(self):
        self.assertTrue(self.output.playback_ready())
        self.assertIs(self.output._proc, self.proc)


if __name__ == "__main__":
    unittest.main()
