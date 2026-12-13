"""Backup GUI wiring and report formatting tests."""

import ast
import unittest

from pathlib import Path
from unittest.mock import Mock

from funkgateway.backup_messages import (
    format_backup_warning,
    format_backup_report,
)


class BackupGuiIntegrationTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.source = Path(
            "funkgateway/main_window.py"
        ).read_text(encoding="utf-8")

        cls.tree = ast.parse(cls.source)

    def method(self, name):
        return next(
            node for node in ast.walk(self.tree)
            if isinstance(node, ast.FunctionDef)
            and node.name == name
        )

    def method_source(self, name):
        return ast.get_source_segment(
            self.source,
            self.method(name),
        )

    def report(self, **kwargs):
        report = {
            "destination": "/tmp/artificial.fgbackup",
            "file_count": 5,
            "encrypted_size": 1048576,
            "warnings": [],
            "has_zello_credentials": False,
        }

        report.update(kwargs)
        return report

    def test_successful_report(self):
        message = format_backup_report(self.report())

        self.assertIn("erstellt", message)
        self.assertIn("Archivbestandteile: 5", message)
        self.assertIn("1.00 MiB", message)

    def test_report_contains_destination(self):
        message = format_backup_report(self.report())

        self.assertIn(
            "/tmp/artificial.fgbackup",
            message,
        )

    def test_zello_not_included(self):
        message = format_backup_report(self.report())

        self.assertIn(
            "Zello-Zugangsdaten: nicht enthalten",
            message,
        )

    def test_requested_zello_missing_message(self):
        message = format_backup_report(
            self.report(
                zello_requested=True,
                has_zello_credentials=False,
            )
        )

        self.assertIn(
            "keine gespeicherten Zello-Zugangsdaten",
            message,
        )
        self.assertIn(
            "erfolgreich erstellt",
            message,
        )

    def test_zello_included(self):
        message = format_backup_report(
            self.report(has_zello_credentials=True)
        )

        self.assertIn(
            "Zello-Zugangsdaten: enthalten",
            message,
        )

    def test_missing_asset_warning(self):
        message = format_backup_warning({
            "config": "config.json",
            "field": "banner_path",
            "reason": "missing",
        })

        self.assertIn("Datei nicht gefunden", message)
        self.assertIn("banner_path", message)

    def test_expired_certificate_warning(self):
        message = format_backup_warning({
            "category": "certificate",
            "name": "test",
            "reason": "certificate_expired",
        })

        self.assertIn("Zertifikat abgelaufen", message)

    def test_unknown_warning(self):
        message = format_backup_warning({
            "reason": "unexpected",
        })

        self.assertIn(
            "Unbekannter Sicherungshinweis",
            message,
        )

    def test_warning_display_limit(self):
        warnings = [
            {"reason": "missing"}
            for _ in range(25)
        ]

        message = format_backup_report(
            self.report(warnings=warnings)
        )

        self.assertIn("Hinweise (25)", message)
        self.assertIn("Weitere Hinweise: 5", message)

    def test_unrelated_secrets_not_displayed(self):
        message = format_backup_report(
            self.report(
                password="artificial-password",
                token="artificial-token",
            )
        )

        self.assertNotIn(
            "artificial-password", message
        )

        self.assertNotIn(
            "artificial-token", message
        )

    def test_maintenance_button_connected(self):
        source = self.method_source("build_setup")

        self.assertIn(
            "self.export_encrypted_backup", source
        )

        self.assertIn(
            "JSON-Export (unverschlüsselt)", source
        )

    def test_snapshot_passed_to_worker(self):
        source = self.method_source(
            "export_encrypted_backup"
        )

        self.assertIn(
            "collect_backup_snapshot(", source
        )

        self.assertIn(
            "snapshot=snapshot", source
        )

        self.assertLess(
            source.index("self.save_cfg()"),
            source.index("collect_backup_snapshot("),
        )

    def test_worker_finished_connected(self):
        source = self.method_source(
            "export_encrypted_backup"
        )

        self.assertIn(
            "worker.finished.connect(", source
        )

        self.assertIn(
            "self._backup_export_finished", source
        )

    def test_shutdown_guard_executes(self):
        node = self.method("closeEvent")

        guard = next(
            statement for statement in node.body
            if isinstance(statement, ast.If)
            and "_backup_export_busy" in ast.unparse(
                statement.test
            )
        )

        fragment = ast.Module(
            body=[
                ast.FunctionDef(
                    name="check",
                    args=node.args,
                    body=[guard],
                    decorator_list=[],
                    type_params=[],
                )
            ],
            type_ignores=[],
        )

        namespace = {}

        exec(
            compile(
                ast.fix_missing_locations(fragment),
                "<shutdown-guard>",
                "exec",
            ),
            namespace,
        )

        window = Mock()
        window._backup_export_busy = True

        event = Mock()

        namespace["check"](window, event)

        event.ignore.assert_called_once()
        event.accept.assert_not_called()

    def test_custom_keyring_guard(self):
        source = self.method_source(
            "export_encrypted_backup"
        )

        self.assertIn(
            "allow_zello=(CFG_DIR == standard_target)",
            source,
        )

    def test_finished_handler_checks_worker_state(self):
        source = self.method_source(
            "_backup_export_finished"
        )

        self.assertIn(
            "worker.isRunning()", source
        )

        self.assertIn(
            "worker.deleteLater()", source
        )


if __name__ == "__main__":
    unittest.main()
