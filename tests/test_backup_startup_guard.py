"""Tests for the persistent restoration startup interlock."""

import os
import subprocess
import sys
import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch

from funkgateway.config_lock import ConfigLock

from funkgateway.backup_startup_guard import (
    GUARD_FILENAME,
    GUARD_CONTENT,
    StartupGuardError,
    startup_guard_active,
    activate_startup_guard,
    release_startup_guard,
)


class BackupStartupGuardTests(unittest.TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.root = Path(self.temp.name)
        self.root.chmod(0o700)

        self.marker = self.root / GUARD_FILENAME

        self.lock = ConfigLock(self.root)
        self.lock.acquire()

        self.addCleanup(self.lock.release)

    def activate(self):
        return activate_startup_guard(
            self.root,
            self.lock,
        )

    def release(self, confirmed=True):
        return release_startup_guard(
            self.root,
            self.lock,
            confirmed=confirmed,
        )

    def test_normal_start_without_marker(self):
        self.assertFalse(
            startup_guard_active(self.root)
        )

    def test_activation(self):
        self.assertEqual(
            self.activate(),
            "activated",
        )

        self.assertTrue(
            startup_guard_active(self.root)
        )

    def test_private_marker_permissions(self):
        self.activate()

        self.assertEqual(
            self.marker.stat().st_mode & 0o777,
            0o600,
        )

    def test_expected_marker_content(self):
        self.activate()

        self.assertEqual(
            self.marker.read_bytes(),
            GUARD_CONTENT,
        )

    def test_repeated_activation(self):
        self.activate()

        self.assertEqual(
            self.activate(),
            "already_active",
        )

    def test_activation_requires_lock(self):
        self.lock.release()

        with self.assertRaises(StartupGuardError):
            self.activate()

        self.assertFalse(self.marker.exists())

    def test_release_requires_lock(self):
        self.activate()
        self.lock.release()

        with self.assertRaises(StartupGuardError):
            self.release()

        self.assertTrue(self.marker.exists())

    def test_wrong_configuration_lock_rejected(self):
        other = self.root / "other"
        other.mkdir(mode=0o700)

        with ConfigLock(other) as wrong:
            with self.assertRaises(StartupGuardError):
                activate_startup_guard(
                    self.root,
                    wrong,
                )

    def test_explicit_confirmation_required(self):
        self.activate()

        with self.assertRaises(StartupGuardError):
            self.release(False)

        self.assertTrue(self.marker.exists())

    def test_numeric_confirmation_rejected(self):
        self.activate()

        with self.assertRaises(StartupGuardError):
            self.release(1)

        self.assertTrue(self.marker.exists())

    def test_confirmed_release(self):
        self.activate()

        self.assertEqual(
            self.release(),
            "released",
        )

        self.assertFalse(
            startup_guard_active(self.root)
        )

    def test_release_without_marker(self):
        self.assertEqual(
            self.release(),
            "inactive",
        )

    def test_active_journal_blocks_release(self):
        self.activate()

        with patch(
            "funkgateway.backup_startup_guard.read_journal",
            return_value={"state": "APPLYING"},
        ):
            with self.assertRaises(StartupGuardError):
                self.release()

        self.assertTrue(self.marker.exists())

    def test_empty_marker_still_blocks_normal_start(self):
        self.marker.touch(mode=0o600)

        self.assertTrue(
            startup_guard_active(self.root)
        )

        with self.assertRaises(StartupGuardError):
            self.release()

    def test_corrupted_marker_rejected(self):
        self.marker.write_bytes(b"invalid")
        self.marker.chmod(0o600)

        self.assertTrue(
            startup_guard_active(self.root)
        )

        with self.assertRaises(StartupGuardError):
            self.release()

    def test_symlink_never_releases_guard(self):
        target = self.root / "unrelated"
        target.write_bytes(b"unchanged")

        self.marker.symlink_to(target)

        self.assertTrue(
            startup_guard_active(self.root)
        )

        with self.assertRaises(StartupGuardError):
            self.release()

        self.assertEqual(
            target.read_bytes(),
            b"unchanged",
        )

    def test_directory_marker_blocks_normal_start(self):
        self.marker.mkdir(mode=0o700)

        self.assertTrue(
            startup_guard_active(self.root)
        )

        with self.assertRaises(StartupGuardError):
            self.release()

    def test_insecure_permissions_rejected(self):
        self.activate()
        self.marker.chmod(0o644)

        with self.assertRaises(StartupGuardError):
            self.release()

    def test_hardlinked_marker_rejected(self):
        self.activate()

        os.link(
            self.marker,
            self.root / "second-link",
        )

        with self.assertRaises(StartupGuardError):
            self.release()

    def test_failed_activation_keeps_marker(self):
        with patch(
            "funkgateway.backup_startup_guard.os.fsync",
            side_effect=OSError("test failure"),
        ):
            with self.assertRaises(StartupGuardError):
                self.activate()

        self.assertTrue(
            startup_guard_active(self.root)
        )

    def test_failed_release_reinstates_marker(self):
        self.activate()

        with patch(
            "funkgateway.backup_startup_guard._sync_directory",
            side_effect=[
                OSError("test failure"),
                None,
            ],
        ):
            with self.assertRaises(StartupGuardError):
                self.release()

        self.assertTrue(
            startup_guard_active(self.root)
        )

    def test_marker_survives_lock_release(self):
        self.activate()
        self.lock.release()

        self.assertTrue(
            startup_guard_active(self.root)
        )

    def test_marker_visible_in_another_process(self):
        self.activate()

        result = subprocess.run(
            [
                sys.executable,
                "-c",
                "import sys; "
                "from funkgateway.backup_startup_guard "
                "import startup_guard_active; "
                "assert startup_guard_active(sys.argv[1])",
                str(self.root),
            ],
            capture_output=True,
            timeout=10,
        )

        self.assertEqual(
            result.returncode,
            0,
            result.stderr,
        )

    def test_configuration_not_modified(self):
        config = self.root / "config.json"
        config.write_bytes(b'{"original":true}')

        self.activate()
        self.release()

        self.assertEqual(
            config.read_bytes(),
            b'{"original":true}',
        )


if __name__ == "__main__":
    unittest.main()
