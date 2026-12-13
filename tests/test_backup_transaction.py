"""Tests for controlled restore and automatic rollback."""

import hashlib
import stat
import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch

from funkgateway.backup_transaction import (
    RestoreTransactionError,
    restore_transaction,
    _atomic_replace,
)

from funkgateway.config_backup import BackupError


class BackupTransactionTests(unittest.TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.root = Path(self.temp.name)

        self.config = self.root / "config.json"
        self.config.write_bytes(b'{"old": true}')

        self.files = {
            "config.json": b'{"new": true}',
            "profiles/Gateway.json": b"{}",
        }

    def restore(self, files=None):
        return restore_transaction(
            self.files if files is None else files,
            self.root,
            confirmed=True,
        )

    def test_confirmation_required(self):
        with self.assertRaises(RestoreTransactionError):
            restore_transaction(self.files, self.root)

        self.assertEqual(
            self.config.read_bytes(), b'{"old": true}'
        )

    def test_successful_restore(self):
        result = self.restore()

        self.assertEqual(
            self.config.read_bytes(), b'{"new": true}'
        )

        self.assertEqual(
            (self.root / "profiles/Gateway.json").read_bytes(),
            b"{}",
        )

        self.assertEqual(result["restored_files"], 2)

    def test_result_counts(self):
        result = self.restore()

        self.assertEqual(result["replaced_files"], 1)
        self.assertEqual(result["new_files"], 1)

    def test_previous_configuration_preserved(self):
        result = self.restore()

        previous = (
            result["rollback_directory"] / "config.json"
        )

        self.assertEqual(
            previous.read_bytes(), b'{"old": true}'
        )

    def test_private_rollback_directory(self):
        result = self.restore()

        directory = result["rollback_directory"]

        self.assertEqual(
            stat.S_IMODE(directory.stat().st_mode),
            0o700,
        )

        self.assertEqual(
            stat.S_IMODE(
                (directory / "config.json").stat().st_mode
            ),
            0o600,
        )

    def test_restored_files_are_private(self):
        self.restore()

        for name in self.files:
            self.assertEqual(
                stat.S_IMODE(
                    (self.root / name).stat().st_mode
                ),
                0o600,
            )

    def test_unrelated_files_preserved(self):
        log = self.root / "gateway.log"
        log.write_bytes(b"existing log")

        folder = self.root / "profiles"
        folder.mkdir()

        extra = folder / "Extra.json"
        extra.write_bytes(b'{"existing": true}')

        self.restore()

        self.assertEqual(log.read_bytes(), b"existing log")
        self.assertEqual(
            extra.read_bytes(), b'{"existing": true}'
        )

    def test_existing_profile_snapshot(self):
        folder = self.root / "profiles"
        folder.mkdir()

        profile = folder / "Gateway.json"
        profile.write_bytes(b'{"previous": true}')

        result = self.restore()

        snapshot = (
            result["rollback_directory"]
            / "profiles/Gateway.json"
        )

        self.assertEqual(
            snapshot.read_bytes(), b'{"previous": true}'
        )

    def test_new_target_configuration(self):
        self.config.unlink()

        result = self.restore()

        self.assertEqual(result["new_files"], 2)
        self.assertTrue(self.config.is_file())

    def test_valid_asset_restoration(self):
        data = b"artificial audio"
        name = "assets/" + hashlib.sha256(data).hexdigest() + ".wav"

        files = {
            "config.json": b"{}",
            name: data,
        }

        self.restore(files)

        self.assertEqual(
            (self.root / name).read_bytes(), data
        )

    def test_invalid_asset_hash_rejected(self):
        files = {
            "config.json": b"{}",
            "assets/" + "a" * 64 + ".wav": b"invalid",
        }

        with self.assertRaises(BackupError):
            self.restore(files)

        self.assertEqual(
            self.config.read_bytes(), b'{"old": true}'
        )

    def test_invalid_json_rejected(self):
        with self.assertRaises(BackupError):
            self.restore({"config.json": b"invalid"})

        self.assertEqual(
            self.config.read_bytes(), b'{"old": true}'
        )

    def test_archive_metadata_rejected(self):
        files = {
            "config.json": b"{}",
            "asset-references.json": b"{}",
        }

        with self.assertRaises(RestoreTransactionError):
            self.restore(files)

    def test_unknown_file_rejected(self):
        files = {
            "config.json": b"{}",
            "gateway.log": b"unexpected",
        }

        with self.assertRaises(BackupError):
            self.restore(files)

    def test_traversal_rejected(self):
        files = {
            "config.json": b"{}",
            "../outside.json": b"{}",
        }

        with self.assertRaises(BackupError):
            self.restore(files)

    def test_symlink_destination_rejected(self):
        outside = self.root / "outside.json"
        outside.write_bytes(b'{"outside": true}')

        self.config.unlink()
        self.config.symlink_to(outside)

        with self.assertRaises(RestoreTransactionError):
            self.restore()

        self.assertEqual(
            outside.read_bytes(), b'{"outside": true}'
        )

    def test_symlink_directory_rejected(self):
        outside = self.root / "outside"
        outside.mkdir()

        (self.root / "profiles").symlink_to(
            outside, target_is_directory=True
        )

        with self.assertRaises(RestoreTransactionError):
            self.restore()

        self.assertEqual(list(outside.iterdir()), [])

    def test_directory_as_file_rejected(self):
        self.config.unlink()
        self.config.mkdir()

        with self.assertRaises(RestoreTransactionError):
            self.restore()

    def test_missing_target_rejected(self):
        with self.assertRaises(RestoreTransactionError):
            restore_transaction(
                self.files,
                self.root / "missing",
                confirmed=True,
            )

    def test_relative_target_rejected(self):
        with self.assertRaises(RestoreTransactionError):
            restore_transaction(
                self.files,
                "relative/config",
                confirmed=True,
            )

    def test_rollback_removes_new_files(self):
        calls = []

        def replace(path, data):
            calls.append(path)

            if len(calls) == 2:
                raise OSError("simulated failure")

            return _atomic_replace(path, data)

        with patch(
            "funkgateway.backup_transaction._atomic_replace",
            side_effect=replace,
        ):
            with self.assertRaisesRegex(
                RestoreTransactionError,
                "Dateizustand wiederhergestellt",
            ):
                self.restore()

        self.assertEqual(
            self.config.read_bytes(), b'{"old": true}'
        )

        self.assertFalse(
            (self.root / "profiles/Gateway.json").exists()
        )

        self.assertFalse(
            (self.root / "profiles").exists()
        )

    def test_rollback_restores_existing_files(self):
        folder = self.root / "profiles"
        folder.mkdir()

        profile = folder / "Gateway.json"
        profile.write_bytes(b'{"previous": true}')

        calls = []

        def replace(path, data):
            calls.append(path)

            if len(calls) == 2:
                raise OSError("simulated failure")

            return _atomic_replace(path, data)

        with patch(
            "funkgateway.backup_transaction._atomic_replace",
            side_effect=replace,
        ):
            with self.assertRaises(RestoreTransactionError):
                self.restore()

        self.assertEqual(
            profile.read_bytes(), b'{"previous": true}'
        )

        self.assertEqual(
            self.config.read_bytes(), b'{"old": true}'
        )

    def test_rollback_after_replacement_failure(self):
        calls = []

        def replace(path, data):
            calls.append(path)

            result = _atomic_replace(path, data)

            if len(calls) == 2:
                raise OSError("failure after replacement")

            return result

        with patch(
            "funkgateway.backup_transaction._atomic_replace",
            side_effect=replace,
        ):
            with self.assertRaises(RestoreTransactionError):
                self.restore()

        self.assertEqual(
            self.config.read_bytes(), b'{"old": true}'
        )

        self.assertFalse(
            (self.root / "profiles/Gateway.json").exists()
        )

    def test_rollback_snapshot_retained_on_rollback_failure(self):
        with patch(
            "funkgateway.backup_transaction._atomic_replace",
            side_effect=OSError("persistent disk failure"),
        ):
            # Only replace an existing file so rollback itself
            # requires a write.
            with self.assertRaisesRegex(
                RestoreTransactionError,
                "Sicherheitssicherung erhalten",
            ):
                self.restore({
                    "config.json": b'{"new": true}',
                })

        snapshots = list(
            self.root.glob(".fgrestore-rollback-*")
        )

        self.assertEqual(len(snapshots), 1)

        self.assertEqual(
            (snapshots[0] / "config.json").read_bytes(),
            b'{"old": true}',
        )

    def test_config_written_last(self):
        calls = []

        def replace(path, data):
            calls.append(path)
            return _atomic_replace(path, data)

        with patch(
            "funkgateway.backup_transaction._atomic_replace",
            side_effect=replace,
        ):
            self.restore()

        self.assertEqual(calls[-1], self.config)

    def test_original_input_unchanged(self):
        before = dict(self.files)

        self.restore()

        self.assertEqual(self.files, before)


if __name__ == "__main__":
    unittest.main()
