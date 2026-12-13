"""Regression tests for controlled native connection shutdown."""

import ast
import unittest

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock


def load_methods(filename, names, namespace=None):
    source = Path(filename).read_text(encoding="utf-8")
    tree = ast.parse(source)

    methods = [
        node for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef)
        and node.name in names
    ]

    assert len(methods) == len(names)

    scope = {} if namespace is None else dict(namespace)

    exec(
        compile(
            ast.Module(body=methods, type_ignores=[]),
            filename,
            "exec",
        ),
        scope,
    )

    return scope


class NativeShutdownTests(unittest.TestCase):

    def setUp(self):
        self.timer = Mock()

        self.mumble = load_methods(
            "funkgateway/integrations/mumble_native_panel.py",
            {
                "shutdown_connection",
                "_connect",
                "set_mumble_ptt",
            },
        )

        self.zello = load_methods(
            "funkgateway/integrations/zello_panel.py",
            {
                "shutdown_connection",
                "connect_channel",
                "_discover_connect",
                "_switch_to_favorite",
                "_socket_disconnected",
            },
            {"QTimer": self.timer},
        )

        self.m = SimpleNamespace(

            window=Mock(return_value=SimpleNamespace(
                _restore_transmission_blocked=False,
            )),
            client=Mock(),
            stop_ptt_hotkeys=Mock(),
            _save_settings=Mock(),
        )

        self.z = SimpleNamespace(

            window=Mock(return_value=SimpleNamespace(
                _restore_transmission_blocked=False,
            )),
            _pending_channel_switch="NextChannel",
            _requested_disconnect=False,
            stop_ptt_hotkeys=Mock(),
            disconnect_channel=Mock(),
            _clear_heard_users=Mock(),
            _stop_tx=Mock(),
            _clear_audio=Mock(),
            ptt_btn=Mock(),
            channel_status=Mock(),
            connected=True,
            speaker=Mock(),
            connect_btn=Mock(),
            disconnect_btn=Mock(),
            channel=Mock(),
            _set_status=Mock(),
            _save_directory=Mock(),
            connectedChanged=Mock(),
            talkerChanged=Mock(),
            connect_channel=Mock(),
        )

    def test_mumble_shutdown_flag(self):
        self.mumble["shutdown_connection"](self.m)
        self.assertTrue(self.m._shutdown_requested)

    def test_mumble_hotkeys_stopped(self):
        self.mumble["shutdown_connection"](self.m)
        self.m.stop_ptt_hotkeys.assert_called_once()

    def test_mumble_disconnected(self):
        self.mumble["shutdown_connection"](self.m)
        self.m.client.disconnect.assert_called_once()

    def test_mumble_repeated_shutdown(self):
        for _ in range(2):
            self.mumble["shutdown_connection"](self.m)

        self.m.client.disconnect.assert_called_once()

    def test_mumble_disconnect_even_after_hotkey_error(self):
        self.m.stop_ptt_hotkeys.side_effect = RuntimeError("test")

        with self.assertRaises(RuntimeError):
            self.mumble["shutdown_connection"](self.m)

        self.m.client.disconnect.assert_called_once()

    def test_mumble_connect_blocked_during_shutdown(self):
        self.m._shutdown_requested = True

        self.mumble["_connect"](self.m)

        self.m._save_settings.assert_not_called()
        self.m.client.connect_async.assert_not_called()

    def test_mumble_ptt_blocked_during_shutdown(self):
        self.m._shutdown_requested = True
        self.m.client.connected = True

        self.m.ptt_enabled = Mock()
        self.m.ptt_enabled.isChecked.return_value = True

        self.m.self_mute = Mock()
        self.m.self_mute.isChecked.return_value = False

        self.m.self_deaf = Mock()
        self.m.self_deaf.isChecked.return_value = False

        self.m._server_mute = False
        self.m._server_deaf = False
        self.m.ptt = Mock()
        self.m.window = lambda: SimpleNamespace()

        self.mumble["set_mumble_ptt"](self.m, True)

        self.m.client.set_pc_ptt.assert_called_once_with(False)

    def test_zello_shutdown_flag(self):
        self.zello["shutdown_connection"](self.z)
        self.assertTrue(self.z._shutdown_requested)

    def test_zello_pending_channel_cleared(self):
        self.zello["shutdown_connection"](self.z)
        self.assertEqual(self.z._pending_channel_switch, "")

    def test_zello_explicit_disconnect(self):
        self.zello["shutdown_connection"](self.z)
        self.assertTrue(self.z._requested_disconnect)
        self.z.disconnect_channel.assert_called_once()

    def test_zello_hotkeys_stopped(self):
        self.zello["shutdown_connection"](self.z)
        self.z.stop_ptt_hotkeys.assert_called_once()

    def test_zello_repeated_shutdown(self):
        for _ in range(2):
            self.zello["shutdown_connection"](self.z)

        self.z.disconnect_channel.assert_called_once()

    def test_zello_disconnect_after_hotkey_error(self):
        self.z.stop_ptt_hotkeys.side_effect = RuntimeError("test")

        with self.assertRaises(RuntimeError):
            self.zello["shutdown_connection"](self.z)

        self.z.disconnect_channel.assert_called_once()

    def test_zello_queued_connect_blocked(self):
        self.z._shutdown_requested = True

        self.zello["connect_channel"](self.z)

        self.z._clear_heard_users.assert_not_called()

    def test_zello_discovery_switch_blocked(self):
        self.z._shutdown_requested = True
        self.z._discovery_name = Mock()

        self.zello["_discover_connect"](self.z)

        self.z._discovery_name.assert_not_called()

    def test_zello_favorite_switch_blocked(self):
        self.z._shutdown_requested = True
        self.z.channel_list = Mock()

        self.zello["_switch_to_favorite"](self.z)

        self.z.channel_list.currentItem.assert_not_called()

    def test_zello_disconnect_cannot_schedule_reconnect(self):
        self.z._shutdown_requested = True

        self.zello["_socket_disconnected"](self.z)

        self.timer.singleShot.assert_not_called()
        self.z.channel.setText.assert_not_called()
        self.z._save_directory.assert_not_called()

        self.assertEqual(self.z._pending_channel_switch, "")
        self.assertFalse(self.z.connected)

    def test_zello_normal_channel_switch_preserved(self):
        self.zello["_socket_disconnected"](self.z)

        self.z.channel.setText.assert_called_once_with(
            "NextChannel"
        )

        self.z._save_directory.assert_called_once()

        self.timer.singleShot.assert_called_once_with(
            0, self.z.connect_channel
        )

    def test_zello_disconnect_emits_state(self):
        self.z._shutdown_requested = True

        self.zello["_socket_disconnected"](self.z)

        self.z.connectedChanged.emit.assert_called_once_with(
            False
        )

    def test_main_window_calls_both_shutdown_methods(self):
        source = Path(
            "funkgateway/main_window.py"
        ).read_text(encoding="utf-8")

        tree = ast.parse(source)

        method = next(
            node for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef)
            and node.name == "closeEvent"
        )

        text = ast.get_source_segment(source, method)

        self.assertIn(
            "self.mumble_native_panel.shutdown_connection",
            text,
        )

        self.assertIn(
            "self.zello_panel.shutdown_connection",
            text,
        )

        self.assertLess(
            text.index("self.stop_gateway"),
            text.index("self.mumble_native_panel.shutdown_connection"),
        )

        self.assertLess(
            text.index("self.stop_gateway"),
            text.index("self.zello_panel.shutdown_connection"),
        )


if __name__ == "__main__":
    unittest.main()
