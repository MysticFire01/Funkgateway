import struct
import unittest
from unittest.mock import Mock, patch

from pymumble_py3.soundoutput import SoundOutput
from pymumble_py3.tools import VarInt
from pymumble_py3.constants import (
    PYMUMBLE_AUDIO_TYPE_OPUS,
    PYMUMBLE_MSG_TYPES_UDPTUNNEL,
)

from funkgateway.integrations.mumble_sound_output import (
    GatewaySoundOutput,
)


class MumbleSoundOutputTests(unittest.TestCase):

    def setUp(self):
        self.mumble = Mock()
        self.mumble.positional = None
        self.mumble.udp_active = False
        self.mumble.control_socket.send.side_effect = len

        self.output = GatewaySoundOutput(
            self.mumble, 0.02, 72000
        )

        self.output.encoder = Mock()
        self.output.encoder_framesize = 0.02
        self.output.codec_type = PYMUMBLE_AUDIO_TYPE_OPUS
        self.output.sequence = 20

    def begin(self):
        self.output.set_transmitting(True)
        self.output.add_sound(bytes(1920))

    def poll(self):
        with patch.object(SoundOutput, "send_audio"):
            self.output.send_audio()

    def drain(self):
        with self.output.lock:
            self.output.pcm.clear()

    def test_no_transmission_no_terminator(self):
        self.output.set_transmitting(False)
        self.poll()
        self.mumble.control_socket.send.assert_not_called()

    def test_active_transmission_no_terminator(self):
        self.begin()
        self.drain()
        self.poll()
        self.mumble.control_socket.send.assert_not_called()

    def test_wait_for_pending_audio(self):
        self.begin()
        self.output.set_transmitting(False)
        self.poll()
        self.mumble.control_socket.send.assert_not_called()
        self.assertTrue(self.output.pcm)

    def test_valid_terminator_packet(self):
        self.begin()
        self.output.set_transmitting(False)
        self.drain()
        self.poll()

        self.mumble.control_socket.send.assert_called_once()

        packet = self.mumble.control_socket.send.call_args.args[0]
        msg_type, length = struct.unpack("!HL", packet[:6])
        payload = packet[6:]

        self.assertEqual(msg_type, PYMUMBLE_MSG_TYPES_UDPTUNNEL)
        self.assertEqual(length, len(payload))
        self.assertEqual(payload[0] >> 5, PYMUMBLE_AUDIO_TYPE_OPUS)
        self.assertEqual(payload[0] & 31, 0)

        sequence = VarInt()
        offset = 1 + sequence.decode(payload[1:])

        flags = VarInt()
        consumed = flags.decode(payload[offset:])

        self.assertEqual(sequence.value, 22)
        self.assertEqual(flags.value, 0x2000)
        self.assertEqual(offset + consumed, len(payload))
        self.assertEqual(self.output.sequence, 22)

    def test_repeated_stop_only_one_terminator(self):
        self.begin()
        self.output.set_transmitting(False)
        self.drain()

        for _ in range(5):
            self.output.set_transmitting(False)
            self.poll()

        self.mumble.control_socket.send.assert_called_once()

    def test_new_transmission_cancels_pending_end(self):
        self.begin()
        self.output.set_transmitting(False)
        self.output.set_transmitting(True)
        self.drain()
        self.poll()

        self.mumble.control_socket.send.assert_not_called()

    def test_audio_after_stop_is_rejected(self):
        self.begin()
        self.output.set_transmitting(False)
        before = list(self.output.pcm)

        self.output.add_sound(bytes(1920))

        self.assertEqual(self.output.pcm, before)

    def test_clear_buffer_resets_state(self):
        self.begin()
        self.output.set_transmitting(False)
        self.output.clear_buffer()
        self.poll()

        self.assertFalse(self.output.pcm)
        self.assertFalse(self.output._tx_active)
        self.assertFalse(self.output._end_pending)
        self.assertFalse(self.output._stream_open)
        self.mumble.control_socket.send.assert_not_called()


if __name__ == "__main__":
    unittest.main()
