import ast
import unittest

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
import inspect


TARGETS = {'funkgateway/integrations/frn_panel.py': ('FrnPanel', ('connect_frn', '_reconnect_pending_room')), 'funkgateway/integrations/mumble_native_panel.py': ('MumbleNativePanel', ('_connect',)), 'funkgateway/integrations/zello_panel.py': ('ZelloPanel', ('connect_channel', '_discover_connect', '_switch_to_favorite'))}


class BackupVoipStartInterlockTests(unittest.TestCase):

    def test_connections_blocked(self):
        for filename, (class_name, names) in TARGETS.items():
            source = Path(filename).read_text(encoding="utf-8")
            tree = ast.parse(source)

            cls = next(
                n for n in tree.body
                if isinstance(n, ast.ClassDef)
                and n.name == class_name
            )

            for node in cls.body:
                if not isinstance(node, ast.FunctionDef):
                    continue

                if node.name not in names:
                    continue

                with self.subTest(method=node.name):
                    # Only execute the newly inserted guard,
                    # never the actual connection implementation.
                    body = list(node.body)

                    if (
                        isinstance(body[0], ast.Expr)
                        and isinstance(body[0].value, ast.Constant)
                        and isinstance(body[0].value.value, str)
                    ):
                        body.pop(0)

                    node.body = body[:2] + [
                        ast.Raise(
                            exc=ast.Call(
                                func=ast.Name(
                                    id="AssertionError",
                                    ctx=ast.Load(),
                                ),
                                args=[],
                                keywords=[],
                            ),
                            cause=None,
                        )
                    ]

                    node.decorator_list = []
                    node.returns = None

                    for arg in (
                        node.args.posonlyargs
                        + node.args.args
                        + node.args.kwonlyargs
                    ):
                        arg.annotation = None

                    namespace = {}

                    isolated = ast.fix_missing_locations(
                        ast.Module(
                            body=[node],
                            type_ignores=[],
                        )
                    )

                    exec(
                        compile(isolated, "<guard>", "exec"),
                        namespace,
                    )

                    function = namespace[node.name]

                    panel = SimpleNamespace(
                        window=Mock(return_value=SimpleNamespace(
                            _restore_transmission_blocked=True
                        ))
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
                        function(panel, *args, **kwargs)
                    )

                    panel.window.assert_called_once()


if __name__ == "__main__":
    unittest.main()
