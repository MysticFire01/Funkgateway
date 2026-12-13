"""Tests for fail-closed restoration shutdown coordination."""

import unittest

from unittest.mock import Mock

from funkgateway.backup_shutdown_coordinator import (
    RestoreShutdownCoordinator,
    RestoreShutdownError,
    ShutdownReport,
    SHUTDOWN_STAGES,
)


class BackupShutdownCoordinatorTests(unittest.TestCase):

    def setUp(self):
        self.events = []

        self.callbacks = {
            name: Mock(
                side_effect=self.callback(name)
            )
            for name in SHUTDOWN_STAGES
        }

    def callback(self, name):
        def execute():
            self.events.append(name)
            return True

        return execute

    def coordinator(self):
        return RestoreShutdownCoordinator(
            **self.callbacks
        )

    def test_initial_state(self):
        coordinator = self.coordinator()

        self.assertEqual(
            coordinator.state,
            "ready",
        )

        self.assertIsNone(coordinator.report)

    def test_initial_authorization_blocked(self):
        self.assertFalse(
            self.coordinator().authorization_allowed
        )

    def test_complete_shutdown_success(self):
        coordinator = self.coordinator()

        report = coordinator.execute()

        self.assertTrue(report.successful)
        self.assertEqual(report.failed, ())
        self.assertEqual(
            coordinator.state,
            "completed",
        )

    def test_exact_shutdown_order(self):
        coordinator = self.coordinator()
        coordinator.execute()

        self.assertEqual(
            self.events,
            list(SHUTDOWN_STAGES),
        )

    def test_ptt_release_immediately_after_interlock(self):
        self.coordinator().execute()

        self.assertEqual(
            self.events[:2],
            [
                "block_transmission",
                "release_ptt",
            ],
        )

    def test_successful_shutdown_allows_authorization(self):
        coordinator = self.coordinator()
        coordinator.execute()

        self.assertTrue(
            coordinator.authorization_allowed
        )

    def test_interlock_failure_blocks_authorization(self):
        self.callbacks[
            "block_transmission"
        ].side_effect = RuntimeError()

        coordinator = self.coordinator()
        report = coordinator.execute()

        self.assertFalse(report.successful)

        self.assertFalse(
            coordinator.authorization_allowed
        )

        self.callbacks[
            "release_ptt"
        ].assert_called_once()

    def test_ptt_failure_blocks_authorization(self):
        self.callbacks[
            "release_ptt"
        ].side_effect = RuntimeError()

        coordinator = self.coordinator()
        report = coordinator.execute()

        self.assertIn(
            "release_ptt",
            report.failed,
        )

        self.assertFalse(
            coordinator.authorization_allowed
        )

    def test_timer_failure_blocks_authorization(self):
        self.callbacks[
            "stop_timers"
        ].side_effect = RuntimeError()

        coordinator = self.coordinator()
        coordinator.execute()

        self.assertFalse(
            coordinator.authorization_allowed
        )

    def test_audio_failure_blocks_authorization(self):
        self.callbacks[
            "stop_audio"
        ].side_effect = RuntimeError()

        coordinator = self.coordinator()
        coordinator.execute()

        self.assertFalse(
            coordinator.authorization_allowed
        )

    def test_voip_failure_blocks_authorization(self):
        self.callbacks[
            "stop_voip"
        ].side_effect = RuntimeError()

        coordinator = self.coordinator()
        coordinator.execute()

        self.assertFalse(
            coordinator.authorization_allowed
        )

    def test_resource_failure_blocks_authorization(self):
        self.callbacks[
            "verify_resources"
        ].side_effect = RuntimeError()

        coordinator = self.coordinator()
        coordinator.execute()

        self.assertFalse(
            coordinator.authorization_allowed
        )

    def test_configuration_save_failure_blocks_authorization(self):
        self.callbacks[
            "save_configuration"
        ].side_effect = OSError()

        coordinator = self.coordinator()
        coordinator.execute()

        self.assertFalse(
            coordinator.authorization_allowed
        )

    def test_remaining_cleanup_attempted_after_failure(self):
        self.callbacks[
            "release_ptt"
        ].side_effect = RuntimeError()

        coordinator = self.coordinator()
        coordinator.execute()

        for name in (
            "stop_timers",
            "stop_audio",
            "stop_voip",
            "verify_resources",
        ):
            self.callbacks[name].assert_called_once()

    def test_save_skipped_after_shutdown_failure(self):
        self.callbacks[
            "stop_audio"
        ].side_effect = RuntimeError()

        coordinator = self.coordinator()
        report = coordinator.execute()

        self.callbacks[
            "save_configuration"
        ].assert_not_called()

        self.assertIn(
            "save_configuration",
            report.failed,
        )

    def test_multiple_failures_recorded(self):
        self.callbacks[
            "release_ptt"
        ].side_effect = RuntimeError()

        self.callbacks[
            "stop_voip"
        ].side_effect = RuntimeError()

        report = self.coordinator().execute()

        self.assertEqual(
            report.failed,
            (
                "release_ptt",
                "stop_voip",
                "save_configuration",
            ),
        )

    def test_explicit_false_is_failure(self):
        self.callbacks[
            "release_ptt"
        ].side_effect = None

        self.callbacks[
            "release_ptt"
        ].return_value = False

        report = self.coordinator().execute()

        self.assertFalse(report.successful)

    def test_none_is_not_confirmation(self):
        self.callbacks[
            "stop_audio"
        ].side_effect = None

        self.callbacks[
            "stop_audio"
        ].return_value = None

        report = self.coordinator().execute()

        self.assertIn(
            "stop_audio",
            report.failed,
        )

    def test_numeric_true_is_not_confirmation(self):
        self.callbacks[
            "release_ptt"
        ].side_effect = None

        self.callbacks[
            "release_ptt"
        ].return_value = 1

        report = self.coordinator().execute()

        self.assertFalse(report.successful)

    def test_successful_coordinator_cannot_repeat(self):
        coordinator = self.coordinator()
        coordinator.execute()

        with self.assertRaises(
            RestoreShutdownError
        ):
            coordinator.execute()

        for callback in self.callbacks.values():
            callback.assert_called_once()

    def test_failed_coordinator_cannot_repeat(self):
        self.callbacks[
            "release_ptt"
        ].side_effect = RuntimeError()

        coordinator = self.coordinator()
        coordinator.execute()

        with self.assertRaises(
            RestoreShutdownError
        ):
            coordinator.execute()

    def test_authorization_blocked_during_shutdown(self):
        coordinator = self.coordinator()

        def check():
            self.assertFalse(
                coordinator.authorization_allowed
            )

            self.assertEqual(
                coordinator.state,
                "running",
            )

            return True

        self.callbacks[
            "release_ptt"
        ].side_effect = check

        coordinator.execute()

        self.assertTrue(
            coordinator.authorization_allowed
        )

    def test_invalid_callback_rejected(self):
        self.callbacks["stop_audio"] = None

        with self.assertRaises(
            RestoreShutdownError
        ):
            self.coordinator()

    def test_incomplete_report_is_not_successful(self):
        report = ShutdownReport(
            completed=("release_ptt",),
            failed=(),
        )

        self.assertFalse(report.successful)

    def test_sensitive_error_details_not_retained(self):
        self.callbacks[
            "stop_voip"
        ].side_effect = RuntimeError(
            "artificial-private-token"
        )

        report = self.coordinator().execute()

        self.assertNotIn(
            "artificial-private-token",
            repr(report),
        )

    def test_interrupted_shutdown_blocks_authorization(self):
        self.callbacks[
            "stop_audio"
        ].side_effect = KeyboardInterrupt()

        coordinator = self.coordinator()

        with self.assertRaises(
            KeyboardInterrupt
        ):
            coordinator.execute()

        self.assertEqual(
            coordinator.state,
            "failed",
        )

        self.assertFalse(
            coordinator.authorization_allowed
        )


if __name__ == "__main__":
    unittest.main()
