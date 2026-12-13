"""Real subprocess tests for the restore launcher."""

import os
import select
import subprocess
import sys
import tempfile
import unittest

from pathlib import Path
from types import MappingProxyType
from unittest.mock import patch

from funkgateway.backup_coordinator import PreparedRestore

from funkgateway.backup_restore_launcher import (
    launch_restore_probe,
)

from funkgateway.backup_restore_process import (
    RestoreProcessError,
    open_process_handle,
    wait_for_process_exit,
)


class BackupRestoreLauncherTests(unittest.TestCase):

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

    def prepared(self, data=b'{"probe":true}'):
        return PreparedRestore(
            target=self.target,
            application_version="test",
            created_at="2026-12-12T12:00:00+00:00",
            file_count=1,
            total_size=len(data),
            warnings=(),
            has_mumble_settings=False,
            files=MappingProxyType({
                "config.json": data,
            }),
        )

    def session(self):
        session = launch_restore_probe(
            self.prepared(),
            self.options,
        )

        self.addCleanup(
            self.cleanup_session,
            session,
        )

        return session

    def cleanup_session(self, session):
        if session.state == "ready":
            session.disconnect()

        if session.process.poll() is None:
            try:
                session.process.wait(timeout=5)

            except subprocess.TimeoutExpired:
                session.process.kill()
                session.process.wait(timeout=5)

    def test_real_helper_starts_and_is_ready(self):
        session = self.session()

        self.assertEqual(session.state, "ready")
        self.assertIsNone(session.process.poll())

    def test_explicit_cancellation(self):
        session = self.session()

        self.assertEqual(session.cancel(), 3)
        self.assertEqual(session.state, "cancelled")

        self.assertEqual(
            list(self.target.iterdir()), []
        )

    def test_disconnect_without_authorization(self):
        session = self.session()
        session.disconnect()

        self.assertEqual(
            session.process.wait(timeout=10),
            1,
        )

        self.assertEqual(
            list(self.target.iterdir()), []
        )

    def test_authorization_after_cancel_rejected(self):
        session = self.session()
        session.cancel()

        with self.assertRaises(RestoreProcessError):
            session.authorize()

    def test_duplicate_cancel_rejected(self):
        session = self.session()
        session.cancel()

        with self.assertRaises(RestoreProcessError):
            session.cancel()

    def test_invalid_configuration_rejected(self):
        with self.assertRaises(RestoreProcessError):
            launch_restore_probe(
                self.prepared(b"invalid JSON"),
                self.options,
            )

        self.assertEqual(
            list(self.target.iterdir()), []
        )

    def test_unconfirmed_request_rejected(self):
        self.options["confirmed"] = False

        with self.assertRaises(RestoreProcessError):
            launch_restore_probe(
                self.prepared(),
                self.options,
            )

    def test_unconfirmed_request_never_starts_process(self):
        self.options["confirmed"] = False

        with patch(
            "funkgateway.backup_restore_launcher.subprocess.Popen"
        ) as popen:
            with self.assertRaises(RestoreProcessError):
                launch_restore_probe(
                    self.prepared(),
                    self.options,
                )

            popen.assert_not_called()

    def test_helper_without_probe_mode_rejected(self):
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "funkgateway.backup_restore_helper",
            ],
            capture_output=True,
            timeout=10,
        )

        self.assertEqual(result.returncode, 1)

    def test_private_data_not_in_command_line(self):
        session = self.session()

        arguments = Path(
            f"/proc/{session.process.pid}/cmdline"
        ).read_bytes()

        self.assertNotIn(
            b'{"probe":true}',
            arguments,
        )

        self.assertIn(b"--probe", arguments)

    def test_authorized_helper_waits_for_real_parent_exit(self):
        parent_code = """
import sys
from pathlib import Path
from types import MappingProxyType
from funkgateway.backup_coordinator import PreparedRestore
from funkgateway.backup_restore_launcher import launch_restore_probe

prepared = PreparedRestore(
    target=Path(sys.argv[1]),
    application_version="test",
    created_at="2026-12-12T12:00:00+00:00",
    file_count=1,
    total_size=2,
    warnings=(),
    has_mumble_settings=False,
    files=MappingProxyType({"config.json": b"{}"}),
)

options = {
    "confirmed": True,
    "acknowledge_warnings": False,
    "restore_zello": False,
    "overwrite_zello": False,
    "automatic_cleanup": False,
    "retention_count": 3,
}

session = launch_restore_probe(prepared, options)
session.authorize()

print(session.process.pid, flush=True)

sys.stdin.readline()

assert session.process.poll() is None
"""

        parent = subprocess.Popen(
            [
                sys.executable,
                "-c",
                parent_code,
                str(self.target),
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
        )

        helper_pidfd = None

        try:
            readable, _, _ = select.select(
                [parent.stdout],
                [],
                [],
                20,
            )

            self.assertTrue(readable)

            helper_pid = int(
                parent.stdout.readline().strip()
            )

            helper_pidfd = open_process_handle(
                helper_pid
            )

            self.assertFalse(
                wait_for_process_exit(
                    helper_pidfd,
                    0.1,
                )
            )

            parent.stdin.write("exit\n")
            parent.stdin.flush()

            self.assertEqual(
                parent.wait(timeout=10),
                0,
            )

            self.assertTrue(
                wait_for_process_exit(
                    helper_pidfd,
                    10,
                )
            )

            self.assertEqual(
                list(self.target.iterdir()),
                [],
            )

        finally:
            if parent.poll() is None:
                parent.kill()
                parent.wait(timeout=5)

            parent.stdin.close()
            parent.stdout.close()

            if helper_pidfd is not None:
                os.close(helper_pidfd)


if __name__ == "__main__":
    unittest.main()
