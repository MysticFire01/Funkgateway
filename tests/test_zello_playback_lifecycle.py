"""Regression tests for Zello playback ownership and readiness."""

import ast
import queue
import threading
import unittest

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock


class ZelloPlaybackLifecycleTests(unittest.TestCase):

    def setUp(self):
        tree = ast.parse(
            Path("funkgateway/integrations/zello_panel.py").read_text(
                encoding="utf-8"
            )
        )

        methods = [
            node for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef)
            and node.name in ("playback_ready", "_audio_worker")
        ]

        assert len(methods) == 2

        self.output = Mock()
        self.output.closed = False
        self.output.active = True

        self.playback = Mock()
        self.playback.__enter__ = Mock(return_value=self.output)
        self.playback.__exit__ = Mock(return_value=False)

        self.factory = Mock(return_value=self.playback)

        self.panel = SimpleNamespace(
            _audio_thread=Mock(),
            _audio_stop=threading.Event(),
            _audio_queue=queue.Queue(),
            _rx_deafened=False,
            _rx_gain_factor=1.0,
            _scale_pcm=lambda pcm, gain: pcm,
            _rx_playback_output=None,
            audioError=Mock(),
        )

        self.panel._audio_thread.is_alive.return_value = True

        namespace = {
            "sys": SimpleNamespace(platform="linux"),
            "queue": queue,
            "NativeAudioOutput": self.factory,
            "get_audio_latency": lambda: SimpleNamespace(
                pacat_latency_ms=lambda: 50
            ),
        }

        exec(
            compile(
                ast.Module(body=methods, type_ignores=[]),
                "<zello-playback>",
                "exec",
            ),
            namespace,
        )

        self.worker = namespace["_audio_worker"]
        self.ready = namespace["playback_ready"]

    def test_ready_output(self):
        self.panel._rx_playback_output = self.output
        self.assertTrue(self.ready(self.panel))

    def test_missing_output(self):
        self.assertFalse(self.ready(self.panel))

    def test_closed_output(self):
        self.panel._rx_playback_output = self.output
        self.output.closed = True
        self.assertFalse(self.ready(self.panel))

    def test_inactive_output(self):
        self.panel._rx_playback_output = self.output
        self.output.active = False
        self.assertFalse(self.ready(self.panel))

    def test_stopped_worker(self):
        self.panel._rx_playback_output = self.output
        self.panel._audio_stop.set()
        self.assertFalse(self.ready(self.panel))

    def test_terminated_worker(self):
        self.panel._rx_playback_output = self.output
        self.panel._audio_thread.is_alive.return_value = False
        self.assertFalse(self.ready(self.panel))

    def test_worker_publishes_output_during_playback(self):
        self.panel._audio_queue.put((48000, b"audio"))

        def write(pcm):
            self.assertIs(
                self.panel._rx_playback_output,
                self.output
            )
            self.assertTrue(self.ready(self.panel))
            self.panel._audio_stop.set()

        self.output.write.side_effect = write

        self.worker(self.panel)

        self.output.write.assert_called_once_with(b"audio")
        self.playback.__exit__.assert_called_once()
        self.assertIsNone(self.panel._rx_playback_output)
        self.panel.audioError.emit.assert_not_called()

    def test_reference_removed_after_write_error(self):
        self.panel._audio_queue.put((48000, b"audio"))
        self.output.write.side_effect = RuntimeError("write failed")

        self.worker(self.panel)

        self.assertIsNone(self.panel._rx_playback_output)
        self.playback.__exit__.assert_called_once()
        self.panel.audioError.emit.assert_called_once_with(
            "write failed"
        )

    def test_reference_removed_after_open_error(self):
        self.playback.__enter__.side_effect = RuntimeError(
            "open failed"
        )

        self.worker(self.panel)

        self.assertIsNone(self.panel._rx_playback_output)
        self.panel.audioError.emit.assert_called_once_with(
            "open failed"
        )

    def test_reference_removed_after_factory_error(self):
        self.factory.side_effect = RuntimeError("factory failed")

        self.worker(self.panel)

        self.assertIsNone(self.panel._rx_playback_output)
        self.panel.audioError.emit.assert_called_once_with(
            "factory failed"
        )


if __name__ == "__main__":
    unittest.main()
