"""Regression tests for the VoIP Rogerbeep routing cache."""

import ast
import unittest

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock


class VoipRogerRouteCacheTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        tree = ast.parse(
            Path("funkgateway/main_window.py").read_text(
                encoding="utf-8"
            )
        )

        names = {
            "_voip_roger_cached_routes",
            "_invalidate_voip_roger_routes",
            "_voip_roger_routed_platforms",
        }

        methods = [
            node for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef)
            and node.name in names
        ]

        assert len(methods) == 3

        namespace = {
            "time": SimpleNamespace(
                monotonic=lambda: 100.0
            )
        }

        exec(
            compile(
                ast.Module(body=methods, type_ignores=[]),
                "<route-cache>",
                "exec"
            ),
            namespace
        )

        cls.cached = staticmethod(
            namespace["_voip_roger_cached_routes"]
        )

        cls.invalidate = staticmethod(
            namespace["_invalidate_voip_roger_routes"]
        )

        cls.routed = staticmethod(
            namespace["_voip_roger_routed_platforms"]
        )

    def setUp(self):
        self.window = Mock()
        self.window._mode.return_value = "gateway"
        self.window.bridge = object()

        self.window.voip_roger_route_cache = (
            frozenset({"mumble_native", "frn"}),
            99.0
        )

        self.window.auto_route.isChecked.return_value = True

    def test_valid_cache(self):
        self.assertEqual(
            self.cached(self.window),
            {"mumble_native", "frn"}
        )

    def test_unknown_cache(self):
        self.window.voip_roger_route_cache = (None, 99.0)
        self.assertIsNone(self.cached(self.window))

    def test_expired_cache(self):
        self.window.voip_roger_route_cache = (
            frozenset({"frn"}), 97.4
        )
        self.assertIsNone(self.cached(self.window))

    def test_validity_boundary(self):
        self.window.voip_roger_route_cache = (
            frozenset({"frn"}), 97.5
        )
        self.assertEqual(
            self.cached(self.window), {"frn"}
        )

    def test_future_timestamp(self):
        self.window.voip_roger_route_cache = (
            frozenset({"frn"}), 101.0
        )
        self.assertIsNone(self.cached(self.window))

    def test_confirmed_empty_routes(self):
        self.window.voip_roger_route_cache = (
            frozenset(), 99.0
        )
        self.assertEqual(
            self.cached(self.window), set()
        )

    def test_gateway_stopped(self):
        self.window.bridge = None
        self.assertIsNone(self.cached(self.window))

    def test_other_operating_modes(self):
        for mode in (
            "pc_user",
            "radio_parrot",
            "voip_parrot",
        ):
            with self.subTest(mode=mode):
                self.window._mode.return_value = mode
                self.assertIsNone(self.cached(self.window))

    def test_manual_routing(self):
        self.window.auto_route.isChecked.return_value = False

        self.assertEqual(
            self.cached(self.window),
            {"mumble_native", "frn"}
        )

    def test_invalidation(self):
        self.invalidate(self.window)

        self.assertEqual(
            self.window.voip_roger_route_cache,
            (None, 0.0)
        )

        self.assertIsNone(self.cached(self.window))

    def test_checkbox_signal_invalidation(self):
        self.invalidate(self.window, False)
        self.assertIsNone(self.cached(self.window))

    def test_repeated_invalidation(self):
        for _ in range(10):
            self.invalidate(self.window)

        self.assertIsNone(self.cached(self.window))

    def test_returned_set_is_independent(self):
        result = self.cached(self.window)
        result.clear()

        self.assertEqual(
            self.cached(self.window),
            {"mumble_native", "frn"}
        )

    def test_no_system_queries_when_reading_cache(self):
        for _ in range(10):
            self.cached(self.window)

        self.window._read_sink_inputs.assert_not_called()
        self.window._funkgateway_sink_id.assert_not_called()

    def test_invalidation_does_not_activate_ptt(self):
        self.invalidate(self.window)

        self.window.set_ptt.assert_not_called()
        self.window._read_sink_inputs.assert_not_called()
        self.window._funkgateway_sink_id.assert_not_called()

    def test_cached_only_missing_data(self):
        self.assertIsNone(
            self.routed(self.window, cached_only=True)
        )

        self.window._read_sink_inputs.assert_not_called()
        self.window._funkgateway_sink_id.assert_not_called()

    def test_cached_only_existing_data(self):
        stream = {
            "sink": "136",
            "mute_known": True,
            "mute": False,
            "corked": False,
        }

        self.window._voip_roger_platform.return_value = "frn"

        result = self.routed(
            self.window,
            streams=[stream],
            sink_id="136",
            cached_only=True,
        )

        self.assertEqual(result, {"frn"})

        self.window._read_sink_inputs.assert_not_called()
        self.window._funkgateway_sink_id.assert_not_called()

    def test_cached_only_missing_sink(self):
        result = self.routed(
            self.window,
            streams=[],
            cached_only=True,
        )

        self.assertIsNone(result)

        self.window._read_sink_inputs.assert_not_called()
        self.window._funkgateway_sink_id.assert_not_called()


if __name__ == "__main__":
    unittest.main()
