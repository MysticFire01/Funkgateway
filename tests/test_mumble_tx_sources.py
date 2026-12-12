import unittest
from unittest.mock import Mock

from funkgateway.integrations.mumble_native import MumbleNativeClient


class MumbleTxSourceTests(unittest.TestCase):

    def setUp(self):
        self.client = MumbleNativeClient()
        self.client._connected = True
        self.client._pc_ptt_enabled = True
        self.client._mumble = Mock()

        self.output = self.client._mumble.sound_output

        self.client._capture_thread = Mock()
        self.client._capture_thread.is_alive.return_value = True

        self.client._rf_capture_thread = Mock()
        self.client._rf_capture_thread.is_alive.return_value = True

        self.client._emit_participants = Mock()
        self.pcm = bytes(1920)

    def test_pc_ptt_start_and_stop(self):
        self.client.set_pc_ptt(True)
        self.output.set_transmitting.assert_called_with(True)

        self.client.set_pc_ptt(False)
        self.output.set_transmitting.assert_called_with(False)

    def test_rf_start_and_stop(self):
        self.client.set_gateway_rx(True)
        self.output.set_transmitting.assert_called_with(True)

        self.client.set_gateway_rx(False)
        self.output.set_transmitting.assert_called_with(False)

    def test_rf_survives_pc_ptt_release(self):
        self.client.set_gateway_rx(True)
        self.client.set_pc_ptt(True)
        self.client.set_pc_ptt(False)

        self.assertTrue(self.client._own_tx_active)
        self.output.set_transmitting.assert_called_with(True)

        self.client.set_gateway_rx(False)
        self.output.set_transmitting.assert_called_with(False)

    def test_pc_ptt_survives_rf_end(self):
        self.client.set_pc_ptt(True)
        self.client.set_gateway_rx(True)
        self.client.set_gateway_rx(False)

        self.assertTrue(self.client._own_tx_active)
        self.output.set_transmitting.assert_called_with(True)

        self.client.set_pc_ptt(False)
        self.output.set_transmitting.assert_called_with(False)

    def test_inactive_pc_audio_rejected(self):
        self.client.set_gateway_rx(True)

        self.assertFalse(
            self.client._submit_tx_audio(self.pcm, "pc")
        )
        self.assertTrue(
            self.client._submit_tx_audio(self.pcm, "rf")
        )

        self.output.add_sound.assert_called_once_with(self.pcm)

    def test_inactive_rf_audio_rejected(self):
        self.client.set_pc_ptt(True)

        self.assertFalse(
            self.client._submit_tx_audio(self.pcm, "rf")
        )
        self.assertTrue(
            self.client._submit_tx_audio(self.pcm, "pc")
        )

        self.output.add_sound.assert_called_once_with(self.pcm)

    def test_stopped_capture_rejects_audio(self):
        self.client.set_pc_ptt(True)
        self.client.set_gateway_rx(True)

        self.client._capture_stop.set()
        self.client._rf_capture_stop.set()

        self.assertFalse(
            self.client._submit_tx_audio(self.pcm, "pc")
        )
        self.assertFalse(
            self.client._submit_tx_audio(self.pcm, "rf")
        )

        self.output.add_sound.assert_not_called()

    def test_connection_stop_rejects_audio(self):
        self.client.set_pc_ptt(True)
        self.client.set_gateway_rx(True)
        self.client._stop.set()

        self.assertFalse(
            self.client._submit_tx_audio(self.pcm, "pc")
        )
        self.assertFalse(
            self.client._submit_tx_audio(self.pcm, "rf")
        )

        self.client.set_pc_ptt(True)
        self.client.set_gateway_rx(True)

        self.assertFalse(self.client._own_tx_active)
        self.output.add_sound.assert_not_called()
        self.output.set_transmitting.assert_called_with(False)


if __name__ == "__main__":
    unittest.main()
