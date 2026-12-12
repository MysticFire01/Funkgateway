import ast
import unittest
from pathlib import Path


def load_config_methods():
    path = (
        Path(__file__).resolve().parents[1]
        / "funkgateway"
        / "main_window.py"
    )

    tree = ast.parse(path.read_text(encoding="utf-8"))

    names = {"save_cfg", "load_cfg"}

    methods = [
        node for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef)
        and node.name in names
    ]

    assert len(methods) == 2

    def forbidden_write():
        raise AssertionError("Unexpected configuration write")

    namespace = {"ensure_cfg": forbidden_write}

    for method in methods:
        module = ast.Module(body=[method], type_ignores=[])
        exec(
            compile(module, "<config-guard-test>", "exec"),
            namespace
        )

    class TestWindow:
        pass

    for name in names:
        setattr(TestWindow, name, namespace[name])

    return TestWindow


class ConfigLoadingGuardTests(unittest.TestCase):

    def setUp(self):
        self.window = load_config_methods()()

    def test_save_blocked_while_loading(self):
        self.window._config_loading = True
        self.window.save_cfg()

    def test_save_allowed_outside_loading(self):
        self.window._config_loading = False

        with self.assertRaisesRegex(
            AssertionError,
            "Unexpected configuration write"
        ):
            self.window.save_cfg()

    def test_guard_active_during_load(self):
        calls = []

        def implementation():
            calls.append(self.window._config_loading)
            self.window.save_cfg()

        self.window._load_cfg_impl = implementation
        self.window.load_cfg()

        self.assertEqual(calls, [True])
        self.assertFalse(self.window._config_loading)

    def test_recursive_load_blocked(self):
        calls = []

        def implementation():
            calls.append("load")
            self.window.load_cfg()

        self.window._load_cfg_impl = implementation
        self.window.load_cfg()

        self.assertEqual(calls, ["load"])
        self.assertFalse(self.window._config_loading)

    def test_guard_released_after_exception(self):
        def implementation():
            raise ValueError("Simulated loading error")

        self.window._load_cfg_impl = implementation

        with self.assertRaises(ValueError):
            self.window.load_cfg()

        self.assertFalse(self.window._config_loading)

    def test_guard_released_after_early_return(self):
        self.window._load_cfg_impl = lambda: None
        self.window.load_cfg()

        self.assertFalse(self.window._config_loading)

    def test_repeated_loads_allowed(self):
        calls = []
        self.window._load_cfg_impl = lambda: calls.append("load")

        self.window.load_cfg()
        self.window.load_cfg()

        self.assertEqual(calls, ["load", "load"])
        self.assertFalse(self.window._config_loading)


if __name__ == "__main__":
    unittest.main()
