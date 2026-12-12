"""Explicit Opus transmission termination for native Mumble."""

import struct
import threading
import time

from pymumble_py3.soundoutput import SoundOutput
from pymumble_py3.tools import VarInt
from pymumble_py3.constants import (
    PYMUMBLE_AUDIO_TYPE_OPUS,
    PYMUMBLE_MSG_TYPES_UDPTUNNEL,
    PYMUMBLE_SEQUENCE_DURATION,
)


class GatewaySocketGuard:
    """Prevent zero-progress socket sends in the PyMumble loop."""

    def __init__(self, sock):
        self._socket = sock

    def __getattr__(self, name):
        return getattr(self._socket, name)

    def send(self, data, *args, **kwargs):
        sent = self._socket.send(data, *args, **kwargs)

        if data and sent <= 0:
            raise OSError("Mumble socket send made no progress")

        return sent


class GatewaySoundOutput(SoundOutput):
    """Preserve regular PyMumble audio and explicitly end transmissions."""

    OPUS_TERMINATOR = 0x2000

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self._tx_lock = threading.RLock()
        self._reset_pending = False
        self._tx_active = False
        self._end_pending = False
        self._stream_open = False

    def set_transmitting(self, active):
        """Update the combined RF and PC transmission state."""

        with self._tx_lock:
            active = bool(active)

            if self._reset_pending:
                return

            if active:
                self._end_pending = False
            elif self._tx_active and self._stream_open:
                self._end_pending = True

            self._tx_active = active

    def add_sound(self, pcm):
        """Preserve the original PCM buffering."""

        if not pcm:
            return

        with self._tx_lock:
            if not self._tx_active or self._reset_pending:
                return

            super().add_sound(pcm)
            self._stream_open = True

    def send_audio(self):
        """Called exclusively by the original PyMumble network loop."""

        with self._tx_lock:
            if self._reset_pending:
                super().clear_buffer()
                self._reset_pending = False
                return

        super().send_audio()

        with self._tx_lock:
            if self._reset_pending:
                super().clear_buffer()
                self._reset_pending = False
                return

            if self._tx_active or not self._end_pending:
                return

            if not self._stream_open or not self.encoder:
                return

            if self.codec_type != PYMUMBLE_AUDIO_TYPE_OPUS:
                return

            with self.lock:
                if self.pcm:
                    return

            # Reserve the terminator before releasing the state lock.
            # Only the network thread sends packets.
            self._end_pending = False
            self._stream_open = False

        self._send_terminator()

    def _send_terminator(self):
        """Send an empty Opus frame with the end-of-transmission flag."""

        sequence_step = max(
            1,
            int(round(
                self.audio_per_packet / PYMUMBLE_SEQUENCE_DURATION
            )),
        )

        sequence = self.sequence + sequence_step

        payload = (
            struct.pack("!B", (self.codec_type << 5) | self.target)
            + VarInt(sequence).encode()
            + VarInt(self.OPUS_TERMINATOR).encode()
        )

        if self.mumble_object.positional:
            payload += struct.pack(
                "fff", *self.mumble_object.positional
            )

        packet = (
            struct.pack(
                "!HL",
                PYMUMBLE_MSG_TYPES_UDPTUNNEL,
                len(payload),
            )
            + payload
        )

        while packet:
            sent = self.mumble_object.control_socket.send(packet)

            if sent <= 0:
                raise OSError("Mumble terminator socket error")

            packet = packet[sent:]

        self.sequence = sequence
        self.sequence_last_time = time.time()

    def finalize_transmission(self):
        """Discard all audio after the network loop has ended."""

        with self._tx_lock:
            self._tx_active = False
            self._end_pending = False
            self._stream_open = False
            self._reset_pending = False
            super().clear_buffer()

    def clear_buffer(self):
        """Request a synchronized reset by the network thread."""

        with self._tx_lock:
            self._tx_active = False
            self._end_pending = False
            self._stream_open = False
            self._reset_pending = True
