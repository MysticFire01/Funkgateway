"""Tests for the restoration transmission interlock."""

import ast
import subprocess
import unittest

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from funkgateway.ptt import CM108PTT
from funkgateway.backup_ptt_shutdown import (
    PTTShutdownError,
)


class BackupTransmissionInterlockTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        source = Path(
            "funkgateway/main_window.py"
        ).read_text(encoding="utf-8")

        tree = ast.parse(source)

        main_class = next(
            node for node in tree.body
            if isinstance(node, ast.ClassDef)
            and node.name == "MainWindow"
        )

        cls.functions = {}

        for node in main_class.body:
            if not isinstance(node, ast.FunctionDef):
                continue

            if node.name not in (
                "_block_restore_transmission",
                "_shutdown_ptt",
                "set_ptt",
                "create_ptt",
                "start_gateway",
                "start_voip_parrot",
                "start_pc_parrot",
                "test_ptt",
                "_frn_ptt_pressed",
            ):
                continue

            isolated = ast.Module(
                body=[node],
                type_ignores=[],
            )

            namespace = {
                "__package__": "funkgateway",
            }

            exec(
                compile(
                    isolated,
                    "<isolated-method>",
                    "exec",
                ),
                namespace,
            )

            cls.functions[node.name] = namespace[node.name]

    def call(self, name, window, *args):
        return self.functions[name](
            window,
            *args,
        )

    def blocked_window(self):
        return SimpleNamespace(
            _restore_transmission_blocked=True,
        )

    def test_interlock_can_be_latched(self):
        window = SimpleNamespace()

        self.call(
            "_block_restore_transmission",
            window,
        )

        self.assertIs(
            window._restore_transmission_blocked,
            True,
        )

    def test_repeated_latching_is_safe(self):
        window = self.blocked_window()

        self.call(
            "_block_restore_transmission",
            window,
        )

        self.assertTrue(
            window._restore_transmission_blocked
        )

    def test_ptt_on_blocked(self):
        window = self.blocked_window()
        window.ptt = Mock()

        self.call("set_ptt", window, True)

        window.ptt.key.assert_not_called()

    def test_legacy_ptt_off_preserves_handle(self):
        window = self.blocked_window()
        window.ptt = Mock()
        window.tx = True

        self.call("set_ptt", window, False)

        self.assertTrue(window.tx)
        self.assertIsNotNone(window.ptt)

    def test_create_ptt_blocked(self):
        self.call(
            "create_ptt",
            self.blocked_window(),
        )

    def test_gateway_start_blocked(self):
        self.call(
            "start_gateway",
            self.blocked_window(),
        )

    def test_voip_parrot_start_blocked(self):
        self.call(
            "start_voip_parrot",
            self.blocked_window(),
        )

    def test_pc_parrot_start_blocked(self):
        self.call(
            "start_pc_parrot",
            self.blocked_window(),
        )

    def test_ptt_test_blocked(self):
        self.call(
            "test_ptt",
            self.blocked_window(),
        )

    def test_frn_ptt_blocked(self):
        self.call(
            "_frn_ptt_pressed",
            self.blocked_window(),
        )

    def test_shutdown_uses_strict_release(self):
        window = self.blocked_window()
        window.tx_lbl = Mock()

        with patch(
            "funkgateway.backup_ptt_shutdown."
            "shutdown_window_ptt",
            return_value="released",
        ) as shutdown:
            self.call("_shutdown_ptt", window)

        shutdown.assert_called_once_with(window)

        window.tx_lbl.setText.assert_called_once_with(
            "● PTT AUS"
        )

    def test_shutdown_failure_is_propagated(self):
        window = self.blocked_window()

        with patch(
            "funkgateway.backup_ptt_shutdown."
            "shutdown_window_ptt",
            side_effect=PTTShutdownError(
                "artificial failure"
            ),
        ):
            with self.assertRaises(PTTShutdownError):
                self.call("_shutdown_ptt", window)

    def test_normal_ptt_path_not_blocked(self):
        window = SimpleNamespace(
            tx=True,
            _ptt_mode_allowed=Mock(
                return_value=True
            ),
        )

        self.call("set_ptt", window, True)

        window._ptt_mode_allowed.assert_called_once()

    def test_cm108_command_has_timeout(self):
        backend = CM108PTT(
            "/dev/artificial",
            3,
            False,
        )

        with patch(
            "funkgateway.ptt.subprocess.run"
        ) as run:
            backend.key(False)

        self.assertEqual(
            run.call_args.kwargs["timeout"],
            5,
        )

        self.assertTrue(
            run.call_args.kwargs["check"]
        )

    def test_cm108_timeout_is_propagated(self):
        backend = CM108PTT(
            "/dev/artificial",
            3,
            False,
        )

        with patch(
            "funkgateway.ptt.subprocess.run",
            side_effect=subprocess.TimeoutExpired(
                "cm108",
                5,
            ),
        ):
            with self.assertRaises(
                subprocess.TimeoutExpired
            ):
                backend.key(False)


if __name__ == "__main__":
    unittest.main()
