"""Tests for bounded audio device lookup."""

import ast
import subprocess
import unittest

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock


class AudioDeviceLookupTests(unittest.TestCase):

    def setUp(self):
        path = (
            Path(__file__).resolve().parents[1]
            / "funkgateway" / "main_window.py"
        )

        wanted = {
            "_audio_device_name_to_id",
            "_sink_name_to_id",
            "_source_name_to_id",
        }

        tree = ast.parse(path.read_text(encoding="utf-8"))

        methods = [
            node for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef)
            and node.name in wanted
        ]

        self.assertEqual(len(methods), 3)

        rows = [
            ("52", "alsa_output.test", "PipeWire"),
            ("136", "funkgateway_tx", "PipeWire"),
            ("462", "funkgateway_rx_source", "PipeWire"),
        ]

        output = chr(10).join(
            chr(9).join(row) for row in rows
        ) + chr(10)

        self.query = Mock(return_value=output)

        namespace = {
            "subprocess": SimpleNamespace(
                check_output=self.query,
                DEVNULL=subprocess.DEVNULL
            )
        }

        exec(
            compile(
                ast.Module(body=methods, type_ignores=[]),
                str(path),
                "exec"
            ),
            namespace
        )

        self.window = SimpleNamespace()

        for name in wanted:
            setattr(
                self.window,
                name,
                namespace[name].__get__(self.window)
            )

    def test_sink_single_query(self):
        result = self.window._sink_name_to_id(
            "funkgateway_tx"
        )

        self.assertEqual(result, "136")

        self.query.assert_called_once_with(
            ["pactl", "list", "short", "sinks"],
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=0.5,
        )

    def test_source_single_query(self):
        result = self.window._source_name_to_id(
            "funkgateway_rx_source"
        )

        self.assertEqual(result, "462")

        self.query.assert_called_once_with(
            ["pactl", "list", "short", "sources"],
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=0.5,
        )

    def test_missing_device(self):
        self.assertEqual(
            self.window._sink_name_to_id("missing"), ""
        )
        self.query.assert_called_once()

    def test_exact_name_required(self):
        self.assertEqual(
            self.window._sink_name_to_id("funkgateway"), ""
        )

    def test_empty_name_skips_query(self):
        self.assertEqual(
            self.window._sink_name_to_id(""), ""
        )
        self.query.assert_not_called()

    def test_invalid_device_type(self):
        self.assertEqual(
            self.window._audio_device_name_to_id(
                "test", "invalid"
            ),
            ""
        )
        self.query.assert_not_called()

    def test_timeout_returns_unknown(self):
        self.query.side_effect = subprocess.TimeoutExpired(
            "pactl", 0.5
        )

        self.assertEqual(
            self.window._sink_name_to_id("funkgateway_tx"),
            ""
        )

    def test_query_error_returns_unknown(self):
        self.query.side_effect = OSError("pactl unavailable")

        self.assertEqual(
            self.window._source_name_to_id(
                "funkgateway_rx_source"
            ),
            ""
        )

    def test_malformed_output(self):
        self.query.return_value = "invalid"

        self.assertEqual(
            self.window._sink_name_to_id("funkgateway_tx"),
            ""
        )


if __name__ == "__main__":
    unittest.main()
