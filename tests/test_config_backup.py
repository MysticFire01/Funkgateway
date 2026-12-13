"""Tests for safe configuration backup file collection."""

import hashlib
import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch

from funkgateway.config_backup import (
    BackupError,
    build_manifest,
    collect_config_files,
)


class ConfigBackupTests(unittest.TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.root = Path(self.temp.name)
        self.write("config.json", b'{"test": true}')

    def write(self, name, data):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def test_main_configuration(self):
        files = collect_config_files(self.root)

        self.assertEqual(
            files,
            {"config.json": b'{"test": true}'},
        )

    def test_native_mumble_settings(self):
        self.write("native-mumble.ini", b"test")

        self.assertIn(
            "native-mumble.ini",
            collect_config_files(self.root),
        )

    def test_profiles(self):
        self.write("profiles/Gateway.json", b"{}")

        self.assertIn(
            "profiles/Gateway.json",
            collect_config_files(self.root),
        )

    def test_certificate_pair(self):
        self.write(
            "mumble_certificates/test.cert.pem", b"cert"
        )
        self.write(
            "mumble_certificates/test.key.pem", b"key"
        )

        files = collect_config_files(self.root)

        self.assertIn(
            "mumble_certificates/test.cert.pem", files
        )
        self.assertIn(
            "mumble_certificates/test.key.pem", files
        )

    def test_callsign_recording(self):
        self.write("rufzeichen.wav", b"test audio")

        self.assertIn(
            "rufzeichen.wav",
            collect_config_files(self.root),
        )

    def test_unrelated_files_excluded(self):
        for name in (
            "gateway.log",
            "venv-repair.log",
            "rogerbeep.wav",
            "voip_roger.wav",
            "cw-id.wav",
            "dtmf.wav",
            "papagei-temp.wav",
            "config-before-restore.json",
            "totp/test.png",
            "profiles/notes.txt",
            "profiles/.hidden.json",
            "profiles/example.bak-old.json",
            "profiles/nested/example.json",
        ):
            self.write(name, b"excluded")

        self.assertEqual(
            set(collect_config_files(self.root)),
            {"config.json"},
        )

    def test_missing_main_configuration(self):
        (self.root / "config.json").unlink()

        with self.assertRaises(BackupError):
            collect_config_files(self.root)

    def test_invalid_main_configuration(self):
        self.write("config.json", b"invalid")

        with self.assertRaises(BackupError):
            collect_config_files(self.root)

    def test_invalid_profile(self):
        self.write("profiles/test.json", b"[]")

        with self.assertRaises(BackupError):
            collect_config_files(self.root)

    def test_symlink_file_rejected(self):
        target = self.write("outside.txt", b"private")

        (self.root / "native-mumble.ini").symlink_to(
            target
        )

        with self.assertRaises(BackupError):
            collect_config_files(self.root)

    def test_symlink_directory_rejected(self):
        target = self.root / "outside"
        target.mkdir()

        (self.root / "profiles").symlink_to(
            target, target_is_directory=True
        )

        with self.assertRaises(BackupError):
            collect_config_files(self.root)

    def test_symlink_profile_rejected(self):
        target = self.write("outside.json", b"{}")
        folder = self.root / "profiles"
        folder.mkdir()

        (folder / "test.json").symlink_to(target)

        with self.assertRaises(BackupError):
            collect_config_files(self.root)

    def test_directory_as_file_rejected(self):
        (self.root / "native-mumble.ini").mkdir()

        with self.assertRaises(BackupError):
            collect_config_files(self.root)

    def test_file_size_limit(self):
        self.write("rufzeichen.wav", b"x" * 100)

        with patch(
            "funkgateway.config_backup.MAX_FILE_SIZE", 64
        ):
            with self.assertRaises(BackupError):
                collect_config_files(self.root)

    def test_total_size_limit(self):
        self.write("rufzeichen.wav", b"x" * 100)

        with patch(
            "funkgateway.config_backup.MAX_TOTAL_SIZE", 64
        ):
            with self.assertRaises(BackupError):
                collect_config_files(self.root)

    def test_file_count_limit(self):
        self.write("profiles/test.json", b"{}")

        with patch(
            "funkgateway.config_backup.MAX_FILE_COUNT", 1
        ):
            with self.assertRaises(BackupError):
                collect_config_files(self.root)

    def test_manifest(self):
        files = collect_config_files(self.root)
        manifest = build_manifest(files, "0.6.132")

        data = files["config.json"]

        self.assertEqual(manifest["format"], "FunkGateway")
        self.assertEqual(manifest["manifest_version"], 1)
        self.assertEqual(manifest["application_version"], "0.6.132")
        self.assertEqual(manifest["file_count"], 1)
        self.assertEqual(manifest["total_size"], len(data))

        self.assertEqual(
            manifest["files"][0],
            {
                "path": "config.json",
                "size": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
            },
        )

    def test_manifest_unsafe_paths_rejected(self):
        for name in (
            "../config.json",
            "/etc/passwd",
            "profiles/../../config.json",
            "profiles//test.json",
            "profiles/./test.json",
            "profiles" + chr(92) + "test.json",
        ):
            with self.subTest(name=name):
                with self.assertRaises(BackupError):
                    build_manifest(
                        {
                            "config.json": b"{}",
                            name: b"test",
                        },
                        "0.6.132",
                    )

    def test_manifest_unapproved_file_rejected(self):
        with self.assertRaises(BackupError):
            build_manifest(
                {
                    "config.json": b"{}",
                    "gateway.log": b"log",
                },
                "0.6.132",
            )

    def test_manifest_missing_config_rejected(self):
        with self.assertRaises(BackupError):
            build_manifest({}, "0.6.132")


if __name__ == "__main__":
    unittest.main()
