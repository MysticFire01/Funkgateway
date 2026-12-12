import unittest
from unittest.mock import Mock, patch

from funkgateway.integrations.mumble_native import MumbleNativeClient
from funkgateway.integrations.mumble_sound_output import GatewaySoundOutput


class MumbleLifecycleTests(unittest.TestCase):

    def setUp(self):
        self.client = MumbleNativeClient()

    def test_running_pc_capture_reference_retained(self):
        thread = Mock()
        thread.is_alive.return_value = True
        self.client._capture_thread = thread

        self.client._stop_capture()

        self.assertTrue(self.client._capture_stop.is_set())
        self.assertIs(self.client._capture_thread, thread)
        thread.join.assert_called_once_with(timeout=1.5)

    def test_running_rf_capture_reference_retained(self):
        thread = Mock()
        thread.is_alive.return_value = True
        self.client._rf_capture_thread = thread

        self.client._stop_rf_capture()

        self.assertTrue(self.client._rf_capture_stop.is_set())
        self.assertIs(self.client._rf_capture_thread, thread)
        thread.join.assert_called_once_with(timeout=1.5)

    def test_finished_capture_reference_removed(self):
        thread = Mock()
        thread.is_alive.return_value = False
        self.client._capture_thread = thread

        self.client._stop_capture()

        self.assertIsNone(self.client._capture_thread)
        thread.join.assert_not_called()

    def test_reconnect_rejected_while_old_worker_alive(self):
        thread = Mock()
        thread.is_alive.return_value = True
        self.client._thread = thread

        with patch.object(self.client, "disconnect"):
            with self.assertRaises(RuntimeError):
                self.client.connect_async(
                    "localhost", 64738, "Test"
                )

        self.assertIs(self.client._thread, thread)

    def test_finalization_discards_pending_audio(self):
        mumble = Mock()
        output = GatewaySoundOutput(mumble, 0.02, 72000)
        output.encoder = Mock()
        output.encoder_framesize = 0.02

        output.set_transmitting(True)
        output.add_sound(bytes(1920))
        output.set_transmitting(False)

        self.assertTrue(output.pcm)
        self.assertTrue(output._end_pending)

        output.clear_buffer()
        output.finalize_transmission()

        self.assertFalse(output.pcm)
        self.assertFalse(output._tx_active)
        self.assertFalse(output._end_pending)
        self.assertFalse(output._stream_open)
        self.assertFalse(output._reset_pending)

        mumble.control_socket.send.assert_not_called()


if __name__ == "__main__":
    unittest.main()
