"""Regression tests for VoIP Rogerbeep stream routing."""

import ast
import unittest

from pathlib import Path
from unittest.mock import Mock


class VoipRogerRoutingTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        tree = ast.parse(
            Path("funkgateway/main_window.py").read_text(
                encoding="utf-8"
            )
        )

        names = {
            "_voip_roger_platform",
            "_voip_roger_routed_platforms",
        }

        methods = [
            node for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef)
            and node.name in names
        ]

        assert len(methods) == 2

        namespace = {}

        exec(
            compile(
                ast.Module(body=methods, type_ignores=[]),
                "<roger-routing>",
                "exec"
            ),
            namespace
        )

        cls.classify = staticmethod(
            namespace["_voip_roger_platform"].__func__
        )

        cls.routed = staticmethod(
            namespace["_voip_roger_routed_platforms"]
        )

    def setUp(self):
        self.window = Mock()
        self.window._funkgateway_sink_id.return_value = "136"
        self.window._read_sink_inputs.return_value = []
        self.window._voip_roger_platform.side_effect = self.classify

    def stream(self, **changes):
        result = {
            "id": "100",
            "sink": "136",
            "appid": "org.funkgateway.mumble_native",
            "app": "FunkGateway-Mumble-RX",
            "media": "FunkGateway-Mumble-RX",
            "binary": "pacat",
            "mute": False,
            "mute_known": True,
            "corked": False,
        }

        result.update(changes)
        return result

    def route(self, *streams):
        self.window._read_sink_inputs.return_value = list(streams)
        return self.routed(self.window)

    def test_native_mumble_id(self):
        self.assertEqual(
            self.classify(self.stream()),
            "mumble_native"
        )

    def test_native_frn_id(self):
        self.assertEqual(
            self.classify(self.stream(
                appid="org.funkgateway.frn"
            )),
            "frn"
        )

    def test_native_zello_id(self):
        self.assertEqual(
            self.classify(self.stream(
                appid="org.funkgateway.zello"
            )),
            "zello"
        )

    def test_native_name_fallback(self):
        for name, platform in (
            ("FunkGateway-Mumble-RX", "mumble_native"),
            ("FunkGateway-FRN-RX", "frn"),
            ("FunkGateway-Zello-RX", "zello"),
        ):
            with self.subTest(platform=platform):
                self.assertEqual(
                    self.classify(self.stream(
                        appid="",
                        app=name,
                        media=name
                    )),
                    platform
                )

    def test_external_mumble(self):
        self.assertEqual(
            self.classify(self.stream(
                appid="",
                app="Mumble",
                binary="mumble"
            )),
            "mumble_external"
        )

    def test_external_teamspeak(self):
        self.assertEqual(
            self.classify(self.stream(
                appid="",
                app="TeamSpeak 3",
                binary="ts3client_linux_amd64"
            )),
            "teamspeak"
        )

    def test_generic_pacat_excluded(self):
        self.assertIsNone(self.classify(self.stream(
            appid="",
            app="pacat",
            media="pacat"
        )))

    def test_internal_helper_excluded(self):
        self.assertIsNone(self.classify(self.stream(
            appid="org.funkgateway.helper",
            app="FunkGateway-Roger",
            binary="paplay"
        )))

    def test_unknown_application(self):
        self.assertIsNone(self.classify(self.stream(
            appid="",
            app="Firefox",
            media="Video",
            binary="firefox"
        )))

    def test_native_stream_on_tx(self):
        self.assertEqual(
            self.route(self.stream()),
            {"mumble_native"}
        )

    def test_multiple_platforms(self):
        self.assertEqual(
            self.route(
                self.stream(),
                self.stream(
                    id="101",
                    appid="org.funkgateway.frn"
                ),
                self.stream(
                    id="102",
                    appid="org.funkgateway.zello"
                )
            ),
            {"mumble_native", "frn", "zello"}
        )

    def test_duplicate_platform(self):
        self.assertEqual(
            self.route(
                self.stream(),
                self.stream(id="101")
            ),
            {"mumble_native"}
        )

    def test_muted_stream_excluded(self):
        self.assertEqual(
            self.route(self.stream(mute=True)),
            set()
        )

    def test_corked_stream_excluded(self):
        self.assertEqual(
            self.route(self.stream(corked=True)),
            set()
        )

    def test_other_sink_excluded(self):
        self.assertEqual(
            self.route(self.stream(sink="52")),
            set()
        )

    def test_unknown_mute_status(self):
        self.assertIsNone(self.route(
            self.stream(mute_known=False)
        ))

    def test_unknown_corked_status(self):
        self.assertIsNone(self.route(
            self.stream(corked=None)
        ))

    def test_unknown_sink(self):
        self.assertIsNone(self.route(
            self.stream(sink="")
        ))

    def test_unknown_active_tx_stream(self):
        self.assertIsNone(self.route(
            self.stream(),
            self.stream(
                id="101",
                appid="",
                app="pacat",
                media="pacat"
            )
        ))

    def test_unknown_muted_tx_stream(self):
        self.assertEqual(
            self.route(
                self.stream(),
                self.stream(
                    id="101",
                    appid="",
                    app="pacat",
                    media="pacat",
                    mute=True
                )
            ),
            {"mumble_native"}
        )

    def test_missing_tx_sink(self):
        self.window._funkgateway_sink_id.return_value = None
        self.assertIsNone(self.route(self.stream()))

    def test_empty_stream_response(self):
        self.assertIsNone(self.route())

    def test_audio_query_failure(self):
        self.window._read_sink_inputs.side_effect = RuntimeError()
        self.assertIsNone(self.routed(self.window))

    def test_unknown_stream_on_other_sink(self):
        self.assertEqual(
            self.route(
                self.stream(),
                self.stream(
                    id="101",
                    sink="52",
                    appid="",
                    app="Firefox",
                    binary="firefox"
                )
            ),
            {"mumble_native"}
        )


if __name__ == "__main__":
    unittest.main()
