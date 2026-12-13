"""Tests for guarded configuration editing."""

import json
import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch

from funkgateway.config_lock import ConfigLock

from funkgateway.backup_startup_guard import (
    activate_startup_guard,
    release_startup_guard,
    startup_guard_active,
)

from funkgateway.backup_guard_editor import (
    GuardEditorError,
    EDITABLE_FIELDS,
    editable_settings,
    validate_setting,
    apply_setting_changes,
    save_guarded_settings,
)


class BackupGuardEditorTests(unittest.TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.root = Path(self.temp.name)
        self.root.chmod(0o700)

        self.config = self.root / "config.json"

        self.original = {
            "operating_mode": "gateway",
            "ptt_method": "Testmodus",
            "com_port": "/dev/ttyUSB0",
            "com_line": "RTS",
            "gpio_line": 3,
            "lead": 250,
            "tot": 180,
            "invert": False,
            "ts_api_key": "artificial-secret",
            "dtmf_totp_secret": "artificial-totp",
            "zello": {
                "username": "TestUser",
            },
            "unknown_future_setting": {
                "preserve": True,
            },
        }

        self.config.write_text(
            json.dumps(self.original),
            encoding="utf-8",
        )

        self.lock = ConfigLock(self.root)
        self.lock.acquire()

        self.addCleanup(self.lock.release)

        activate_startup_guard(
            self.root,
            self.lock,
        )

    def save(self, changes, confirmed=True):
        return save_guarded_settings(
            self.root,
            self.lock,
            changes,
            confirmed=confirmed,
        )

    def read(self):
        return json.loads(
            self.config.read_text(
                encoding="utf-8"
            )
        )

    def test_allowed_operating_modes(self):
        for mode in (
            "pc",
            "gateway",
            "radio_parrot",
            "voip_parrot",
        ):
            self.assertEqual(
                validate_setting("operating_mode", mode),
                mode,
            )

    def test_invalid_operating_mode(self):
        with self.assertRaises(GuardEditorError):
            validate_setting(
                "operating_mode",
                "unknown",
            )

    def test_allowed_ptt_methods(self):
        for method in (
            "Testmodus",
            "Serieller COM-Port",
            "CM108/CM119 GPIO",
            "Linux GPIO",
        ):
            validate_setting("ptt_method", method)

    def test_invalid_ptt_method(self):
        with self.assertRaises(GuardEditorError):
            validate_setting("ptt_method", "unknown")

    def test_serial_line_choices(self):
        validate_setting("com_line", "RTS")
        validate_setting("com_line", "DTR")

        with self.assertRaises(GuardEditorError):
            validate_setting("com_line", "invalid")

    def test_gpio_range(self):
        validate_setting("gpio_line", 0)
        validate_setting("gpio_line", 255)

        for value in (-1, 256, True):
            with self.assertRaises(GuardEditorError):
                validate_setting("gpio_line", value)

    def test_ptt_lead_range(self):
        validate_setting("lead", 0)
        validate_setting("lead", 3000)

        with self.assertRaises(GuardEditorError):
            validate_setting("lead", 3001)

    def test_transmit_timeout_range(self):
        validate_setting("tot", 10)
        validate_setting("tot", 3600)

        for value in (0, 9, 3601):
            with self.assertRaises(GuardEditorError):
                validate_setting("tot", value)

    def test_boolean_type_is_strict(self):
        validate_setting("invert", True)
        validate_setting("invert", False)

        for value in (1, "yes", None):
            with self.assertRaises(GuardEditorError):
                validate_setting("invert", value)

    def test_device_path(self):
        self.assertEqual(
            validate_setting(
                "com_port",
                "/dev/ttyUSB1",
            ),
            "/dev/ttyUSB1",
        )

    def test_invalid_device_path(self):
        for value in (
            "a\nb",
            "a\x00b",
            "x" * 1025,
            123,
        ):
            with self.assertRaises(GuardEditorError):
                validate_setting("com_port", value)

    def test_credentials_not_editable(self):
        for field in (
            "ts_api_key",
            "dtmf_totp_secret",
            "password",
            "token",
            "zello",
        ):
            with self.assertRaises(GuardEditorError):
                validate_setting(field, "new")

    def test_unknown_field_rejected(self):
        with self.assertRaises(GuardEditorError):
            validate_setting(
                "unknown_future_setting",
                True,
            )

    def test_editable_inventory_excludes_secrets(self):
        data = editable_settings(self.original)

        self.assertNotIn("ts_api_key", data)
        self.assertNotIn("dtmf_totp_secret", data)
        self.assertNotIn("zello", data)

        self.assertIn("ptt_method", data)

    def test_changes_preserve_original_dictionary(self):
        updated = apply_setting_changes(
            self.original,
            {"com_port": "/dev/ttyUSB1"},
        )

        self.assertEqual(
            self.original["com_port"],
            "/dev/ttyUSB0",
        )

        self.assertEqual(
            updated["com_port"],
            "/dev/ttyUSB1",
        )

    def test_save_selected_changes(self):
        result = self.save({
            "com_port": "/dev/ttyUSB1",
            "invert": True,
        })

        self.assertEqual(result["status"], "saved")
        self.assertEqual(result["changed_fields"], 2)

        updated = self.read()

        self.assertEqual(
            updated["com_port"],
            "/dev/ttyUSB1",
        )

        self.assertIs(updated["invert"], True)

    def test_save_preserves_credentials(self):
        self.save({"com_port": "/dev/ttyUSB1"})

        updated = self.read()

        for field in (
            "ts_api_key",
            "dtmf_totp_secret",
            "zello",
            "unknown_future_setting",
        ):
            self.assertEqual(
                updated[field],
                self.original[field],
            )

    def test_save_keeps_guard_active(self):
        self.save({"ptt_method": "Testmodus"})

        self.assertTrue(
            startup_guard_active(self.root)
        )

    def test_confirmation_required(self):
        with self.assertRaises(GuardEditorError):
            self.save(
                {"invert": True},
                confirmed=False,
            )

        self.assertEqual(
            self.read(),
            self.original,
        )

    def test_lock_required(self):
        self.lock.release()

        with self.assertRaises(BackupError):
            self.save({"invert": True})

    def test_active_guard_required(self):
        release_startup_guard(
            self.root,
            self.lock,
            confirmed=True,
        )

        with self.assertRaises(GuardEditorError):
            self.save({"invert": True})

    def test_pending_journal_blocks_save(self):
        with patch(
            "funkgateway.backup_guard_editor.read_journal",
            return_value={"state": "APPLYING"},
        ):
            with self.assertRaises(GuardEditorError):
                self.save({"invert": True})

    def test_invalid_change_never_writes(self):
        original = self.config.read_bytes()

        with self.assertRaises(GuardEditorError):
            self.save({
                "invert": True,
                "tot": 0,
            })

        self.assertEqual(
            self.config.read_bytes(),
            original,
        )

    def test_private_permissions_after_save(self):
        self.save({"invert": True})

        self.assertEqual(
            self.config.stat().st_mode & 0o777,
            0o600,
        )

    def test_unchanged_configuration_not_rewritten(self):
        original = self.config.read_bytes()

        result = self.save({"invert": False})

        self.assertEqual(
            result["status"],
            "unchanged",
        )

        self.assertEqual(
            self.config.read_bytes(),
            original,
        )

    def test_atomic_write_failure_keeps_guard(self):
        with patch(
            "funkgateway.backup_guard_editor._atomic_replace",
            side_effect=OSError("test failure"),
        ):
            with self.assertRaises(GuardEditorError):
                self.save({"invert": True})

        self.assertTrue(
            startup_guard_active(self.root)
        )

        self.assertEqual(
            self.read(),
            self.original,
        )


from funkgateway.config_backup import BackupError


if __name__ == "__main__":
    unittest.main()
