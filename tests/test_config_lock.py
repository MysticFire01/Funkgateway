"""Tests for exclusive configuration directory locking."""

import os
import stat
import subprocess
import sys
import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch

from funkgateway.config_lock import (
    ConfigLock,
    ConfigLockBusy,
    ConfigLockError,
    LOCK_FILENAME,
)


class ConfigLockTests(unittest.TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.root = Path(self.temp.name)

    def lock(self, root=None):
        instance = ConfigLock(
            self.root if root is None else root
        )

        self.addCleanup(instance.release)

        return instance

    def test_acquire_and_release(self):
        lock = self.lock()

        self.assertFalse(lock.acquired)

        lock.acquire()
        self.assertTrue(lock.acquired)

        lock.release()
        self.assertFalse(lock.acquired)

    def test_second_instance_rejected(self):
        first = self.lock()
        second = self.lock()

        first.acquire()

        with self.assertRaises(ConfigLockBusy):
            second.acquire()

        self.assertFalse(second.acquired)

    def test_available_after_release(self):
        first = self.lock()
        second = self.lock()

        first.acquire()
        first.release()

        second.acquire()

        self.assertTrue(second.acquired)

    def test_separate_configuration_directories(self):
        other = self.root / "other"
        other.mkdir(mode=0o700)

        first = self.lock()
        second = self.lock(other)

        first.acquire()
        second.acquire()

        self.assertTrue(first.acquired)
        self.assertTrue(second.acquired)

    def test_context_manager(self):
        lock = self.lock()

        with lock:
            self.assertTrue(lock.acquired)

        self.assertFalse(lock.acquired)

    def test_context_manager_exception(self):
        lock = self.lock()

        with self.assertRaises(ValueError):
            with lock:
                raise ValueError("simulated failure")

        self.assertFalse(lock.acquired)

        self.lock().acquire()

    def test_repeated_acquire(self):
        lock = self.lock()

        lock.acquire()
        original = lock._fd

        lock.acquire()

        self.assertEqual(lock._fd, original)

    def test_repeated_release(self):
        lock = self.lock()

        lock.acquire()
        lock.release()
        lock.release()

        self.assertFalse(lock.acquired)

    def test_private_permissions(self):
        lock = self.lock()
        lock.acquire()

        self.assertEqual(
            stat.S_IMODE(lock.path.stat().st_mode),
            0o600,
        )

    def test_lock_file_retained_after_release(self):
        lock = self.lock()

        lock.acquire()
        inode = lock.path.stat().st_ino

        lock.release()

        self.assertTrue(lock.path.is_file())
        self.assertEqual(
            lock.path.stat().st_ino, inode
        )

    def test_existing_unlocked_file_reused(self):
        path = self.root / LOCK_FILENAME
        path.write_bytes(b"old lock file")

        lock = self.lock()
        lock.acquire()

        self.assertTrue(lock.acquired)

    def test_lock_descriptor_not_inheritable(self):
        lock = self.lock()
        lock.acquire()

        self.assertFalse(
            os.get_inheritable(lock._fd)
        )

    def test_missing_directory_rejected(self):
        with self.assertRaises(ConfigLockError):
            self.lock(
                self.root / "missing"
            ).acquire()

    def test_relative_directory_rejected(self):
        with self.assertRaises(ConfigLockError):
            self.lock("relative/config").acquire()

    def test_parent_traversal_rejected(self):
        with self.assertRaises(ConfigLockError):
            self.lock(
                self.root / ".."
            ).acquire()

    def test_writable_by_others_rejected(self):
        self.root.chmod(0o777)

        try:
            with self.assertRaises(ConfigLockError):
                self.lock().acquire()
        finally:
            self.root.chmod(0o700)

    def test_symlink_directory_rejected(self):
        actual = self.root / "actual"
        actual.mkdir()

        link = self.root / "link"
        link.symlink_to(
            actual, target_is_directory=True
        )

        with self.assertRaises(ConfigLockError):
            self.lock(link).acquire()

    def test_symlink_lock_rejected(self):
        target = self.root / "original.txt"
        target.write_bytes(b"unchanged")

        path = self.root / LOCK_FILENAME
        path.symlink_to(target)

        with self.assertRaises(ConfigLockError):
            self.lock().acquire()

        self.assertEqual(
            target.read_bytes(), b"unchanged"
        )

    def test_hardlink_lock_rejected(self):
        target = self.root / "original.txt"
        target.write_bytes(b"unchanged")

        os.link(
            target,
            self.root / LOCK_FILENAME,
        )

        with self.assertRaises(ConfigLockError):
            self.lock().acquire()

    def test_fifo_lock_rejected(self):
        os.mkfifo(self.root / LOCK_FILENAME)

        with self.assertRaises(ConfigLockError):
            self.lock().acquire()

    def test_directory_as_lock_rejected(self):
        (self.root / LOCK_FILENAME).mkdir()

        with self.assertRaises(ConfigLockError):
            self.lock().acquire()

    def test_open_failure(self):
        lock = self.lock()

        with patch(
            "funkgateway.config_lock.os.open",
            side_effect=OSError("simulated failure"),
        ):
            with self.assertRaises(ConfigLockError):
                lock.acquire()

        self.assertFalse(lock.acquired)

    def test_real_subprocess_contention(self):
        self.lock().acquire()

        code = (
            "import sys; "
            "from funkgateway.config_lock import ConfigLock; "
            "ConfigLock(sys.argv[1]).acquire()"
        )

        result = subprocess.run(
            [
                sys.executable,
                "-c", code,
                str(self.root),
            ],
            capture_output=True,
            text=True,
            timeout=10,
        )

        self.assertNotEqual(result.returncode, 0)
        self.assertIn(
            "ConfigLockBusy", result.stderr
        )

    def test_lock_released_after_process_exit(self):
        code = (
            "import sys; "
            "from funkgateway.config_lock import ConfigLock; "
            "lock = ConfigLock(sys.argv[1]); "
            "lock.acquire()"
        )

        subprocess.run(
            [
                sys.executable,
                "-c", code,
                str(self.root),
            ],
            check=True,
            timeout=10,
        )

        lock = self.lock()
        lock.acquire()

        self.assertTrue(lock.acquired)

    def test_lock_released_after_abrupt_exit(self):
        code = (
            "import os, sys; "
            "from funkgateway.config_lock import ConfigLock; "
            "lock = ConfigLock(sys.argv[1]); "
            "lock.acquire(); "
            "os._exit(17)"
        )

        result = subprocess.run(
            [
                sys.executable,
                "-c", code,
                str(self.root),
            ],
            timeout=10,
        )

        self.assertEqual(result.returncode, 17)

        lock = self.lock()
        lock.acquire()

        self.assertTrue(lock.acquired)


if __name__ == "__main__":
    unittest.main()
