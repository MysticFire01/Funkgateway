"""Tests for safe reuse of live external Mumble speaker state."""

import ast
import unittest

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock


class LiveMumbleCacheTests(unittest.TestCase):

    def setUp(self):
        path = (
            Path(__file__).resolve().parents[1]
            / "funkgateway" / "main_window.py"
        )

        tree = ast.parse(path.read_text(encoding="utf-8"))

        wanted = {
            "_cache_live_mumble_speakers",
            "_confirmed_voip_speakers_now",
        }

        methods = [
            node for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef)
            and node.name in wanted
        ]

        self.assertEqual(len(methods), 2)

        self.now = 100.0

        namespace = {
            "time": SimpleNamespace(
                monotonic=lambda: self.now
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

        self.window = SimpleNamespace(
            mumble_enabled=SimpleNamespace(
                isChecked=lambda: True
            ),
            mumble_local=Mock(),
            _mumble_roger_context=("gateway", 99.0),
            voip_speaker_cache={
                "mumble_external": ((), 99.0)
            },
        )

        for name in wanted:
            setattr(
                self.window,
                name,
                namespace[name].__get__(self.window)
            )

    def cache(self, speakers):
        self.window._cache_live_mumble_speakers(speakers)

    def state(self):
        return self.window.voip_speaker_cache[
            "mumble_external"
        ]

    def test_remote_speaker(self):
        self.cache(["Remote"])
        self.assertEqual(self.state(), (("Remote",), 100.0))

    def test_local_speaker_excluded(self):
        self.cache(["Gateway"])
        self.assertEqual(self.state(), ((), 100.0))

    def test_local_and_remote_speakers(self):
        self.cache([" GATEWAY ", "Remote"])
        self.assertEqual(self.state(), (("Remote",), 100.0))

    def test_confirmed_silence(self):
        self.cache([])
        self.assertEqual(self.state(), ((), 100.0))

    def test_expired_connection_context(self):
        self.window._mumble_roger_context = ("gateway", 95.0)
        self.cache(["Remote"])
        self.assertEqual(self.state(), (None, 100.0))

    def test_unknown_connection_context(self):
        self.window._mumble_roger_context = (None, 0.0)
        self.cache(["Remote"])
        self.assertEqual(self.state(), (None, 100.0))

    def test_unknown_previous_status(self):
        self.window.voip_speaker_cache["mumble_external"] = (
            None, 99.0
        )
        self.cache(["Remote"])
        self.assertEqual(self.state(), (None, 100.0))

    def test_disabled_module(self):
        self.window.mumble_enabled.isChecked = lambda: False
        self.cache(["Remote"])
        self.assertEqual(self.state(), (None, 100.0))

    def test_invalid_speaker_response(self):
        self.cache(["Remote", None])
        self.assertEqual(self.state(), (None, 100.0))

    def test_live_query_reused(self):
        self.window.mumble_local.talking_users.return_value = [
            "Remote"
        ]

        confirmed, errors = (
            self.window._confirmed_voip_speakers_now(
                {"mumble"}
            )
        )

        self.assertEqual(confirmed, ["Mumble: Remote"])
        self.assertEqual(errors, [])
        self.assertEqual(self.state(), (("Remote",), 100.0))

        self.window.mumble_local.talking_users.assert_called_once()
        self.window.mumble_local.current_context.assert_not_called()
        self.window.mumble_local.is_deaf.assert_not_called()

    def test_query_error_invalidates_context(self):
        self.window.mumble_local.talking_users.side_effect = (
            RuntimeError("D-Bus unavailable")
        )

        confirmed, errors = (
            self.window._confirmed_voip_speakers_now(
                {"mumble"}
            )
        )

        self.assertEqual(confirmed, [])
        self.assertTrue(errors)
        self.assertEqual(self.state(), (None, 100.0))
        self.assertEqual(
            self.window._mumble_roger_context,
            (None, 0.0)
        )


if __name__ == "__main__":
    unittest.main()
