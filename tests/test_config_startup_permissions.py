"""Tests for safe configuration directory preparation."""

import stat
import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch

from funkgateway.config_permissions import (
    ConfigPermissionError,
    prepare_config_directory,
)

from funkgateway.config_lock import ConfigLock


class ConfigStartupPermissionTests(unittest.TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.home = Path(self.temp.name)
        self.default = (
            self.home / ".config" / "funkgateway-ui"
        )

        self.home_patch = patch(
            "funkgateway.config_permissions.Path.home",
            return_value=self.home,
        )

        self.home_patch.start()
        self.addCleanup(self.home_patch.stop)

    def mode(self, path):
        return stat.S_IMODE(path.stat().st_mode)

    def test_create_new_default_directory(self):
        prepare_config_directory(self.default)

        self.assertTrue(self.default.is_dir())
        self.assertEqual(
            self.mode(self.default), 0o700
        )

    def test_migrate_existing_default_directory(self):
        self.default.mkdir(parents=True)
        self.default.chmod(0o775)

        prepare_config_directory(self.default)

        self.assertEqual(
            self.mode(self.default), 0o700
        )

    def test_default_configuration_content_preserved(self):
        self.default.mkdir(parents=True)

        config = self.default / "config.json"
        config.write_bytes(b'{"test": true}')

        prepare_config_directory(self.default)

        self.assertEqual(
            config.read_bytes(),
            b'{"test": true}',
        )

    def test_existing_custom_private_directory(self):
        custom = self.home / "custom"
        custom.mkdir(mode=0o700)

        prepare_config_directory(custom, custom=True)

        self.assertEqual(
            self.mode(custom), 0o700
        )

    def test_insecure_custom_directory_not_modified(self):
        custom = self.home / "custom"
        custom.mkdir()
        custom.chmod(0o775)

        with self.assertRaises(ConfigPermissionError):
            prepare_config_directory(custom, custom=True)

        self.assertEqual(
            self.mode(custom), 0o775
        )

    def test_new_custom_directory_is_private(self):
        custom = self.home / "custom"

        prepare_config_directory(custom, custom=True)

        self.assertEqual(
            self.mode(custom), 0o700
        )

    def test_custom_path_cannot_use_default_migration(self):
        custom = self.home / "custom"
        custom.mkdir()
        custom.chmod(0o775)

        with self.assertRaises(ConfigPermissionError):
            prepare_config_directory(custom)

        self.assertEqual(
            self.mode(custom), 0o775
        )

    def test_symlink_rejected_without_target_modification(self):
        self.default.parent.mkdir()

        target = self.home / "other"
        target.mkdir()
        target.chmod(0o775)

        self.default.symlink_to(
            target,
            target_is_directory=True,
        )

        with self.assertRaises(ConfigPermissionError):
            prepare_config_directory(self.default)

        self.assertEqual(
            self.mode(target), 0o775
        )

    def test_relative_override_rejected(self):
        with self.assertRaises(ConfigPermissionError):
            prepare_config_directory(
                "relative/config",
                custom=True,
            )

    def test_new_directory_accepts_configuration_lock(self):
        prepare_config_directory(self.default)

        with ConfigLock(self.default) as lock:
            self.assertTrue(lock.acquired)


if __name__ == "__main__":
    unittest.main()
