"""Tests for strict hardware-free PTT shutdown."""

import unittest

from types import SimpleNamespace
from unittest.mock import Mock, patch

from funkgateway.ptt import (
    DryPTT,
    SerialPTT,
    CM108PTT,
    GPIOPTT,
)

from funkgateway.backup_ptt_shutdown import (
    PTTShutdownError,
    strict_ptt_shutdown,
    shutdown_window_ptt,
)


class BackupPTTShutdownTests(unittest.TestCase):

    def serial_backend(self):
        backend = SerialPTT.__new__(SerialPTT)
        backend.key = Mock()
        backend.ser = Mock()
        backend.ser.is_open = False
        return backend

    def gpio_backend(self, old=False):
        backend = GPIOPTT.__new__(GPIOPTT)
        backend.key = Mock()
        backend.old = old
        backend.req = Mock()
        backend.line = Mock()
        backend.chip = Mock()
        return backend

    def cm108_backend(self):
        backend = CM108PTT.__new__(CM108PTT)
        backend.key = Mock()
        return backend

    def dry_backend(self):
        backend = DryPTT.__new__(DryPTT)
        backend.key = Mock()
        return backend

    def test_inactive_backend(self):
        self.assertEqual(
            strict_ptt_shutdown(None),
            "inactive",
        )

    def test_unknown_backend_rejected(self):
        backend = Mock()

        with self.assertRaises(PTTShutdownError):
            strict_ptt_shutdown(backend)

        backend.key.assert_not_called()

    def test_dry_backend_released(self):
        backend = self.dry_backend()

        self.assertEqual(
            strict_ptt_shutdown(backend),
            "released",
        )

        backend.key.assert_called_once_with(False)

    def test_serial_backend_released(self):
        backend = self.serial_backend()

        self.assertEqual(
            strict_ptt_shutdown(backend),
            "released",
        )

        backend.key.assert_called_once_with(False)
        backend.ser.close.assert_called_once()

    def test_serial_release_precedes_close(self):
        backend = self.serial_backend()
        events = []

        backend.key.side_effect = (
            lambda value: events.append(("key", value))
        )

        backend.ser.close.side_effect = (
            lambda: events.append(("close",))
        )

        strict_ptt_shutdown(backend)

        self.assertEqual(
            events,
            [("key", False), ("close",)],
        )

    def test_serial_key_failure_detected(self):
        backend = self.serial_backend()

        backend.key.side_effect = OSError(
            "simulated hardware failure"
        )

        with self.assertRaises(PTTShutdownError):
            strict_ptt_shutdown(backend)

        backend.ser.close.assert_not_called()

    def test_serial_close_failure_detected(self):
        backend = self.serial_backend()

        backend.ser.close.side_effect = OSError(
            "simulated close failure"
        )

        with self.assertRaises(PTTShutdownError):
            strict_ptt_shutdown(backend)

    def test_serial_handle_still_open_detected(self):
        backend = self.serial_backend()
        backend.ser.is_open = True

        with self.assertRaises(PTTShutdownError):
            strict_ptt_shutdown(backend)

    def test_legacy_serial_close_not_used(self):
        backend = self.serial_backend()

        with patch.object(
            SerialPTT,
            "close",
        ) as legacy_close:

            strict_ptt_shutdown(backend)

        legacy_close.assert_not_called()

    def test_cm108_backend_released(self):
        backend = self.cm108_backend()

        self.assertEqual(
            strict_ptt_shutdown(backend),
            "released",
        )

        backend.key.assert_called_once_with(False)

    def test_cm108_failure_detected(self):
        backend = self.cm108_backend()

        backend.key.side_effect = RuntimeError(
            "simulated helper failure"
        )

        with self.assertRaises(PTTShutdownError):
            strict_ptt_shutdown(backend)

    def test_gpio_new_api_released(self):
        backend = self.gpio_backend()

        self.assertEqual(
            strict_ptt_shutdown(backend),
            "released",
        )

        backend.key.assert_called_once_with(False)
        backend.req.release.assert_called_once()
        backend.line.release.assert_not_called()

    def test_gpio_old_api_released(self):
        backend = self.gpio_backend(old=True)

        self.assertEqual(
            strict_ptt_shutdown(backend),
            "released",
        )

        backend.key.assert_called_once_with(False)
        backend.line.release.assert_called_once()
        backend.chip.close.assert_called_once()
        backend.req.release.assert_not_called()

    def test_gpio_key_failure_detected(self):
        backend = self.gpio_backend()

        backend.key.side_effect = OSError(
            "simulated GPIO failure"
        )

        with self.assertRaises(PTTShutdownError):
            strict_ptt_shutdown(backend)

        backend.req.release.assert_not_called()

    def test_gpio_release_failure_detected(self):
        backend = self.gpio_backend()

        backend.req.release.side_effect = OSError(
            "simulated release failure"
        )

        with self.assertRaises(PTTShutdownError):
            strict_ptt_shutdown(backend)

    def test_gpio_old_chip_failure_detected(self):
        backend = self.gpio_backend(old=True)

        backend.chip.close.side_effect = OSError(
            "simulated chip failure"
        )

        with self.assertRaises(PTTShutdownError):
            strict_ptt_shutdown(backend)

    def test_window_state_cleared_after_success(self):
        backend = self.dry_backend()

        window = SimpleNamespace(
            ptt=backend,
            tx=True,
            tx_since=123,
        )

        self.assertEqual(
            shutdown_window_ptt(window),
            "released",
        )

        self.assertIsNone(window.ptt)
        self.assertFalse(window.tx)
        self.assertIsNone(window.tx_since)

    def test_window_state_preserved_after_failure(self):
        backend = self.serial_backend()

        backend.key.side_effect = OSError(
            "simulated release failure"
        )

        window = SimpleNamespace(
            ptt=backend,
            tx=True,
            tx_since=123,
        )

        with self.assertRaises(PTTShutdownError):
            shutdown_window_ptt(window)

        self.assertIs(window.ptt, backend)
        self.assertTrue(window.tx)
        self.assertEqual(window.tx_since, 123)

    def test_window_inactive_without_backend(self):
        window = SimpleNamespace(
            ptt=None,
            tx=False,
            tx_since=None,
        )

        self.assertEqual(
            shutdown_window_ptt(window),
            "inactive",
        )

    def test_inconsistent_tx_state_rejected(self):
        window = SimpleNamespace(
            ptt=None,
            tx=True,
            tx_since=123,
        )

        with self.assertRaises(PTTShutdownError):
            shutdown_window_ptt(window)

        self.assertTrue(window.tx)

    def test_error_does_not_expose_device_details(self):
        backend = self.serial_backend()

        backend.key.side_effect = OSError(
            "artificial-private-device-details"
        )

        with self.assertRaises(PTTShutdownError) as error:
            strict_ptt_shutdown(backend)

        self.assertNotIn(
            "artificial-private-device-details",
            str(error.exception),
        )


if __name__ == "__main__":
    unittest.main()
