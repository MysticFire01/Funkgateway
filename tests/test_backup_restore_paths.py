"""Tests for portable restoration path preparation."""

import json
import tempfile
import unittest

from pathlib import Path

from funkgateway.config_backup import (
    ASSET_REFERENCE_FILE,
    BackupError,
    include_portable_assets,
)

from funkgateway.backup_restore import (
    prepare_restore_files,
)


class BackupRestorePathTests(unittest.TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.root = Path(self.temp.name)

        self.old = self.root / "old-user"
        self.old.mkdir()

        self.target = self.root / "new-user" / "config"

        self.audio = self.old / "roger.wav"
        self.audio.write_bytes(b"test audio")

        self.banner = self.old / "banner.png"
        self.banner.write_bytes(b"test banner")

    def config_bytes(self, data):
        return json.dumps(data).encode("utf-8")

    def prepare(self, config, profiles=None):
        files = {
            "config.json": self.config_bytes(config),
        }

        for name, data in (profiles or {}).items():
            files["profiles/" + name + ".json"] = (
                self.config_bytes(data)
            )

        archived = include_portable_assets(files)

        restored, warnings = prepare_restore_files(
            archived, self.target
        )

        return archived, restored, warnings

    def test_audio_path_relocated(self):
        archived, restored, warnings = self.prepare({
            "roger_wav": str(self.audio),
        })

        config = json.loads(restored["config.json"])

        asset = next(
            name for name in restored
            if name.startswith("assets/")
        )

        self.assertEqual(
            config["roger_wav"],
            str(self.target / asset),
        )

        self.assertEqual(warnings, [])

    def test_banner_path_relocated(self):
        archived, restored, warnings = self.prepare({
            "banner_path": str(self.banner),
        })

        config = json.loads(restored["config.json"])

        path = Path(config["banner_path"])

        self.assertEqual(
            path.parent, self.target / "assets"
        )

        self.assertEqual(path.suffix, ".png")

    def test_profile_path_relocated(self):
        archived, restored, warnings = self.prepare(
            {},
            {
                "Gateway": {
                    "roger_wav": str(self.audio),
                },
            },
        )

        config = json.loads(
            restored["profiles/Gateway.json"]
        )

        self.assertEqual(
            Path(config["roger_wav"]).parent,
            self.target / "assets",
        )

    def test_shared_asset_paths(self):
        data = {"roger_wav": str(self.audio)}

        archived, restored, warnings = self.prepare(
            data, {"Gateway": data}
        )

        main = json.loads(restored["config.json"])

        profile = json.loads(
            restored["profiles/Gateway.json"]
        )

        self.assertEqual(
            main["roger_wav"],
            profile["roger_wav"],
        )

    def test_other_settings_preserved(self):
        archived, restored, warnings = self.prepare({
            "roger_wav": str(self.audio),
            "ptt_method": "Test",
            "com_port": "/dev/test",
            "target_sink": "test_sink",
            "ts_api_key": "artificial-test-key",
            "dtmf_totp_secret": "artificial-test-secret",
            "nested": {
                "example": [1, 2, 3],
            },
        })

        before = json.loads(archived["config.json"])
        after = json.loads(restored["config.json"])

        before.pop("roger_wav")
        after.pop("roger_wav")

        self.assertEqual(before, after)

    def test_unknown_reference_unchanged(self):
        archived, restored, warnings = self.prepare({
            "unknown_wav": str(self.audio),
            "mumble_slice": "/old/Murmur.ice",
        })

        self.assertEqual(
            archived["config.json"],
            restored["config.json"],
        )

    def test_missing_asset_warning_preserved(self):
        missing = str(self.old / "missing.wav")

        archived, restored, warnings = self.prepare({
            "roger_wav": missing,
        })

        config = json.loads(restored["config.json"])

        self.assertEqual(config["roger_wav"], missing)
        self.assertEqual(len(warnings), 1)
        self.assertEqual(warnings[0]["reason"], "missing")

    def test_metadata_not_restored(self):
        archived, restored, warnings = self.prepare({
            "roger_wav": str(self.audio),
        })

        self.assertIn(
            ASSET_REFERENCE_FILE, archived
        )

        self.assertNotIn(
            ASSET_REFERENCE_FILE, restored
        )

    def test_asset_content_preserved(self):
        archived, restored, warnings = self.prepare({
            "roger_wav": str(self.audio),
        })

        asset = next(
            name for name in restored
            if name.startswith("assets/")
        )

        self.assertEqual(
            restored[asset], b"test audio"
        )

    def test_original_archive_unchanged(self):
        archived = include_portable_assets({
            "config.json": self.config_bytes({
                "roger_wav": str(self.audio),
            }),
        })

        original = dict(archived)

        prepare_restore_files(
            archived, self.target
        )

        self.assertEqual(archived, original)

    def test_no_filesystem_writes(self):
        archived, restored, warnings = self.prepare({
            "roger_wav": str(self.audio),
            "banner_path": str(self.banner),
        })

        self.assertFalse(self.target.exists())
        self.assertEqual(
            self.audio.read_bytes(), b"test audio"
        )

    def test_legacy_archive(self):
        files = {
            "config.json": b"{}",
            "profiles/Gateway.json": b"{}",
        }

        restored, warnings = prepare_restore_files(
            files, self.target
        )

        self.assertEqual(restored, files)
        self.assertEqual(warnings, [])

    def test_relative_target_rejected(self):
        with self.assertRaises(BackupError):
            prepare_restore_files(
                {"config.json": b"{}"},
                "relative/config",
            )

    def test_parent_traversal_target_rejected(self):
        with self.assertRaises(BackupError):
            prepare_restore_files(
                {"config.json": b"{}"},
                self.target / ".." / "outside",
            )

    def test_invalid_asset_mapping_rejected(self):
        archived = include_portable_assets({
            "config.json": self.config_bytes({
                "roger_wav": str(self.audio),
            }),
        })

        metadata = json.loads(
            archived[ASSET_REFERENCE_FILE]
        )

        metadata["references"]["config.json"][
            "roger_wav"
        ] = "../outside.wav"

        archived[ASSET_REFERENCE_FILE] = (
            self.config_bytes(metadata)
        )

        with self.assertRaises(BackupError):
            prepare_restore_files(
                archived, self.target
            )

    def test_missing_asset_rejected(self):
        archived = include_portable_assets({
            "config.json": self.config_bytes({
                "roger_wav": str(self.audio),
            }),
        })

        asset = next(
            name for name in archived
            if name.startswith("assets/")
        )

        archived.pop(asset)

        with self.assertRaises(BackupError):
            prepare_restore_files(
                archived, self.target
            )

    def test_native_mumble_settings_preserved(self):
        files = {
            "config.json": b"{}",
            "native-mumble.ini": b"test settings",
        }

        restored, warnings = prepare_restore_files(
            files, self.target
        )

        self.assertEqual(
            restored["native-mumble.ini"],
            b"test settings",
        )

    def test_certificate_files_preserved(self):
        files = {
            "config.json": b"{}",
            "mumble_certificates/test.cert.pem": b"cert",
            "mumble_certificates/test.key.pem": b"key",
        }

        restored, warnings = prepare_restore_files(
            files, self.target
        )

        self.assertEqual(restored, files)


if __name__ == "__main__":
    unittest.main()
