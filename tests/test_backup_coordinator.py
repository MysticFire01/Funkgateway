"""Integration tests for the offline restore coordinator."""

import json
import stat
import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch

from funkgateway.backup_coordinator import (
    PreparedRestore,
    prepare_backup_restore,
    restore_preview,
    execute_prepared_restore,
)

from funkgateway.backup_storage import write_backup_file

from funkgateway.config_backup import (
    BackupError,
    create_backup,
)

from funkgateway.backup_crypto import BackupCryptoError

from funkgateway.config_lock import (
    ConfigLock,
    ConfigLockBusy,
    ConfigLockError,
)


class BackupCoordinatorTests(unittest.TestCase):

    PASSWORD = "FunkGateway-Test-2026!"

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.root = Path(self.temp.name)

        self.source = self.root / "source"
        self.target = self.root / "target"

        self.source.mkdir(mode=0o700)
        self.target.mkdir(mode=0o700)

        self.source.chmod(0o700)
        self.target.chmod(0o700)

        self.secret = "artificial-test-secret"

        self.config = {
            "test": True,
            "ts_api_key": self.secret,
        }

        (self.source / "config.json").write_text(
            json.dumps(self.config),
            encoding="utf-8",
        )

        (self.target / "config.json").write_bytes(
            b'{"previous": true}'
        )

        self.archive = self.root / "test.fgbackup"

        self.make_archive()

    def make_archive(self):
        blob = create_backup(
            self.source,
            self.PASSWORD,
            "0.6.132",
        )

        write_backup_file(
            self.archive,
            blob,
            overwrite=True,
        )

    def prepare(self):
        return prepare_backup_restore(
            self.archive,
            self.PASSWORD,
            self.target,
        )

    def test_prepare_returns_validated_object(self):
        result = self.prepare()

        self.assertIsInstance(
            result, PreparedRestore
        )

        self.assertEqual(
            result.application_version, "0.6.132"
        )

    def test_preparation_does_not_modify_target(self):
        before = list(self.target.iterdir())

        self.prepare()

        self.assertEqual(
            list(self.target.iterdir()), before
        )

        self.assertEqual(
            (self.target / "config.json").read_bytes(),
            b'{"previous": true}',
        )

    def test_wrong_password_rejected(self):
        with self.assertRaises(
            (BackupError, BackupCryptoError)
        ):
            prepare_backup_restore(
                self.archive,
                "wrong-password",
                self.target,
            )

    def test_preview_version(self):
        preview = restore_preview(self.prepare())

        self.assertEqual(
            preview["application_version"],
            "0.6.132",
        )

    def test_preview_does_not_expose_secret(self):
        prepared = self.prepare()

        preview = restore_preview(prepared)

        self.assertNotIn(
            self.secret, repr(preview)
        )

        self.assertNotIn(
            self.secret, repr(prepared)
        )

    def test_preview_profile_count(self):
        profiles = self.source / "profiles"
        profiles.mkdir(mode=0o700)

        (profiles / "Test.json").write_bytes(b"{}")

        self.make_archive()

        preview = restore_preview(self.prepare())

        self.assertEqual(
            preview["profile_count"], 1
        )

    def test_prepared_files_are_read_only(self):
        prepared = self.prepare()

        with self.assertRaises(TypeError):
            prepared.files["config.json"] = b"{}"

    def test_confirmation_required(self):
        prepared = self.prepare()

        with self.assertRaises(BackupError):
            execute_prepared_restore(prepared)

    def test_restore_succeeds(self):
        prepared = self.prepare()

        result = execute_prepared_restore(
            prepared,
            confirmed=True,
        )

        restored = json.loads(
            (self.target / "config.json").read_text(
                encoding="utf-8"
            )
        )

        self.assertEqual(restored, self.config)
        self.assertGreater(result["restored_files"], 0)

    def test_previous_configuration_preserved(self):
        result = execute_prepared_restore(
            self.prepare(),
            confirmed=True,
        )

        previous = (
            result["rollback_directory"] / "config.json"
        )

        self.assertEqual(
            previous.read_bytes(),
            b'{"previous": true}',
        )

    def test_active_configuration_rejected(self):
        prepared = self.prepare()

        with ConfigLock(self.target):
            with self.assertRaises(ConfigLockBusy):
                execute_prepared_restore(
                    prepared,
                    confirmed=True,
                )

        self.assertEqual(
            (self.target / "config.json").read_bytes(),
            b'{"previous": true}',
        )

    def test_lock_released_after_success(self):
        execute_prepared_restore(
            self.prepare(),
            confirmed=True,
        )

        with ConfigLock(self.target) as lock:
            self.assertTrue(lock.acquired)

    def test_lock_released_after_failure(self):
        prepared = self.prepare()

        with patch(
            "funkgateway.backup_coordinator.restore_transaction",
            side_effect=BackupError("test failure"),
        ):
            with self.assertRaises(BackupError):
                execute_prepared_restore(
                    prepared,
                    confirmed=True,
                )

        with ConfigLock(self.target) as lock:
            self.assertTrue(lock.acquired)

    def test_missing_asset_warning_requires_confirmation(self):
        self.config["banner_path"] = str(
            self.root / "missing.png"
        )

        (self.source / "config.json").write_text(
            json.dumps(self.config),
            encoding="utf-8",
        )

        self.make_archive()
        prepared = self.prepare()

        self.assertTrue(prepared.warnings)

        with self.assertRaises(BackupError):
            execute_prepared_restore(
                prepared,
                confirmed=True,
            )

    def test_warning_acknowledgement(self):
        self.config["banner_path"] = str(
            self.root / "missing.png"
        )

        (self.source / "config.json").write_text(
            json.dumps(self.config),
            encoding="utf-8",
        )

        self.make_archive()

        result = execute_prepared_restore(
            self.prepare(),
            confirmed=True,
            acknowledge_warnings=True,
        )

        self.assertGreater(
            result["restored_files"], 0
        )

    def test_invalid_mumble_settings_rejected(self):
        from funkgateway.config_backup import pack_backup
        from funkgateway.backup_crypto import encrypt_backup

        files = {
            "config.json": (
                self.source / "config.json"
            ).read_bytes(),
            "native-mumble.ini":
                b"[General]\nport=70000\n",
        }

        blob = encrypt_backup(
            pack_backup(files, "0.6.132"),
            self.PASSWORD,
        )

        write_backup_file(
            self.archive,
            blob,
            overwrite=True,
        )

        with self.assertRaises(BackupError):
            self.prepare()

    def test_invalid_mumble_settings_block_export(self):
        (self.source / "native-mumble.ini").write_bytes(
            b"[General]\nport=70000\n"
        )

        with self.assertRaises(BackupError):
            self.make_archive()

    def test_valid_mumble_settings_detected(self):
        (self.source / "native-mumble.ini").write_bytes(
            b"[General]\nport=64738\n"
        )

        self.make_archive()

        prepared = self.prepare()

        self.assertTrue(
            prepared.has_mumble_settings
        )

        self.assertTrue(
            restore_preview(prepared)["has_mumble_settings"]
        )

    def test_invalid_prepared_object_rejected(self):
        with self.assertRaises(BackupError):
            execute_prepared_restore(
                {},
                confirmed=True,
            )

    def test_original_archive_unchanged(self):
        original = self.archive.read_bytes()

        execute_prepared_restore(
            self.prepare(),
            confirmed=True,
        )

        self.assertEqual(
            self.archive.read_bytes(), original
        )

    def test_insecure_target_directory_rejected(self):
        prepared = self.prepare()

        self.target.chmod(0o775)

        try:
            with self.assertRaises(ConfigLockError):
                execute_prepared_restore(
                    prepared,
                    confirmed=True,
                )

            self.assertEqual(
                (self.target / "config.json").read_bytes(),
                b'{"previous": true}',
            )

            self.assertEqual(
                stat.S_IMODE(self.target.stat().st_mode),
                0o775,
            )

        finally:
            self.target.chmod(0o700)


if __name__ == "__main__":
    unittest.main()
