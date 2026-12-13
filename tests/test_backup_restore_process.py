"""Tests for explicit external restore authorization."""

import io
import os
import socket
import subprocess
import sys
import tempfile
import threading
import unittest

from pathlib import Path
from types import MappingProxyType
from unittest.mock import Mock

from funkgateway.backup_coordinator import PreparedRestore

from funkgateway.backup_restore_ipc import (
    encode_restore_request,
    write_restore_message,
)

from funkgateway.backup_restore_process import (
    READY,
    AUTHORIZE,
    CANCEL,
    RestoreProcessError,
    open_process_handle,
    wait_for_process_exit,
    receive_control,
    send_control,
    run_restore_protocol,
)


class BackupRestoreProcessTests(unittest.TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.target = Path(self.temp.name)

        self.options = {
            "confirmed": True,
            "acknowledge_warnings": False,
            "restore_zello": False,
            "overwrite_zello": False,
            "automatic_cleanup": False,
            "retention_count": 3,
        }

        self.prepared = PreparedRestore(
            target=self.target,
            application_version="0.6.132",
            created_at="2026-12-12T12:00:00+00:00",
            file_count=1,
            total_size=2,
            warnings=(),
            has_mumble_settings=False,
            files=MappingProxyType({
                "config.json": b"{}",
            }),
        )

        self.executor = Mock(
            return_value={"restored_files": 1}
        )

        self.waiter = Mock(return_value=True)

    def payload(self):
        return encode_restore_request(
            self.prepared,
            self.options,
        )

    def exchange(
        self,
        command=AUTHORIZE,
        *,
        payload=None,
        expected_ready=True,
    ):
        parent, child = socket.socketpair()

        results = []
        errors = []

        def run_child():
            try:
                results.append(
                    run_restore_protocol(
                        child,
                        self.target,
                        10,
                        executor=self.executor,
                        wait_for_exit=self.waiter,
                        timeout=3,
                    )
                )

            except Exception as exc:
                errors.append(exc)

        thread = threading.Thread(
            target=run_child,
            daemon=True,
        )

        thread.start()

        try:
            parent.settimeout(5)

            with parent.makefile(
                "rwb",
                buffering=0,
            ) as stream:
                write_restore_message(
                    stream,
                    self.payload()
                    if payload is None
                    else payload,
                )

                if expected_ready:
                    self.assertEqual(
                        receive_control(stream),
                        READY,
                    )

                    self.executor.assert_not_called()

                    if command is not None:
                        stream.write(command)
                        stream.flush()

        finally:
            parent.close()
            thread.join(10)

        self.assertFalse(thread.is_alive())

        return results, errors

    def test_explicit_authorization(self):
        results, errors = self.exchange()

        self.assertEqual(errors, [])
        self.assertEqual(
            results[0]["status"],
            "completed",
        )

        self.executor.assert_called_once()

    def test_executor_runs_only_after_parent_exit(self):
        calls = []

        self.waiter.side_effect = (
            lambda *args: calls.append("exit") or True
        )

        self.executor.side_effect = (
            lambda *args, **kwargs:
                calls.append("restore") or {}
        )

        self.exchange()

        self.assertEqual(
            calls,
            ["exit", "restore"],
        )

    def test_restore_options_preserved(self):
        self.exchange()

        _, kwargs = self.executor.call_args

        self.assertEqual(kwargs, self.options)

    def test_cancellation(self):
        results, errors = self.exchange(CANCEL)

        self.assertEqual(errors, [])
        self.assertEqual(
            results[0]["status"],
            "cancelled",
        )

        self.executor.assert_not_called()
        self.waiter.assert_not_called()

    def test_eof_is_not_authorization(self):
        results, errors = self.exchange(None)

        self.assertEqual(results, [])
        self.assertIsInstance(
            errors[0],
            RestoreProcessError,
        )

        self.executor.assert_not_called()

    def test_invalid_command(self):
        results, errors = self.exchange(
            b"INVALID!"
        )

        self.assertEqual(results, [])
        self.assertIsInstance(
            errors[0],
            RestoreProcessError,
        )

        self.executor.assert_not_called()

    def test_truncated_command(self):
        results, errors = self.exchange(b"FG")

        self.assertEqual(results, [])
        self.assertTrue(errors)
        self.executor.assert_not_called()

    def test_invalid_request_rejected(self):
        results, errors = self.exchange(
            payload=b"{}",
            expected_ready=False,
        )

        self.assertEqual(results, [])
        self.assertTrue(errors)
        self.executor.assert_not_called()

    def test_parent_exit_timeout(self):
        self.waiter.return_value = False

        results, errors = self.exchange()

        self.assertEqual(results, [])
        self.assertIsInstance(
            errors[0],
            RestoreProcessError,
        )

        self.executor.assert_not_called()

    def test_parent_monitor_failure(self):
        self.waiter.side_effect = RestoreProcessError(
            "artificial failure"
        )

        results, errors = self.exchange()

        self.assertEqual(results, [])
        self.assertTrue(errors)
        self.executor.assert_not_called()

    def test_executor_failure_not_reported_as_success(self):
        self.executor.side_effect = RuntimeError(
            "artificial failure"
        )

        results, errors = self.exchange()

        self.assertEqual(results, [])
        self.assertTrue(errors)

    def test_control_roundtrip(self):
        stream = io.BytesIO()

        send_control(stream, AUTHORIZE)
        stream.seek(0)

        self.assertEqual(
            receive_control(stream),
            AUTHORIZE,
        )

    def test_unknown_control_rejected(self):
        with self.assertRaises(RestoreProcessError):
            send_control(
                io.BytesIO(),
                b"INVALID!",
            )

    def test_invalid_pid_rejected(self):
        with self.assertRaises(RestoreProcessError):
            open_process_handle(-1)

    def test_real_running_process_handle(self):
        fd = open_process_handle(os.getpid())

        try:
            self.assertFalse(
                wait_for_process_exit(fd, 0.05)
            )

        finally:
            os.close(fd)

    def test_real_process_termination(self):
        process = subprocess.Popen(
            [
                sys.executable,
                "-c",
                "import time; time.sleep(0.3)",
            ]
        )

        fd = open_process_handle(process.pid)

        try:
            self.assertTrue(
                wait_for_process_exit(fd, 5)
            )

            process.wait(timeout=5)

        finally:
            os.close(fd)

            if process.poll() is None:
                process.kill()
                process.wait()

    def test_non_pid_descriptor_rejected(self):
        read_fd, write_fd = os.pipe()

        try:
            os.close(write_fd)

            with self.assertRaises(RestoreProcessError):
                wait_for_process_exit(read_fd, 0.1)

        finally:
            os.close(read_fd)

    def test_no_real_configuration_written(self):
        self.exchange()

        self.assertEqual(
            list(self.target.iterdir()),
            [],
        )


if __name__ == "__main__":
    unittest.main()
