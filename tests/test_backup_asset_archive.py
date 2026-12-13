"""Tests for encrypted portable asset integration."""

import hashlib
import io
import json
import tempfile
import unittest
import zipfile

from pathlib import Path

from funkgateway.config_backup import (
    ASSET_REFERENCE_FILE,
    BackupError,
    build_manifest,
    create_backup,
    include_portable_assets,
    open_backup,
    pack_backup,
    unpack_backup,
)




def test_wav_payload():
    """Generate a valid small PCM WAV fixture."""
    import wave

    buffer = io.BytesIO()

    with wave.open(buffer, "wb") as stream:
        stream.setnchannels(1)
        stream.setsampwidth(2)
        stream.setframerate(16000)
        stream.writeframes(b"\x00\x00" * 160)

    return buffer.getvalue()


class BackupAssetArchiveTests(unittest.TestCase):

    PASSWORD = "FunkGateway-Test-2026!"

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.root = Path(self.temp.name)
        self.audio = self.root / "roger.wav"
        self.audio.write_bytes(test_wav_payload())

        self.config = {
            "config.json": json.dumps({
                "roger_wav": str(self.audio),
            }).encode("utf-8")
        }

        self.files = include_portable_assets(
            self.config
        )

        self.asset = next(
            name for name in self.files
            if name.startswith("assets/")
        )

    def metadata(self):
        return json.loads(
            self.files[ASSET_REFERENCE_FILE]
        )

    def set_metadata(self, data):
        self.files[ASSET_REFERENCE_FILE] = (
            json.dumps(data).encode("utf-8")
        )

    def unchecked_archive(self):
        manifest = build_manifest(
            self.files, "0.6.132"
        )

        buffer = io.BytesIO()

        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr(
                "manifest.json", json.dumps(manifest)
            )

            for name, data in self.files.items():
                archive.writestr(name, data)

        return buffer.getvalue()

    def test_asset_archive_roundtrip(self):
        payload = pack_backup(
            self.files, "0.6.132"
        )

        manifest, files = unpack_backup(payload)

        self.assertEqual(files, self.files)
        self.assertEqual(manifest["file_count"], 3)

    def test_original_config_unchanged(self):
        self.assertEqual(
            self.files["config.json"],
            self.config["config.json"],
        )

    def test_metadata_reference(self):
        data = self.metadata()

        self.assertEqual(
            data["references"]["config.json"]["roger_wav"],
            self.asset,
        )

    def test_encrypted_backup_with_assets(self):
        (self.root / "config.json").write_bytes(
            self.config["config.json"]
        )

        blob = create_backup(
            self.root, self.PASSWORD, "0.6.132"
        )

        manifest, files = open_backup(
            blob, self.PASSWORD
        )

        self.assertEqual(files, self.files)
        self.assertNotIn(self.audio.read_bytes(), blob)

    def test_missing_asset_rejected(self):
        self.files.pop(self.asset)

        with self.assertRaises(BackupError):
            pack_backup(self.files, "0.6.132")

    def test_missing_asset_rejected_on_open(self):
        self.files.pop(self.asset)

        with self.assertRaises(BackupError):
            unpack_backup(self.unchecked_archive())

    def test_missing_metadata_rejected(self):
        self.files.pop(ASSET_REFERENCE_FILE)

        with self.assertRaises(BackupError):
            pack_backup(self.files, "0.6.132")

    def test_unknown_metadata_version(self):
        data = self.metadata()
        data["version"] = 999
        self.set_metadata(data)

        with self.assertRaises(BackupError):
            unpack_backup(self.unchecked_archive())

    def test_unknown_config_reference(self):
        data = self.metadata()

        data["references"]["profiles/Unknown.json"] = (
            data["references"].pop("config.json")
        )

        self.set_metadata(data)

        with self.assertRaises(BackupError):
            pack_backup(self.files, "0.6.132")

    def test_unknown_field_rejected(self):
        data = self.metadata()

        data["references"]["config.json"] = {
            "unknown_wav": self.asset,
        }

        self.set_metadata(data)

        with self.assertRaises(BackupError):
            unpack_backup(self.unchecked_archive())

    def test_traversal_reference_rejected(self):
        data = self.metadata()

        data["references"]["config.json"]["roger_wav"] = (
            "../outside.wav"
        )

        self.set_metadata(data)

        with self.assertRaises(BackupError):
            pack_backup(self.files, "0.6.132")

    def test_wrong_asset_type(self):
        data = self.metadata()

        self.files["config.json"] = json.dumps({
            "banner_path": str(self.audio)
        }).encode("utf-8")

        data["references"]["config.json"] = {
            "banner_path": self.asset,
        }

        self.set_metadata(data)

        with self.assertRaises(BackupError):
            pack_backup(self.files, "0.6.132")

    def test_content_address_mismatch(self):
        self.files[self.asset] = b"changed content"

        with self.assertRaises(BackupError):
            unpack_backup(self.unchecked_archive())

    def test_unreferenced_asset_rejected(self):
        data = b"unreferenced audio"

        name = (
            "assets/"
            + hashlib.sha256(data).hexdigest()
            + ".wav"
        )

        self.files[name] = data

        with self.assertRaises(BackupError):
            pack_backup(self.files, "0.6.132")

    def test_missing_file_warning_preserved(self):
        files = include_portable_assets({
            "config.json": json.dumps({
                "roger_wav": str(
                    self.root / "missing.wav"
                )
            }).encode("utf-8"),
        })

        payload = pack_backup(files, "0.6.132")
        manifest, restored = unpack_backup(payload)

        data = json.loads(
            restored[ASSET_REFERENCE_FILE]
        )

        self.assertEqual(
            data["warnings"][0]["reason"],
            "missing",
        )

    def test_conflicting_warning_rejected(self):
        data = self.metadata()

        data["warnings"].append({
            "config": "config.json",
            "field": "roger_wav",
            "reason": "missing",
        })

        self.set_metadata(data)

        with self.assertRaises(BackupError):
            pack_backup(self.files, "0.6.132")

    def test_duplicate_warning_rejected(self):
        files = include_portable_assets({
            "config.json": json.dumps({
                "roger_wav": str(
                    self.root / "missing.wav"
                )
            }).encode("utf-8"),
        })

        data = json.loads(
            files[ASSET_REFERENCE_FILE]
        )

        data["warnings"].append(
            dict(data["warnings"][0])
        )

        files[ASSET_REFERENCE_FILE] = (
            json.dumps(data).encode("utf-8")
        )

        with self.assertRaises(BackupError):
            pack_backup(files, "0.6.132")

    def test_legacy_archive_without_assets(self):
        payload = pack_backup(
            {"config.json": b"{}"}, "0.6.132"
        )

        manifest, files = unpack_backup(payload)

        self.assertEqual(
            files, {"config.json": b"{}"}
        )

    def test_double_asset_integration_rejected(self):
        with self.assertRaises(BackupError):
            include_portable_assets(self.files)

    def test_profiles_share_assets(self):
        files = dict(self.config)

        files["profiles/Gateway.json"] = (
            self.config["config.json"]
        )

        combined = include_portable_assets(files)

        payload = pack_backup(
            combined, "0.6.132"
        )

        manifest, restored = unpack_backup(payload)

        self.assertEqual(
            len([
                name for name in restored
                if name.startswith("assets/")
            ]),
            1,
        )

        data = json.loads(
            restored[ASSET_REFERENCE_FILE]
        )

        self.assertEqual(len(data["references"]), 2)


if __name__ == "__main__":
    unittest.main()
