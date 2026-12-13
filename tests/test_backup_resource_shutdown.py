"""Tests for bounded background resource shutdown."""

import subprocess
import sys
import threading
import unittest

from types import SimpleNamespace
from unittest.mock import Mock

from funkgateway.backup_resource_shutdown import (
    ResourceShutdownError,
    stop_process,
    wait_for_thread,
    stop_timer,
    unique_resources,
    stop_resource_group,
    stop_audio_component,
)


class BackupResourceShutdownTests(unittest.TestCase):

    def process(self):
        process = Mock()
        process.poll.side_effect = [None, 0]
        return process

    def thread(self):
        thread = Mock()
        thread.is_alive.side_effect = [True, False]
        return thread

    def timer(self):
        timer = Mock()
        timer.isActive.return_value = False
        return timer

    def test_inactive_process(self):
        self.assertEqual(
            stop_process(None),
            "inactive",
        )

    def test_already_stopped_process(self):
        process = Mock()
        process.poll.return_value = 0

        self.assertEqual(
            stop_process(process),
            "already_stopped",
        )

        process.terminate.assert_not_called()

    def test_process_termination(self):
        process = self.process()

        self.assertEqual(
            stop_process(process),
            "stopped",
        )

        process.terminate.assert_called_once()
        process.wait.assert_called_once_with(
            timeout=2.0
        )

    def test_process_timeout_escalates_to_kill(self):
        process = self.process()

        process.wait.side_effect = [
            subprocess.TimeoutExpired("test", 2),
            0,
        ]

        stop_process(process)

        process.kill.assert_called_once()
        self.assertEqual(
            process.wait.call_count,
            2,
        )

    def test_process_kill_failure_detected(self):
        process = Mock()
        process.poll.return_value = None

        process.wait.side_effect = (
            subprocess.TimeoutExpired("test", 2)
        )

        process.kill.side_effect = OSError()

        with self.assertRaises(
            ResourceShutdownError
        ):
            stop_process(process)

    def test_process_still_running_rejected(self):
        process = Mock()
        process.poll.return_value = None

        with self.assertRaises(
            ResourceShutdownError
        ):
            stop_process(process)

    def test_process_terminate_failure_detected(self):
        process = Mock()
        process.poll.return_value = None

        process.terminate.side_effect = OSError()

        with self.assertRaises(
            ResourceShutdownError
        ):
            stop_process(process)

    def test_real_subprocess_shutdown(self):
        process = subprocess.Popen(
            [
                sys.executable,
                "-c",
                "import time; time.sleep(60)",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

        try:
            self.assertEqual(
                stop_process(process),
                "stopped",
            )

            self.assertIsNotNone(
                process.poll()
            )

        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)

    def test_inactive_thread(self):
        self.assertEqual(
            wait_for_thread(None),
            "inactive",
        )

    def test_already_stopped_thread(self):
        thread = Mock()
        thread.is_alive.return_value = False

        self.assertEqual(
            wait_for_thread(thread),
            "already_stopped",
        )

        thread.join.assert_not_called()

    def test_thread_join_confirmed(self):
        thread = self.thread()

        self.assertEqual(
            wait_for_thread(thread),
            "stopped",
        )

        thread.join.assert_called_once_with(
            timeout=2.0
        )

    def test_running_thread_rejected(self):
        thread = Mock()
        thread.is_alive.return_value = True

        with self.assertRaises(
            ResourceShutdownError
        ):
            wait_for_thread(thread)

    def test_current_thread_rejected(self):
        with self.assertRaises(
            ResourceShutdownError
        ):
            wait_for_thread(
                threading.current_thread()
            )

    def test_real_thread_shutdown(self):
        stop = threading.Event()

        thread = threading.Thread(
            target=stop.wait,
            daemon=True,
        )

        thread.start()

        try:
            stop.set()

            wait_for_thread(thread)

            self.assertFalse(
                thread.is_alive()
            )

        finally:
            stop.set()
            thread.join(timeout=5)

    def test_inactive_timer(self):
        self.assertEqual(
            stop_timer(None),
            "inactive",
        )

    def test_timer_stopped(self):
        timer = self.timer()

        self.assertEqual(
            stop_timer(timer),
            "stopped",
        )

        timer.stop.assert_called_once()

    def test_active_timer_rejected(self):
        timer = Mock()
        timer.isActive.return_value = True

        with self.assertRaises(
            ResourceShutdownError
        ):
            stop_timer(timer)

    def test_duplicate_references_removed(self):
        first = Mock()
        second = Mock()

        self.assertEqual(
            unique_resources(
                [None, first, first, second]
            ),
            (first, second),
        )

    def test_empty_resource_group(self):
        self.assertEqual(
            stop_resource_group(),
            {
                "processes": 0,
                "threads": 0,
                "timers": 0,
            },
        )

    def test_resource_group_shutdown(self):
        result = stop_resource_group(
            processes=[self.process()],
            threads=[self.thread()],
            timers=[self.timer()],
        )

        self.assertEqual(
            result,
            {
                "processes": 1,
                "threads": 1,
                "timers": 1,
            },
        )

    def test_group_continues_after_failure(self):
        failing = Mock()
        failing.poll.return_value = None

        failing.terminate.side_effect = OSError()

        working = self.process()
        thread = self.thread()

        with self.assertRaises(
            ResourceShutdownError
        ):
            stop_resource_group(
                processes=[failing, working],
                threads=[thread],
            )

        working.terminate.assert_called_once()
        thread.join.assert_called_once()

    def test_group_deduplicates_processes(self):
        process = self.process()

        result = stop_resource_group(
            processes=[process, process],
        )

        self.assertEqual(
            result["processes"],
            1,
        )

        process.terminate.assert_called_once()

    def test_audio_component_shutdown(self):
        process = self.process()
        thread = self.thread()

        component = SimpleNamespace(
            proc_in=process,
            proc_out=None,
            thread=thread,
            stop=Mock(),
        )

        result = stop_audio_component(component)

        component.stop.assert_called_once()

        self.assertEqual(
            result["processes"],
            1,
        )

        self.assertEqual(
            result["threads"],
            1,
        )

    def test_audio_resources_retained_after_stop(self):
        process = self.process()
        thread = self.thread()

        component = SimpleNamespace(
            proc_in=process,
            thread=thread,
        )

        def stop():
            component.proc_in = None
            component.thread = None

        component.stop = stop

        stop_audio_component(component)

        process.terminate.assert_called_once()
        thread.join.assert_called_once()

    def test_audio_stop_failure_still_checks_resources(self):
        process = self.process()

        component = SimpleNamespace(
            proc_in=process,
            stop=Mock(side_effect=RuntimeError()),
        )

        with self.assertRaises(
            ResourceShutdownError
        ):
            stop_audio_component(component)

        process.terminate.assert_called_once()

    def test_inactive_audio_component(self):
        self.assertEqual(
            stop_audio_component(None),
            {
                "processes": 0,
                "threads": 0,
                "timers": 0,
            },
        )

    def test_invalid_timeouts_rejected(self):
        for timeout in (
            0,
            -1,
            True,
            None,
            11,
            float("nan"),
            float("inf"),
        ):
            with self.assertRaises(
                ResourceShutdownError
            ):
                stop_process(
                    None,
                    timeout=timeout,
                )

    def test_error_does_not_expose_private_details(self):
        process = Mock()
        process.poll.return_value = None

        process.terminate.side_effect = OSError(
            "artificial-private-details"
        )

        with self.assertRaises(
            ResourceShutdownError
        ) as error:
            stop_process(process)

        self.assertNotIn(
            "artificial-private-details",
            str(error.exception),
        )


if __name__ == "__main__":
    unittest.main()
