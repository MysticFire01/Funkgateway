"""Operating entry points must respect restoration protection."""

import ast
import unittest

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock


METHODS = ('_apply_pc_hardware_port', '_apply_rx_hardware_port', '_ensure_parrot_capture', '_restart_gateway_stack_after_parrot', '_route_voip_clients_for_mode', '_start_pc_mic_monitor', '_watch_pc_hardware_port', '_watch_rx_hardware_port', 'check_for_updates', 'ensure_gateway_sink', 'poll_integrations', 'refresh_pc_moderation', 'tick')


class BackupStartupInterlockTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        source = Path(
            "funkgateway/main_window.py"
        ).read_text(encoding="utf-8")

        tree = ast.parse(source)

        window = next(
            n for n in tree.body
            if isinstance(n, ast.ClassDef)
            and n.name == "MainWindow"
        )

        cls.functions = {}

        for node in window.body:
            if not isinstance(node, ast.FunctionDef):
                continue

            if node.name not in METHODS + (
                "_operating_mode_changed",
            ):
                continue

            node.decorator_list = []
            node.returns = None

            for arg in (
                node.args.posonlyargs
                + node.args.args
                + node.args.kwonlyargs
            ):
                arg.annotation = None

            namespace = {}

            exec(
                compile(
                    ast.Module(
                        body=[node],
                        type_ignores=[],
                    ),
                    "<isolated-method>",
                    "exec",
                ),
                namespace,
            )

            cls.functions[node.name] = namespace[node.name]

    def test_operating_mode_ui_remains_available(self):
        window = SimpleNamespace(
            _restore_transmission_blocked=True,
            _apply_operating_mode_ui=Mock(),
            _apply_simple_widget_visibility=Mock(),
            save_cfg=Mock(),
        )

        self.functions["_operating_mode_changed"](
            window
        )

        window._apply_operating_mode_ui.assert_called_once()
        window._apply_simple_widget_visibility.assert_called_once()
        window.save_cfg.assert_called_once()


def make_test(name):
    def test(self):
        import inspect

        function = self.functions[name]

        window = SimpleNamespace(
            _restore_transmission_blocked=True,
        )

        args = []

        kwargs = {}

        for parameter in list(
            inspect.signature(function).parameters.values()
        )[1:]:
            if parameter.default is not inspect.Parameter.empty:
                continue

            if parameter.kind in (
                inspect.Parameter.POSITIONAL_ONLY,
                inspect.Parameter.POSITIONAL_OR_KEYWORD,
            ):
                args.append(None)

            elif parameter.kind == inspect.Parameter.KEYWORD_ONLY:
                kwargs[parameter.name] = None

        self.assertIsNone(
            function(window, *args, **kwargs)
        )

    return test


for name in METHODS:
    setattr(
        BackupStartupInterlockTests,
        "test_blocked" + name,
        make_test(name),
    )


if __name__ == "__main__":
    unittest.main()
