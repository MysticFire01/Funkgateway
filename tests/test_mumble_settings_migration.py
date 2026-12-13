"""Tests for migration of native Mumble settings."""

import json
import os
import stat
import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QSettings

from funkgateway.backup_mumble_settings import (
    MUMBLE_SETTINGS_FILE,
    migrate_mumble_settings,
    read_mumble_settings,
)

from funkgateway.config_backup import BackupError
from funkgateway.config_lock import ConfigLock


class MumbleSettingsMigrationTests(unittest.TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        base = Path(self.temp.name)

        self.root = base / "configuration"
        self.root.mkdir(mode=0o700)

        self.legacy_path = base / "legacy.ini"

        self.legacy = QSettings(
            str(self.legacy_path),
            QSettings.Format.IniFormat,
        )

        self.values = {
            "host": "mumble.example.invalid",
            "port": 64738,
            "nickname": "MigrationTest",
            "master_volume": 85,
            "radio_favorites_seeded_v1": True,
            "favorites": json.dumps([
                {
                    "host": "test.example.invalid",
                    "port": 64738,
                    "name": "Test",
                },
            ]),
            "user_volumes": json.dumps({
                "TestUser": 75,
            }),
            "ptt_hotkey": "F10",
            "ptt_hotkey_scope": "local",
            "certificate_id": "test-certificate",
        }

        for key, value in self.values.items():
            self.legacy.setValue(key, value)

        self.legacy.sync()

        self.destination = (
            self.root / MUMBLE_SETTINGS_FILE
        )

    def migrate(self, **kwargs):
        with ConfigLock(self.root):
            return migrate_mumble_settings(
                self.root,
                self.legacy,
                **kwargs,
            )

    def test_all_supported_values_migrated(self):
        self.assertEqual(
            self.migrate(),
            "migrated",
        )

        self.assertEqual(
            read_mumble_settings(
                self.destination.read_bytes()
            ),
            self.values,
        )

    def test_legacy_file_unchanged(self):
        before = self.legacy_path.read_bytes()

        self.migrate()

        self.assertEqual(
            self.legacy_path.read_bytes(),
            before,
        )

    def test_existing_settings_not_overwritten(self):
        self.destination.write_bytes(
            b"[General]\nhost=restored.example.invalid\n"
        )

        before = self.destination.read_bytes()

        self.assertEqual(
            self.migrate(),
            "existing",
        )

        self.assertEqual(
            self.destination.read_bytes(),
            before,
        )

    def test_repeated_migration_preserves_local_settings(self):
        self.migrate()

        before = self.destination.read_bytes()

        self.legacy.setValue(
            "host", "changed.example.invalid"
        )
        self.legacy.sync()

        self.assertEqual(
            self.migrate(),
            "existing",
        )

        self.assertEqual(
            self.destination.read_bytes(),
            before,
        )

    def test_custom_configuration_not_migrated(self):
        self.assertEqual(
            self.migrate(custom=True),
            "custom",
        )

        self.assertFalse(
            self.destination.exists()
        )

    def test_private_file_permissions(self):
        self.migrate()

        self.assertEqual(
            stat.S_IMODE(
                self.destination.stat().st_mode
            ),
            0o600,
        )

    def test_empty_legacy_settings(self):
        self.legacy.clear()
        self.legacy.sync()

        self.assertEqual(
            self.migrate(),
            "migrated",
        )

        self.assertTrue(
            self.destination.is_file()
        )

        self.assertEqual(
            read_mumble_settings(
                self.destination.read_bytes()
            ),
            {},
        )

    def test_symlink_rejected(self):
        self.destination.symlink_to(
            self.legacy_path
        )

        before = self.legacy_path.read_bytes()

        with self.assertRaises(BackupError):
            self.migrate()

        self.assertEqual(
            self.legacy_path.read_bytes(),
            before,
        )

    def test_hardlink_rejected(self):
        os.link(
            self.legacy_path,
            self.destination,
        )

        with self.assertRaises(BackupError):
            self.migrate()

    def test_directory_rejected(self):
        self.destination.mkdir()

        with self.assertRaises(BackupError):
            self.migrate()

    def test_invalid_legacy_values_rejected(self):
        self.legacy.setValue("port", 99999)
        self.legacy.sync()

        with self.assertRaises(BackupError):
            self.migrate()

        self.assertFalse(
            self.destination.exists()
        )

    def test_unknown_legacy_values_not_imported(self):
        self.legacy.setValue(
            "unrelated_setting",
            "test",
        )
        self.legacy.sync()

        self.migrate()

        values = read_mumble_settings(
            self.destination.read_bytes()
        )

        self.assertEqual(values, self.values)

    def test_failed_publication_preserves_legacy(self):
        before = self.legacy_path.read_bytes()

        with patch(
            "funkgateway.backup_mumble_settings.os.link",
            side_effect=OSError("test failure"),
        ):
            with self.assertRaises(BackupError):
                self.migrate()

        self.assertFalse(
            self.destination.exists()
        )

        self.assertEqual(
            self.legacy_path.read_bytes(),
            before,
        )

        self.assertEqual(
            list(self.root.glob(
                ".fgmumble-migration-*"
            )),
            [],
        )


if __name__ == "__main__":
    unittest.main()
