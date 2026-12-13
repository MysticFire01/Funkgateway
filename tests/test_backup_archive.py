"""Security tests for the encrypted backup archive."""

import io
import json
import stat
import tempfile
import unittest
import warnings
import zipfile

from pathlib import Path

from funkgateway.backup_crypto import BackupCryptoError

from funkgateway.config_backup import (
    BackupError,
    build_manifest,
    create_backup,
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


class BackupArchiveTests(unittest.TestCase):

    PASSWORD = "FunkGateway-Test-2026!"

    def setUp(self):
        self.files = {
            "config.json": b'{"test": true}',
            "profiles/Gateway.json": b"{}",
            "rufzeichen.wav": test_wav_payload(),
        }

    def archive(self, manifest=None, extra=(),
                compression=zipfile.ZIP_STORED):

        if manifest is None:
            manifest = build_manifest(
                self.files, "0.6.132"
            )

        buffer = io.BytesIO()

        with zipfile.ZipFile(
            buffer, "w", compression=compression
        ) as archive:

            archive.writestr(
                "manifest.json", json.dumps(manifest)
            )

            for name, data in self.files.items():
                archive.writestr(name, data)

            for name, data in extra:
                archive.writestr(name, data)

        return buffer.getvalue()

    def test_archive_roundtrip(self):
        payload = pack_backup(
            self.files, "0.6.132"
        )

        manifest, files = unpack_backup(payload)

        self.assertEqual(files, self.files)
        self.assertEqual(manifest["file_count"], 3)
        self.assertEqual(
            manifest["application_version"], "0.6.132"
        )

    def test_encrypted_roundtrip(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)

            for name, data in self.files.items():
                path = root / name
                path.parent.mkdir(
                    parents=True, exist_ok=True
                )
                path.write_bytes(data)

            blob = create_backup(
                root, self.PASSWORD, "0.6.132",
                include_assets=False,
            )

            self.assertNotIn(b"config.json", blob)
            self.assertNotIn(b"manifest.json", blob)

            manifest, files = open_backup(
                blob, self.PASSWORD
            )

            self.assertEqual(files, self.files)

            self.assertEqual(
                {
                    p.relative_to(root).as_posix()
                    for p in root.rglob("*")
                    if p.is_file()
                },
                set(self.files),
            )

            with self.assertRaises(BackupCryptoError):
                open_backup(blob, "wrong-password")

    def test_invalid_archive(self):
        with self.assertRaises(BackupError):
            unpack_backup(b"invalid archive")

    def test_duplicate_member(self):
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)

            payload = self.archive(
                extra=[("config.json", b"{}")]
            )

        with self.assertRaises(BackupError):
            unpack_backup(payload)

    def test_path_traversal(self):
        payload = self.archive(
            extra=[("../outside.json", b"{}")]
        )

        with self.assertRaises(BackupError):
            unpack_backup(payload)

    def test_absolute_path(self):
        payload = self.archive(
            extra=[("/tmp/outside.json", b"{}")]
        )

        with self.assertRaises(BackupError):
            unpack_backup(payload)

    def test_symlink_member(self):
        info = zipfile.ZipInfo(
            "profiles/symlink.json"
        )
        info.create_system = 3
        info.external_attr = (
            stat.S_IFLNK | 0o777
        ) << 16

        payload = self.archive(
            extra=[(info, b"/etc/passwd")]
        )

        with self.assertRaises(BackupError):
            unpack_backup(payload)

    def test_directory_member(self):
        payload = self.archive(
            extra=[("profiles/extra/", b"")]
        )

        with self.assertRaises(BackupError):
            unpack_backup(payload)

    def test_unapproved_member(self):
        payload = self.archive(
            extra=[("gateway.log", b"log")]
        )

        with self.assertRaises(BackupError):
            unpack_backup(payload)

    def test_unlisted_member(self):
        payload = self.archive(
            extra=[("profiles/Extra.json", b"{}")]
        )

        with self.assertRaises(BackupError):
            unpack_backup(payload)

    def test_compressed_archive_rejected(self):
        payload = self.archive(
            compression=zipfile.ZIP_DEFLATED
        )

        with self.assertRaises(BackupError):
            unpack_backup(payload)

    def test_wrong_checksum(self):
        manifest = build_manifest(
            self.files, "0.6.132"
        )

        manifest["files"][0]["sha256"] = "0" * 64

        with self.assertRaises(BackupError):
            unpack_backup(self.archive(manifest))

    def test_wrong_file_size(self):
        manifest = build_manifest(
            self.files, "0.6.132"
        )

        manifest["files"][0]["size"] += 1

        with self.assertRaises(BackupError):
            unpack_backup(self.archive(manifest))

    def test_wrong_total_size(self):
        manifest = build_manifest(
            self.files, "0.6.132"
        )

        manifest["total_size"] += 1

        with self.assertRaises(BackupError):
            unpack_backup(self.archive(manifest))

    def test_wrong_file_count(self):
        manifest = build_manifest(
            self.files, "0.6.132"
        )

        manifest["file_count"] += 1

        with self.assertRaises(BackupError):
            unpack_backup(self.archive(manifest))

    def test_unknown_manifest_version(self):
        manifest = build_manifest(
            self.files, "0.6.132"
        )

        manifest["manifest_version"] = 999

        with self.assertRaises(BackupError):
            unpack_backup(self.archive(manifest))

    def test_missing_manifest(self):
        buffer = io.BytesIO()

        with zipfile.ZipFile(buffer, "w") as archive:
            for name, data in self.files.items():
                archive.writestr(name, data)

        with self.assertRaises(BackupError):
            unpack_backup(buffer.getvalue())

    def test_missing_configuration(self):
        manifest = build_manifest(
            self.files, "0.6.132"
        )

        self.files.pop("config.json")

        with self.assertRaises(BackupError):
            unpack_backup(self.archive(manifest))

    def test_invalid_configuration_rejected_on_pack(self):
        self.files["config.json"] = b"invalid"

        with self.assertRaises(BackupError):
            pack_backup(self.files, "0.6.132")

    def test_invalid_configuration_rejected_on_open(self):
        self.files["config.json"] = b"invalid"

        with self.assertRaises(BackupError):
            unpack_backup(self.archive())

    def test_invalid_profile_rejected_on_open(self):
        self.files["profiles/Gateway.json"] = b"[]"

        with self.assertRaises(BackupError):
            unpack_backup(self.archive())

    def test_duplicate_manifest_entry(self):
        manifest = build_manifest(
            self.files, "0.6.132"
        )

        manifest["files"][1] = dict(
            manifest["files"][0]
        )

        with self.assertRaises(BackupError):
            unpack_backup(self.archive(manifest))


if __name__ == "__main__":
    unittest.main()
