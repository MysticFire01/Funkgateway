"""Tests for portable native Mumble settings."""

import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QSettings

from funkgateway.config_backup import (
    BackupError,
    create_backup,
    open_backup,
)

from funkgateway.backup_mumble_settings import (
    SETTING_TYPES,
    export_mumble_settings,
    read_mumble_settings,
)


class BackupMumbleSettingsTests(unittest.TestCase):

    PASSWORD = "FunkGateway-Test-2026!"

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.root = Path(self.temp.name)

        self.settings = QSettings(
            str(self.root / "source.ini"),
            QSettings.Format.IniFormat,
        )

        self.values = {
            "host": "test.invalid",
            "port": 64738,
            "nickname": "Teststation",
            "master_volume": 85,
            "radio_favorites_seeded_v1": True,
            "favorites": '[{"host": "example.invalid", "port": 64738}]',
            "user_volumes": '{"Test": 75}',
            "ptt_hotkey": "F10",
            "ptt_hotkey_scope": "local",
            "certificate_id": "test-certificate",
        }

        for key, value in self.values.items():
            self.settings.setValue(key, value)

        self.settings.sync()

    def test_all_supported_keys(self):
        self.assertEqual(len(SETTING_TYPES), 10)
        self.assertEqual(
            set(SETTING_TYPES), set(self.values)
        )

    def test_complete_roundtrip(self):
        payload = export_mumble_settings(self.settings)

        self.assertEqual(
            read_mumble_settings(payload),
            self.values,
        )

    def test_certificate_identity_preserved(self):
        payload = export_mumble_settings(self.settings)

        self.assertEqual(
            read_mumble_settings(payload)["certificate_id"],
            "test-certificate",
        )

    def test_favorites_preserved(self):
        payload = export_mumble_settings(self.settings)

        self.assertEqual(
            read_mumble_settings(payload)["favorites"],
            self.values["favorites"],
        )

    def test_user_volumes_preserved(self):
        payload = export_mumble_settings(self.settings)

        self.assertEqual(
            read_mumble_settings(payload)["user_volumes"],
            self.values["user_volumes"],
        )

    def test_source_file_unchanged(self):
        path = self.root / "source.ini"
        before = path.read_bytes()

        export_mumble_settings(self.settings)

        self.assertEqual(path.read_bytes(), before)

    def test_unknown_source_key_excluded(self):
        self.settings.setValue(
            "unrelated_key", "test value"
        )

        payload = export_mumble_settings(self.settings)

        self.assertNotIn(
            "unrelated_key",
            read_mumble_settings(payload),
        )

        self.assertTrue(
            self.settings.contains("unrelated_key")
        )

    def test_unknown_import_key_rejected(self):
        path = self.root / "invalid.ini"

        settings = QSettings(
            str(path),
            QSettings.Format.IniFormat,
        )

        settings.setValue("unrelated_key", "test")
        settings.sync()

        with self.assertRaises(BackupError):
            read_mumble_settings(path.read_bytes())

    def test_invalid_port(self):
        self.settings.setValue("port", 70000)

        with self.assertRaises(BackupError):
            export_mumble_settings(self.settings)

    def test_invalid_master_volume(self):
        self.settings.setValue("master_volume", 201)

        with self.assertRaises(BackupError):
            export_mumble_settings(self.settings)

    def test_invalid_favorites_json(self):
        self.settings.setValue("favorites", "invalid")

        with self.assertRaises(BackupError):
            export_mumble_settings(self.settings)

    def test_invalid_favorites_type(self):
        self.settings.setValue("favorites", "{}")

        with self.assertRaises(BackupError):
            export_mumble_settings(self.settings)

    def test_invalid_user_volumes(self):
        self.settings.setValue(
            "user_volumes", '{"Test": 201}'
        )

        with self.assertRaises(BackupError):
            export_mumble_settings(self.settings)

    def test_invalid_hotkey_scope(self):
        self.settings.setValue(
            "ptt_hotkey_scope", "invalid"
        )

        with self.assertRaises(BackupError):
            export_mumble_settings(self.settings)

    def test_unsafe_certificate_identity(self):
        self.settings.setValue(
            "certificate_id", "../outside"
        )

        with self.assertRaises(BackupError):
            export_mumble_settings(self.settings)

    def test_empty_settings(self):
        self.settings.clear()
        self.settings.sync()

        payload = export_mumble_settings(self.settings)

        self.assertEqual(
            read_mumble_settings(payload), {}
        )

    def test_oversized_export(self):
        with patch(
            "funkgateway.backup_mumble_settings.MAX_SETTINGS_SIZE",
            8,
        ):
            with self.assertRaises(BackupError):
                export_mumble_settings(self.settings)

    def test_oversized_import(self):
        with patch(
            "funkgateway.backup_mumble_settings.MAX_SETTINGS_SIZE",
            8,
        ):
            with self.assertRaises(BackupError):
                read_mumble_settings(b"x" * 100)

    def test_encrypted_archive_integration(self):
        config = self.root / "config"
        config.mkdir()

        (config / "config.json").write_bytes(b"{}")

        blob = create_backup(
            config,
            self.PASSWORD,
            "0.6.132",
            mumble_settings=self.settings,
        )

        manifest, files = open_backup(
            blob, self.PASSWORD
        )

        self.assertIn("native-mumble.ini", files)

        self.assertEqual(
            read_mumble_settings(
                files["native-mumble.ini"]
            ),
            self.values,
        )

        self.assertFalse(
            (config / "native-mumble.ini").exists()
        )

    def test_explicit_settings_replace_disk_snapshot(self):
        config = self.root / "config"
        config.mkdir()

        (config / "config.json").write_bytes(b"{}")

        stale = config / "native-mumble.ini"
        stale.write_bytes(b"old settings")

        blob = create_backup(
            config,
            self.PASSWORD,
            "0.6.132",
            mumble_settings=self.settings,
        )

        manifest, files = open_backup(
            blob, self.PASSWORD
        )

        self.assertEqual(
            read_mumble_settings(
                files["native-mumble.ini"]
            ),
            self.values,
        )

        self.assertEqual(
            stale.read_bytes(), b"old settings"
        )


if __name__ == "__main__":
    unittest.main()
