"""Tests for private configuration directory migration."""

import os
import stat
import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch

from funkgateway.config_permissions import (
    ConfigPermissionError,
    secure_config_directory,
)

from funkgateway.config_lock import ConfigLock


class ConfigPermissionTests(unittest.TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.root = Path(self.temp.name)
        self.target = self.root / "config"

        self.target.mkdir(mode=0o700)

    def mode(self, path=None):
        target = self.target if path is None else path
        return stat.S_IMODE(target.stat().st_mode)

    def test_existing_private_directory_unchanged(self):
        result = secure_config_directory(self.target)

        self.assertFalse(result["changed"])
        self.assertEqual(self.mode(), 0o700)

    def test_migrate_0775(self):
        self.target.chmod(0o775)

        result = secure_config_directory(self.target)

        self.assertTrue(result["changed"])
        self.assertEqual(result["previous_mode"], 0o775)
        self.assertEqual(result["current_mode"], 0o700)

    def test_migrate_0755(self):
        self.target.chmod(0o755)

        secure_config_directory(self.target)

        self.assertEqual(self.mode(), 0o700)

    def test_migrate_0777(self):
        self.target.chmod(0o777)

        secure_config_directory(self.target)

        self.assertEqual(self.mode(), 0o700)

    def test_migrate_0750(self):
        self.target.chmod(0o750)

        secure_config_directory(self.target)

        self.assertEqual(self.mode(), 0o700)

    def test_repeated_migration(self):
        self.target.chmod(0o775)

        first = secure_config_directory(self.target)
        second = secure_config_directory(self.target)

        self.assertTrue(first["changed"])
        self.assertFalse(second["changed"])

    def test_configuration_content_preserved(self):
        config = self.target / "config.json"
        config.write_bytes(b'{"example": true}')

        secure_config_directory(self.target)

        self.assertEqual(
            config.read_bytes(),
            b'{"example": true}',
        )

    def test_file_permissions_unchanged(self):
        config = self.target / "config.json"
        config.write_bytes(b"{}")
        config.chmod(0o640)

        secure_config_directory(self.target)

        self.assertEqual(
            self.mode(config), 0o640
        )

    def test_parent_permissions_unchanged(self):
        previous = self.mode(self.root)

        secure_config_directory(self.target)

        self.assertEqual(
            self.mode(self.root), previous
        )

    def test_subdirectory_permissions_unchanged(self):
        profiles = self.target / "profiles"
        profiles.mkdir()
        profiles.chmod(0o775)

        secure_config_directory(self.target)

        self.assertEqual(
            self.mode(profiles), 0o775
        )

    def test_missing_directory_rejected(self):
        with self.assertRaises(ConfigPermissionError):
            secure_config_directory(
                self.root / "missing"
            )

    def test_relative_path_rejected(self):
        with self.assertRaises(ConfigPermissionError):
            secure_config_directory("relative/config")

    def test_parent_traversal_rejected(self):
        with self.assertRaises(ConfigPermissionError):
            secure_config_directory(
                self.target / ".."
            )

    def test_root_directory_rejected(self):
        with self.assertRaises(ConfigPermissionError):
            secure_config_directory("/")

    def test_home_directory_rejected(self):
        with self.assertRaises(ConfigPermissionError):
            secure_config_directory(Path.home())

    def test_regular_file_rejected(self):
        path = self.root / "regular.txt"
        path.write_bytes(b"unchanged")

        with self.assertRaises(ConfigPermissionError):
            secure_config_directory(path)

        self.assertEqual(
            path.read_bytes(), b"unchanged"
        )

    def test_symlink_target_rejected(self):
        self.target.chmod(0o775)

        link = self.root / "link"
        link.symlink_to(
            self.target,
            target_is_directory=True,
        )

        with self.assertRaises(ConfigPermissionError):
            secure_config_directory(link)

        self.assertEqual(self.mode(), 0o775)

    def test_symlink_parent_rejected(self):
        parent = self.root / "parent"
        parent.mkdir()

        child = parent / "config"
        child.mkdir()
        child.chmod(0o775)

        link = self.root / "link"
        link.symlink_to(
            parent,
            target_is_directory=True,
        )

        with self.assertRaises(ConfigPermissionError):
            secure_config_directory(
                link / "config"
            )

        self.assertEqual(
            self.mode(child), 0o775
        )

    def test_foreign_owner_rejected(self):
        self.target.chmod(0o775)

        with patch(
            "funkgateway.config_permissions.os.getuid",
            return_value=os.getuid() + 1,
        ):
            with self.assertRaises(ConfigPermissionError):
                secure_config_directory(self.target)

        self.assertEqual(self.mode(), 0o775)

    def test_permission_change_failure(self):
        self.target.chmod(0o775)

        with patch(
            "funkgateway.config_permissions.os.fchmod",
            side_effect=PermissionError("test"),
        ):
            with self.assertRaises(ConfigPermissionError):
                secure_config_directory(self.target)

        self.assertEqual(self.mode(), 0o775)

    def test_lock_compatible_after_migration(self):
        self.target.chmod(0o775)

        secure_config_directory(self.target)

        with ConfigLock(self.target) as lock:
            self.assertTrue(lock.acquired)

    def test_migration_independent_of_umask(self):
        previous = os.umask(0o002)

        try:
            self.target.chmod(0o775)

            secure_config_directory(self.target)

            self.assertEqual(self.mode(), 0o700)

        finally:
            os.umask(previous)


if __name__ == "__main__":
    unittest.main()
