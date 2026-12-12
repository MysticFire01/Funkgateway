import select
import socket
import unittest
from unittest.mock import Mock

from funkgateway.integrations.mumble_sound_output import (
    GatewaySocketGuard,
)


class MumbleSocketGuardTests(unittest.TestCase):

    def test_complete_send(self):
        sock = Mock()
        sock.send.return_value = 4

        guard = GatewaySocketGuard(sock)

        self.assertEqual(guard.send(b"test"), 4)
        sock.send.assert_called_once_with(b"test")

    def test_partial_send(self):
        sock = Mock()
        sock.send.return_value = 2

        guard = GatewaySocketGuard(sock)

        self.assertEqual(guard.send(b"test"), 2)

    def test_zero_progress_raises_error(self):
        sock = Mock()
        sock.send.return_value = 0

        guard = GatewaySocketGuard(sock)

        with self.assertRaises(OSError):
            guard.send(b"test")

        sock.send.assert_called_once()

    def test_negative_progress_raises_error(self):
        sock = Mock()
        sock.send.return_value = -1

        guard = GatewaySocketGuard(sock)

        with self.assertRaises(OSError):
            guard.send(b"test")

    def test_existing_socket_error_propagates(self):
        sock = Mock()
        sock.send.side_effect = BrokenPipeError("Connection lost")

        guard = GatewaySocketGuard(sock)

        with self.assertRaises(BrokenPipeError):
            guard.send(b"test")

    def test_real_socket_and_select(self):
        first, second = socket.socketpair()

        try:
            first.setblocking(False)
            second.setblocking(False)

            guard = GatewaySocketGuard(first)

            self.assertEqual(guard.fileno(), first.fileno())
            self.assertEqual(guard.gettimeout(), 0.0)

            self.assertEqual(guard.send(b"FunkGateway"), 11)
            self.assertEqual(second.recv(64), b"FunkGateway")

            second.sendall(b"Antwort")

            readable, _, _ = select.select(
                [guard], [], [], 0.5
            )

            self.assertIn(guard, readable)
            self.assertEqual(guard.recv(64), b"Antwort")

            guard.close()
            self.assertEqual(first.fileno(), -1)

        finally:
            first.close()
            second.close()


if __name__ == "__main__":
    unittest.main()
