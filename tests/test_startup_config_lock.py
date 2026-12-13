"""Tests for acquiring the configuration lock before GUI startup."""

import importlib
import sys
import types
import unittest

from unittest.mock import Mock, patch

import main as entry

from funkgateway.config_lock import (
    ConfigLockBusy,
    ConfigLockError,
)


class StartupConfigLockTests(unittest.TestCase):

    def setUp(self):
        self.previous_lock = entry._application_config_lock

        self.addCleanup(
            setattr,
            entry,
            "_application_config_lock",
            self.previous_lock,
        )

        entry._application_config_lock = None

        self.events = []

        self.app = Mock()
        self.app.exec.return_value = 0

        self.application = Mock(return_value=self.app)

        self.lock = Mock()

        self.lock.acquire.side_effect = (
            lambda: self.events.append("lock")
        )

        self.lock_factory = Mock(return_value=self.lock)
        self.prepare_directory = Mock()

        self.migrate_mumble = Mock(
            return_value="existing"
        )

        self.recover_configuration = Mock(
            return_value={
                "status": "clean",
                "restored_files": 0,
                "removed_files": 0,
            }
        )

        self.window = Mock()

        def create_window(*, restored_startup=False):
            self.window._restored_startup = restored_startup
            self.window._restore_transmission_blocked = restored_startup
            self.events.append("window")
            return self.window

        self.window_factory = Mock(
            side_effect=create_window
        )

        self.messages = Mock()

        fake_module = types.ModuleType(
            "funkgateway.main_window"
        )

        fake_module.MainWindow = self.window_factory

        self.guard_check = Mock(return_value=False)

        self.guarded_startup = Mock()

        self.restore_timer = Mock()
        self.release_guard = Mock()

        for item in (
            patch("PySide6.QtCore.QTimer", self.restore_timer),
            patch(
                "funkgateway.backup_startup_guard.release_startup_guard",
                self.release_guard,
            ),
        ):
            item.start()
            self.addCleanup(item.stop)

        patches = (
            patch.object(
                entry,
                "startup_guard_active",
                self.guard_check,
            ),
            patch.object(
                entry,
                "_run_guarded_startup",
                self.guarded_startup,
            ),
            patch.object(
                entry,
                "migrate_mumble_settings",
                self.migrate_mumble,
            ),
            patch.object(
                entry,
                "recover_locked_configuration",
                self.recover_configuration,
            ),
            patch.object(
                entry,
                "prepare_config_directory",
                self.prepare_directory,
            ),
            patch.object(
                entry, "QApplication", self.application
            ),
            patch.object(
                entry, "ConfigLock", self.lock_factory
            ),
            patch.object(
                entry, "QMessageBox", self.messages
            ),
            patch.object(
                entry, "QIcon", Mock()
            ),
            patch.dict(
                sys.modules,
                {"funkgateway.main_window": fake_module},
            ),
        )

        for item in patches:
            item.start()
            self.addCleanup(item.stop)

    def test_lock_acquired_before_main_window(self):
        entry.main()

        self.assertEqual(
            self.events, ["lock", "window"]
        )

    def test_directory_prepared_before_lock(self):
        self.prepare_directory.side_effect = (
            lambda *args, **kwargs:
            self.events.append("prepare")
        )

        entry.main()

        self.assertEqual(
            self.events,
            ["prepare", "lock", "window"],
        )

    def test_permission_error_prevents_start(self):
        self.prepare_directory.side_effect = (
            entry.ConfigPermissionError("Testfehler")
        )

        self.assertEqual(entry.main(), 3)

        self.lock.acquire.assert_not_called()
        self.window_factory.assert_not_called()
        self.app.exec.assert_not_called()
        self.messages.critical.assert_called_once()

    def test_recovery_before_main_window(self):
        def recover(*args):
            self.events.append("recover")
            return {"status": "clean"}

        self.recover_configuration.side_effect = recover

        entry.main()

        self.assertEqual(
            self.events,
            ["lock", "recover", "window"],
        )

    def test_recovery_receives_acquired_lock(self):
        entry.main()

        self.recover_configuration.assert_called_once_with(
            entry.CFG_DIR,
            self.lock,
        )

    def test_recovery_not_called_when_configuration_busy(self):
        self.lock.acquire.side_effect = (
            ConfigLockBusy("Test")
        )

        self.assertEqual(entry.main(), 2)

        self.recover_configuration.assert_not_called()

    def test_recovery_not_called_after_permission_failure(self):
        self.prepare_directory.side_effect = (
            entry.ConfigPermissionError("Test")
        )

        self.assertEqual(entry.main(), 3)

        self.recover_configuration.assert_not_called()

    def test_failed_recovery_prevents_main_window(self):
        self.recover_configuration.side_effect = (
            entry.BackupRecoveryError("Testfehler")
        )

        self.assertEqual(entry.main(), 4)

        self.window_factory.assert_not_called()
        self.app.exec.assert_not_called()

    def test_failed_recovery_displays_critical_message(self):
        self.recover_configuration.side_effect = (
            entry.BackupRecoveryError("Testfehler")
        )

        entry.main()

        self.messages.critical.assert_called_once()

    def test_failed_recovery_keeps_lock_until_process_exit(self):
        self.recover_configuration.side_effect = (
            entry.BackupRecoveryError("Testfehler")
        )

        entry.main()

        self.assertIs(
            entry._application_config_lock,
            self.lock,
        )

        self.lock.release.assert_not_called()

    def test_unknown_recovery_status_prevents_start(self):
        self.recover_configuration.return_value = {
            "status": "unknown"
        }

        self.assertEqual(entry.main(), 4)

        self.window_factory.assert_not_called()

    def test_unexpected_recovery_error_prevents_start(self):
        self.recover_configuration.side_effect = (
            RuntimeError("artificial unexpected failure")
        )

        self.assertEqual(entry.main(), 4)

        self.window_factory.assert_not_called()
        self.messages.critical.assert_called_once()

    def test_clean_configuration_has_no_recovery_dialog(self):
        self.assertEqual(entry.main(), 0)

        self.messages.information.assert_not_called()
        self.messages.critical.assert_not_called()

    def test_successful_rollback_allows_start(self):
        self.recover_configuration.return_value = {
            "status": "rolled_back",
            "restored_files": 2,
            "removed_files": 1,
        }

        self.assertEqual(entry.main(), 0)

        self.window.show.assert_called_once()
        self.messages.information.assert_called_once()

    def test_committed_transaction_allows_start(self):
        self.recover_configuration.return_value = {
            "status": "committed"
        }

        self.assertEqual(entry.main(), 0)

        self.window.show.assert_called_once()
        self.messages.information.assert_called_once()

    def test_recovery_notification_before_window(self):
        self.recover_configuration.return_value = {
            "status": "rolled_back"
        }

        self.messages.information.side_effect = (
            lambda *args: self.events.append("notice")
        )

        entry.main()

        self.assertEqual(
            self.events,
            ["lock", "notice", "window"],
        )

    def test_mumble_migration_after_recovery(self):
        def recover(*args):
            self.events.append("recover")
            return {"status": "clean"}

        def migrate(*args, **kwargs):
            self.events.append("migrate")
            return "existing"

        self.recover_configuration.side_effect = recover
        self.migrate_mumble.side_effect = migrate

        self.assertEqual(entry.main(), 0)

        self.assertEqual(
            self.events,
            ["lock", "recover", "migrate", "window"],
        )

    def test_mumble_migration_after_failed_recovery_is_skipped(self):
        self.recover_configuration.side_effect = (
            entry.BackupRecoveryError("Test")
        )

        self.assertEqual(entry.main(), 4)

        self.migrate_mumble.assert_not_called()

    def test_mumble_migration_after_lock_failure_is_skipped(self):
        self.lock.acquire.side_effect = (
            ConfigLockBusy("Test")
        )

        self.assertEqual(entry.main(), 2)

        self.migrate_mumble.assert_not_called()

    def test_mumble_migration_failure_blocks_start(self):
        self.migrate_mumble.side_effect = (
            RuntimeError("artificial failure")
        )

        self.assertEqual(entry.main(), 5)

        self.window_factory.assert_not_called()
        self.app.exec.assert_not_called()
        self.messages.critical.assert_called_once()

    def test_mumble_regular_configuration(self):
        with patch.object(
            entry, "CONFIG_DIR_OVERRIDE", ""
        ):
            self.assertEqual(entry.main(), 0)

        self.migrate_mumble.assert_called_once_with(
            entry.CFG_DIR,
            custom=False,
        )

    def test_mumble_custom_configuration(self):
        with patch.object(
            entry,
            "CONFIG_DIR_OVERRIDE",
            "/artificial/test/path",
        ):
            self.assertEqual(entry.main(), 0)

        self.migrate_mumble.assert_called_once_with(
            entry.CFG_DIR,
            custom=True,
        )

    def test_successful_mumble_migration_allows_start(self):
        self.migrate_mumble.return_value = "migrated"

        self.assertEqual(entry.main(), 0)

        self.window.show.assert_called_once()

    def test_unknown_migration_status_blocks_start(self):
        self.migrate_mumble.return_value = "unknown"

        self.assertEqual(entry.main(), 5)

        self.window_factory.assert_not_called()

    def test_correct_configuration_directory(self):
        entry.main()

        self.lock_factory.assert_called_once_with(
            entry.CFG_DIR
        )

    def test_successful_start(self):
        result = entry.main()

        self.assertEqual(result, 0)
        self.window.show.assert_called_once()
        self.app.exec.assert_called_once()

    def test_lock_kept_alive(self):
        entry.main()

        self.assertIs(
            entry._application_config_lock,
            self.lock,
        )

        self.lock.release.assert_not_called()

    def test_busy_configuration_rejected(self):
        self.lock.acquire.side_effect = (
            ConfigLockBusy("Test")
        )

        result = entry.main()

        self.assertEqual(result, 2)
        self.window_factory.assert_not_called()
        self.app.exec.assert_not_called()

    def test_busy_configuration_warning(self):
        self.lock.acquire.side_effect = (
            ConfigLockBusy("Test")
        )

        entry.main()

        self.messages.warning.assert_called_once()

        self.assertIn(
            "anderen Instanz",
            self.messages.warning.call_args.args[2],
        )

    def test_lock_error_prevents_start(self):
        self.lock.acquire.side_effect = (
            ConfigLockError("Testfehler")
        )

        result = entry.main()

        self.assertEqual(result, 3)
        self.window_factory.assert_not_called()
        self.app.exec.assert_not_called()

        self.messages.critical.assert_called_once()

    def test_lock_error_does_not_store_lock(self):
        self.lock.acquire.side_effect = (
            ConfigLockError("Testfehler")
        )

        entry.main()

        self.assertIsNone(
            entry._application_config_lock
        )

    def test_event_loop_exit_code_preserved(self):
        self.app.exec.return_value = 7

        self.assertEqual(entry.main(), 7)

    def test_application_identity_preserved(self):
        entry.main()

        self.app.setApplicationName.assert_called_once_with(
            entry.APP_NAME
        )

        self.app.setDesktopFileName.assert_called_once_with(
            "funkgateway-ui"
        )

    def test_lock_retained_during_event_loop(self):
        def event_loop():
            self.assertIs(
                entry._application_config_lock,
                self.lock,
            )

            return 0

        self.app.exec.side_effect = event_loop

        entry.main()

    def test_window_initialization_failure_keeps_lock(self):
        self.window_factory.side_effect = (
            RuntimeError("Testfehler")
        )

        with self.assertRaises(RuntimeError):
            entry.main()

        self.assertIs(
            entry._application_config_lock,
            self.lock,
        )

        self.lock.release.assert_not_called()

    def test_import_does_not_start_application(self):
        with patch(
            "PySide6.QtWidgets.QApplication"
        ) as application:

            try:
                importlib.reload(entry)
                application.assert_not_called()

            finally:
                # Restore patched test dependencies.
                entry.QApplication = self.application
                entry.ConfigLock = self.lock_factory
                entry.prepare_config_directory = self.prepare_directory
                entry.migrate_mumble_settings = self.migrate_mumble
                entry.recover_locked_configuration = self.recover_configuration
                entry.QMessageBox = self.messages
                entry.QIcon = Mock()
                entry.startup_guard_active = self.guard_check
                entry._run_guarded_startup = self.guarded_startup


    def test_inactive_guard_allows_normal_start(self):
        self.guard_check.return_value = False

        self.assertEqual(entry.main(), 0)

        self.guard_check.assert_called_once_with(
            entry.CFG_DIR
        )

        self.guarded_startup.assert_not_called()
        self.window_factory.assert_called_once()

    def test_active_guard_opens_protected_main_window(self):
        self.guard_check.return_value = True

        self.assertEqual(entry.main(), 0)

        self.guarded_startup.assert_not_called()

        self.window_factory.assert_called_once_with(
            restored_startup=True
        )

        self.assertTrue(
            self.window._restore_transmission_blocked
        )

        self.restore_timer.singleShot.assert_called_once_with(
            0, self.window._show_restore_release_dialog
        )

        self.window.show.assert_called_once()
        self.app.exec.assert_called_once()
        self.release_guard.assert_not_called()

    def test_active_guard_prepares_mumble_settings(self):
        self.guard_check.return_value = True

        self.assertEqual(entry.main(), 0)

        self.migrate_mumble.assert_called_once()
        self.window_factory.assert_called_once_with(
            restored_startup=True
        )

    def test_guard_checked_after_recovery(self):
        events = []

        def recover(*args):
            events.append("recovery")
            return {"status": "clean"}

        def check_guard(*args):
            events.append("guard")
            return True

        def create_window(*, restored_startup=False):
            events.append("window")
            self.assertTrue(restored_startup)
            return self.window

        self.recover_configuration.side_effect = recover
        self.guard_check.side_effect = check_guard
        self.window_factory.side_effect = create_window

        self.assertEqual(entry.main(), 0)

        self.assertEqual(
            events,
            ["recovery", "guard", "window"],
        )

    def test_guard_check_failure_blocks_normal_start(self):
        self.guard_check.side_effect = OSError(
            "artificial guard failure"
        )

        self.assertEqual(entry.main(), 6)

        self.window_factory.assert_not_called()
        self.migrate_mumble.assert_not_called()
        self.messages.critical.assert_called_once()

    def test_unknown_guard_state_blocks_start(self):
        self.guard_check.return_value = None

        self.assertEqual(entry.main(), 6)

        self.window_factory.assert_not_called()
        self.guarded_startup.assert_not_called()
        self.messages.critical.assert_called_once()

    def test_guarded_window_failure_blocks_normal_start(self):
        self.guard_check.return_value = True

        self.window_factory.side_effect = RuntimeError(
            "artificial protected-window failure"
        )

        self.assertEqual(entry.main(), 6)

        self.window_factory.assert_called_once_with(
            restored_startup=True
        )

        self.app.exec.assert_not_called()
        self.release_guard.assert_not_called()
        self.messages.critical.assert_called_once()

    def test_approval_does_not_enable_running_protected_window(self):
        self.guard_check.return_value = True

        self.assertEqual(entry.main(), 0)

        self.window._config_loading = False
        self.window.mumble_native_panel = None

        self.assertTrue(
            self.window._restore_release_callback()
        )

        self.release_guard.assert_called_once_with(
            entry.CFG_DIR,
            self.lock,
            confirmed=True,
        )

        self.window_factory.assert_called_once_with(
            restored_startup=True
        )

        self.assertTrue(
            self.window._restore_transmission_blocked
        )

    def test_guarded_start_retains_configuration_lock(self):
        self.guard_check.return_value = True

        def create_window(*, restored_startup=False):
            self.assertTrue(restored_startup)

            self.assertIs(
                entry._application_config_lock,
                self.lock,
            )

            return self.window

        self.window_factory.side_effect = create_window

        self.assertEqual(entry.main(), 0)

        self.lock.release.assert_not_called()

    def test_guard_not_checked_after_failed_recovery(self):
        self.recover_configuration.side_effect = (
            entry.BackupRecoveryError("Test failure")
        )

        self.assertEqual(entry.main(), 4)

        self.guard_check.assert_not_called()
        self.guarded_startup.assert_not_called()

    def test_guard_not_checked_when_lock_busy(self):
        self.lock.acquire.side_effect = (
            ConfigLockBusy("Test failure")
        )

        self.assertEqual(entry.main(), 2)

        self.guard_check.assert_not_called()
        self.guarded_startup.assert_not_called()



if __name__ == "__main__":
    unittest.main()
