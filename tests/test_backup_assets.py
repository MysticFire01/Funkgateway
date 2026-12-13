"""Tests for portable configuration assets."""

import hashlib
import json
import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch

from funkgateway.backup_assets import (
    ASSET_FIELDS,
    collect_assets,
    is_asset_name,
)

from funkgateway.config_backup import BackupError


class BackupAssetTests(unittest.TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def write(self, name, data=b"test audio"):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def config(self, data):
        return json.dumps(data).encode("utf-8")

    def collect(self, data):
        return collect_assets({
            "config.json": self.config(data),
        })

    def test_supported_field_count(self):
        self.assertEqual(len(ASSET_FIELDS), 15)

    def test_collect_wav(self):
        path = self.write("roger.wav")

        assets, references, warnings = self.collect({
            "roger_wav": str(path),
        })

        name = references["config.json"]["roger_wav"]

        self.assertTrue(is_asset_name(name))
        self.assertEqual(assets[name], b"test audio")
        self.assertEqual(warnings, [])

    def test_collect_banner(self):
        path = self.write("banner.png", b"test image")

        assets, references, warnings = self.collect({
            "banner_path": str(path),
        })

        name = references["config.json"]["banner_path"]

        self.assertTrue(name.endswith(".png"))
        self.assertEqual(assets[name], b"test image")
        self.assertEqual(warnings, [])

    def test_all_supported_fields(self):
        audio = self.write("test.wav")
        image = self.write("test.png", b"image")

        config = {
            field: str(image if field == "banner_path" else audio)
            for field in ASSET_FIELDS
        }

        assets, references, warnings = self.collect(config)

        self.assertEqual(len(assets), 2)
        self.assertEqual(
            len(references["config.json"]), 15
        )
        self.assertEqual(warnings, [])

    def test_deduplicate_identical_content(self):
        first = self.write("one.wav")
        second = self.write("two.wav")

        assets, references, warnings = self.collect({
            "roger_wav": str(first),
            "voip_roger_wav": str(second),
        })

        mapping = references["config.json"]

        self.assertEqual(len(assets), 1)
        self.assertEqual(
            mapping["roger_wav"],
            mapping["voip_roger_wav"],
        )

    def test_same_filename_different_content(self):
        first = self.write("one/test.wav", b"first")
        second = self.write("two/test.wav", b"second")

        assets, references, warnings = self.collect({
            "roger_wav": str(first),
            "voip_roger_wav": str(second),
        })

        mapping = references["config.json"]

        self.assertEqual(len(assets), 2)
        self.assertNotEqual(
            mapping["roger_wav"],
            mapping["voip_roger_wav"],
        )

    def test_uppercase_extension(self):
        path = self.write("roger.WAV")

        assets, references, warnings = self.collect({
            "roger_wav": str(path),
        })

        self.assertEqual(len(assets), 1)
        self.assertTrue(
            next(iter(assets)).endswith(".wav")
        )

    def test_profile_references(self):
        path = self.write("roger.wav")

        files = {
            "config.json": self.config({}),
            "profiles/Gateway.json": self.config({
                "roger_wav": str(path),
            }),
        }

        assets, references, warnings = collect_assets(files)

        self.assertEqual(len(assets), 1)
        self.assertIn(
            "profiles/Gateway.json", references
        )

    def test_deduplicate_across_profiles(self):
        path = self.write("roger.wav")

        data = self.config({"roger_wav": str(path)})

        files = {
            "config.json": data,
            "profiles/One.json": data,
            "profiles/Two.json": data,
        }

        assets, references, warnings = collect_assets(files)

        self.assertEqual(len(assets), 1)
        self.assertEqual(len(references), 3)

    def test_missing_file_warning(self):
        assets, references, warnings = self.collect({
            "roger_wav": str(self.root / "missing.wav"),
        })

        self.assertEqual(assets, {})
        self.assertEqual(references, {})
        self.assertEqual(warnings[0]["reason"], "missing")

    def test_symlink_warning(self):
        target = self.write("original.wav")
        link = self.root / "link.wav"
        link.symlink_to(target)

        assets, references, warnings = self.collect({
            "roger_wav": str(link),
        })

        self.assertEqual(assets, {})
        self.assertEqual(warnings[0]["reason"], "symlink")

    def test_directory_warning(self):
        folder = self.root / "directory.wav"
        folder.mkdir()

        assets, references, warnings = self.collect({
            "roger_wav": str(folder),
        })

        self.assertEqual(assets, {})
        self.assertEqual(
            warnings[0]["reason"], "not_regular"
        )

    def test_relative_path_warning(self):
        assets, references, warnings = self.collect({
            "roger_wav": "relative.wav",
        })

        self.assertEqual(assets, {})
        self.assertEqual(
            warnings[0]["reason"], "relative_path"
        )

    def test_unsupported_extension(self):
        path = self.write("private.txt")

        assets, references, warnings = self.collect({
            "roger_wav": str(path),
        })

        self.assertEqual(assets, {})
        self.assertEqual(
            warnings[0]["reason"], "unsupported_type"
        )

    def test_unknown_fields_ignored(self):
        path = self.write("private.wav")

        assets, references, warnings = self.collect({
            "unknown_wav": str(path),
            "mumble_slice": str(path),
        })

        self.assertEqual(assets, {})
        self.assertEqual(references, {})
        self.assertEqual(warnings, [])

    def test_empty_fields_ignored(self):
        assets, references, warnings = self.collect({
            "roger_wav": "",
            "id_file": None,
        })

        self.assertEqual(assets, {})
        self.assertEqual(warnings, [])

    def test_invalid_reference_type(self):
        assets, references, warnings = self.collect({
            "roger_wav": 123,
        })

        self.assertEqual(assets, {})
        self.assertEqual(
            warnings[0]["reason"], "invalid_reference"
        )

    def test_content_address(self):
        path = self.write("roger.wav", b"content")

        assets, references, warnings = self.collect({
            "roger_wav": str(path),
        })

        expected = (
            "assets/"
            + hashlib.sha256(b"content").hexdigest()
            + ".wav"
        )

        self.assertEqual(set(assets), {expected})

    def test_total_size_limit(self):
        path = self.write("roger.wav", b"x" * 1000)

        with patch(
            "funkgateway.backup_assets.MAX_TOTAL_SIZE",
            512,
        ):
            with self.assertRaises(BackupError):
                self.collect({"roger_wav": str(path)})

    def test_file_count_limit(self):
        path = self.write("roger.wav")

        with patch(
            "funkgateway.backup_assets.MAX_FILE_COUNT",
            1,
        ):
            with self.assertRaises(BackupError):
                self.collect({"roger_wav": str(path)})

    def test_invalid_asset_names(self):
        for name in (
            "../test.wav",
            "assets/../../test.wav",
            "assets/test.wav",
            "/assets/test.wav",
            "assets/" + "a" * 64 + ".exe",
            "assets/nested/" + "a" * 64 + ".wav",
        ):
            with self.subTest(name=name):
                self.assertFalse(is_asset_name(name))

    def test_original_configuration_unchanged(self):
        path = self.write("roger.wav")

        files = {
            "config.json": self.config({
                "roger_wav": str(path),
            }),
        }

        original = dict(files)

        collect_assets(files)

        self.assertEqual(files, original)
        self.assertEqual(path.read_bytes(), b"test audio")

    def test_invalid_json_rejected(self):
        with self.assertRaises(BackupError):
            collect_assets({
                "config.json": b"invalid",
            })


if __name__ == "__main__":
    unittest.main()
