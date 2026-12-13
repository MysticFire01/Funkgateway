"""Integration tests for the real external restore helper."""

import os
import select
import subprocess
import sys
import tempfile
import unittest

from pathlib import Path
from types import MappingProxyType
from unittest.mock import patch

from funkgateway.backup_coordinator import (
    PreparedRestore,
)

from funkgateway.backup_restore_launcher import (
    launch_restore_process,
)

from funkgateway.backup_restore_helper import (
    _restore_executor,
)

from funkgateway.backup_restore_process import (
    RestoreProcessError,
    open_process_handle,
    wait_for_process_exit,
)

from funkgateway.backup_startup_guard import (
    startup_guard_active,
)

from funkgateway.config_lock import ConfigLock


ORIGINAL = b'{"original":true}'

RESTORED = (
    b'{"operating_mode":"pc",'
    b'"ptt_method":"Testmodus"}'
)


class BackupRestoreProductionTests(unittest.TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.root = Path(self.temp.name)
        self.root.chmod(0o700)

        self.config = self.root / "config.json"
        self.config.write_bytes(ORIGINAL)
        self.config.chmod(0o600)

        self.options = {
            "confirmed": True,
            "acknowledge_warnings": False,
            "restore_zello": False,
            "overwrite_zello": False,
            "automatic_cleanup": False,
            "retention_count": 3,
        }

        self.prepared = PreparedRestore(
            target=self.root,
            application_version="0.6.132",
            created_at="2026-12-12T12:00:00+00:00",
            file_count=1,
            total_size=len(RESTORED),
            warnings=(),
            has_mumble_settings=False,
            files=MappingProxyType({
                "config.json": RESTORED,
            }),
        )

    def assert_original_preserved(self):
        self.assertEqual(
            self.config.read_bytes(),
            ORIGINAL,
        )

        self.assertFalse(
            startup_guard_active(self.root)
        )

    def session(self):
        session = launch_restore_process(
            self.prepared,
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

    def test_real_executor_requires_startup_guard(self):
        with patch(
            "funkgateway.backup_coordinator."
            "execute_prepared_restore",
            return_value={
                "startup_review_required": True,
            },
        ) as execute:
            _restore_executor(
                self.prepared,
                **self.options,
            )

        execute.assert_called_once_with(
            self.prepared,
            require_startup_review=True,
            **self.options,
        )

    def test_guard_override_rejected(self):
        with patch(
            "funkgateway.backup_coordinator."
            "execute_prepared_restore"
        ) as execute:
            with self.assertRaises(
                RestoreProcessError
            ):
                _restore_executor(
                    self.prepared,
                    require_startup_review=False,
                    **self.options,
                )

        execute.assert_not_called()

    def test_unconfirmed_guard_result_rejected(self):
        with patch(
            "funkgateway.backup_coordinator."
            "execute_prepared_restore",
            return_value={},
        ):
            with self.assertRaises(
                RestoreProcessError
            ):
                _restore_executor(
                    self.prepared,
                    **self.options,
                )

    def test_ready_does_not_restore(self):
        session = self.session()

        self.assertEqual(
            session.state,
            "ready",
        )

        self.assert_original_preserved()

    def test_cancel_does_not_restore(self):
        session = self.session()

        self.assertEqual(
            session.cancel(),
            3,
        )

        self.assert_original_preserved()

    def test_disconnect_does_not_restore(self):
        session = self.session()
        session.disconnect()

        self.assertEqual(
            session.process.wait(timeout=10),
            1,
        )

        self.assert_original_preserved()

    def test_unconfirmed_request_starts_no_process(self):
        self.options["confirmed"] = False

        with patch(
            "funkgateway.backup_restore_launcher."
            "subprocess.Popen"
        ) as popen:
            with self.assertRaises(
                RestoreProcessError
            ):
                launch_restore_process(
                    self.prepared,
                    self.options,
                )

        popen.assert_not_called()

        self.assert_original_preserved()

    def run_real_parent(self, *, busy=False):
        parent_code = """
import sys

from pathlib import Path
from types import MappingProxyType

from funkgateway.backup_coordinator import PreparedRestore
from funkgateway.backup_restore_launcher import launch_restore_process

data = (
    b'{"operating_mode":"pc",'
    b'"ptt_method":"Testmodus"}'
)

prepared = PreparedRestore(
    target=Path(sys.argv[1]),
    application_version="0.6.132",
    created_at="2026-12-12T12:00:00+00:00",
    file_count=1,
    total_size=len(data),
    warnings=(),
    has_mumble_settings=False,
    files=MappingProxyType({
        "config.json": data,
    }),
)

options = {
    "confirmed": True,
    "acknowledge_warnings": False,
    "restore_zello": False,
    "overwrite_zello": False,
    "automatic_cleanup": False,
    "retention_count": 3,
}

session = launch_restore_process(prepared, options)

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
                str(self.root),
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
        )

        helper_pidfd = None
        blocker = None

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

            # Authorization alone is not enough.
            # The original parent must terminate first.
            self.assertFalse(
                wait_for_process_exit(
                    helper_pidfd,
                    0.1,
                )
            )

            self.assert_original_preserved()

            if busy:
                blocker = ConfigLock(self.root)
                blocker.acquire()

            parent.stdin.write("exit\n")
            parent.stdin.flush()

            self.assertEqual(
                parent.wait(timeout=10),
                0,
            )

            self.assertTrue(
                wait_for_process_exit(
                    helper_pidfd,
                    20,
                )
            )

            if busy:
                self.assert_original_preserved()

            else:
                self.assertEqual(
                    self.config.read_bytes(),
                    RESTORED,
                )

                self.assertTrue(
                    startup_guard_active(self.root)
                )

                snapshots = [
                    path
                    for path in self.root.iterdir()
                    if path.is_dir()
                    and (path / "config.json").is_file()
                ]

                self.assertTrue(
                    any(
                        (path / "config.json").read_bytes()
                        == ORIGINAL
                        for path in snapshots
                    )
                )

        finally:
            if parent.poll() is None:
                parent.kill()
                parent.wait(timeout=5)

            if helper_pidfd is not None:
                try:
                    wait_for_process_exit(
                        helper_pidfd,
                        20,
                    )

                finally:
                    os.close(helper_pidfd)

            if blocker is not None:
                blocker.release()

            parent.stdin.close()
            parent.stdout.close()

    def test_real_restore_after_parent_exit(self):
        self.run_real_parent()

    def test_busy_configuration_blocks_real_restore(self):
        self.run_real_parent(busy=True)


if __name__ == "__main__":
    unittest.main()
