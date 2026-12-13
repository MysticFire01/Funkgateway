#!/usr/bin/env python3
"""FunkGateway program entry point."""

import sys

from pathlib import Path
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QMessageBox

from funkgateway.constants import (
    APP_NAME,
    CFG_DIR,
    CONFIG_DIR_OVERRIDE,
)

from funkgateway.config_permissions import (
    ConfigPermissionError,
    prepare_config_directory,
)

from funkgateway.backup_mumble_settings import (
    migrate_mumble_settings,
)

from funkgateway.backup_recovery import (
    BackupRecoveryError,
    recover_locked_configuration,
)

from funkgateway.config_lock import (
    ConfigLock,
    ConfigLockBusy,
    ConfigLockError,
)


# Keep the acquired descriptor alive until the process exits.
_application_config_lock = None


from funkgateway.backup_startup_guard import (
    startup_guard_active,
)


def _run_guarded_startup(target, lock):
    """Open the hardware-free review without normal initialization."""

    from funkgateway.backup_guard_dialog import (
        BackupGuardDialog,
    )

    dialog = BackupGuardDialog(
        target,
        lock,
    )

    dialog.exec()


def main():
    global _application_config_lock

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setDesktopFileName("funkgateway-ui")

    icon_path = Path(__file__).resolve().parent / "funkgateway.png"

    if icon_path.exists():
        app.setWindowIcon(QIcon(str(icon_path)))

    lock = ConfigLock(CFG_DIR)

    try:
        prepare_config_directory(
            CFG_DIR,
            custom=bool(CONFIG_DIR_OVERRIDE),
        )

        lock.acquire()

    except ConfigLockBusy:
        QMessageBox.warning(
            None,
            "FunkGateway wird bereits ausgefuehrt",
            "Diese FunkGateway-Konfiguration wird bereits "
            "von einer anderen Instanz verwendet."
            + chr(10) * 2
            + "Bitte beenden Sie die andere Instanz, "
            "bevor Sie FunkGateway erneut starten.",
        )

        return 2

    except (ConfigLockError, ConfigPermissionError) as exc:
        QMessageBox.critical(
            None,
            "Konfigurationssperre",
            "FunkGateway kann nicht sicher gestartet werden."
            + chr(10) * 2
            + str(exc),
        )

        return 3

    _application_config_lock = lock

    try:
        recovery = recover_locked_configuration(
            CFG_DIR,
            lock,
        )

        status = recovery["status"]

        if status not in (
            "clean",
            "committed",
            "rolled_back",
        ):
            raise BackupRecoveryError(
                "Unbekannter Wiederanlaufzustand."
            )

    except BackupRecoveryError as exc:
        QMessageBox.critical(
            None,
            "Wiederherstellung nicht abgeschlossen",
            "FunkGateway kann nicht sicher gestartet werden."
            + chr(10) * 2
            + "Eine unterbrochene Wiederherstellung konnte "
            "nicht sicher abgeschlossen werden."
            + chr(10) * 2
            + str(exc)
            + chr(10) * 2
            + "Bitte bewahren Sie das Transaktionsprotokoll "
            "und die lokalen Ruecksetzkopien auf.",
        )

        return 4

    except Exception:
        QMessageBox.critical(
            None,
            "Fehler bei der Wiederanlaufpruefung",
            "Die Konfiguration konnte nicht sicher "
            "ueberprueft werden."
            + chr(10) * 2
            + "Der Programmstart wurde aus "
            "Sicherheitsgruenden abgebrochen.",
        )

        return 4

    if status == "rolled_back":
        QMessageBox.information(
            None,
            "Wiederherstellung zurueckgesetzt",
            "Eine unterbrochene Wiederherstellung wurde erkannt."
            + chr(10) * 2
            + "Der vorherige Konfigurationszustand wurde "
            "wiederhergestellt."
            + chr(10) * 2
            + "Die lokale Sicherheitssicherung bleibt erhalten.",
        )

    elif status == "committed":
        QMessageBox.information(
            None,
            "Wiederherstellung abgeschlossen",
            "Eine bereits abgeschlossene Wiederherstellung "
            "wurde erkannt."
            + chr(10) * 2
            + "Die uebernommene Konfiguration bleibt erhalten.",
        )

    # Restoration safety interlock: never initialize the
    # normal application while operating approval is pending.
    try:
        guarded = startup_guard_active(CFG_DIR)

        if type(guarded) is not bool:
            raise RuntimeError(
                "Invalid startup guard state"
            )


    except Exception:
        QMessageBox.critical(
            None,
            "FunkGateway – Startsicherung",
            "Der Sicherheitszustand konnte nicht sicher "
            "geprüft oder geöffnet werden. "
            "Der normale Programmstart bleibt gesperrt.",
        )
        return 6

    try:
        migration = migrate_mumble_settings(
            CFG_DIR,
            custom=bool(CONFIG_DIR_OVERRIDE),
        )

        if migration not in (
            "existing",
            "migrated",
            "custom",
        ):
            raise RuntimeError(
                "Unbekannter Migrationszustand."
            )

    except Exception:
        QMessageBox.critical(
            None,
            "Mumble-Konfigurationsmigration",
            "Die nativen Mumble-Einstellungen konnten "
            "nicht sicher vorbereitet werden."
            + chr(10) * 2
            + "Der Programmstart wurde abgebrochen. "
            "Die bisherigen Mumble-Einstellungen "
            "bleiben erhalten.",
        )

        return 5

    # Import the main window only after acquiring the configuration lock.
    # This prevents its initialization in a competing process.
    from funkgateway.main_window import MainWindow

    if guarded:
        try:
            win = MainWindow(restored_startup=True)
        except Exception:
            QMessageBox.critical(
                None,
                "FunkGateway – Startsicherung",
                "Die geschützte Benutzeroberfläche konnte "
                "nicht geöffnet werden. "
                "Der Betrieb bleibt gesperrt."
            )
            return 6
    else:
        win = MainWindow()

    if guarded:
        from PySide6.QtCore import QTimer
        from funkgateway.backup_startup_guard import (
            release_startup_guard,
        )

        def release_restored_operation():
            if not getattr(win, "_restored_startup", False):
                return False

            try:
                if getattr(win, "_config_loading", False):
                    raise RuntimeError()

                win.save_cfg()

                settings = win.mumble_native_panel.settings if (
                    hasattr(win, "mumble_native_panel")
                    and hasattr(win.mumble_native_panel, "settings")
                ) else None

                if settings is not None:
                    settings.sync()

                release_startup_guard(
                    CFG_DIR,
                    _application_config_lock,
                    confirmed=True,
                )

            except Exception:
                QMessageBox.warning(
                    win,
                    "Betriebsfreigabe",
                    "Die Einstellungen konnten nicht sicher "
                    "freigegeben werden. Der Betrieb bleibt gesperrt."
                )
                return False

            win.restore_release_btn.setEnabled(False)
            win.restore_release_btn.setText("Freigegeben")

            win.restore_notice_text.setText(
                "Betrieb freigegeben – "
                "bitte FunkGateway neu starten."
            )


            answer = QMessageBox(win)
            answer.setIcon(QMessageBox.Information)
            answer.setWindowTitle("Betrieb freigegeben")
            answer.setText(
                "Ihre Einstellungen wurden freigegeben."
            )
            answer.setInformativeText(
                "Damit alle Funktionen wieder zur Verfügung "
                "stehen, muss FunkGateway einmal neu "
                "gestartet werden.\n\n"
                "Ein Neustart des Computers ist nicht "
                "erforderlich.\n\n"
                "Möchten Sie FunkGateway jetzt schließen?"
            )

            close_now = answer.addButton(
                "Jetzt schließen",
                QMessageBox.AcceptRole,
            )

            later = answer.addButton(
                "Später schließen",
                QMessageBox.RejectRole,
            )

            answer.setDefaultButton(close_now)
            answer.setEscapeButton(later)
            answer.exec()

            if answer.clickedButton() is close_now:
                QTimer.singleShot(0, win.close)

            return True

        win._restore_release_callback = (
            release_restored_operation
        )

        QTimer.singleShot(
            0,
            win._show_restore_release_dialog,
        )

    if icon_path.exists():
        win.setWindowIcon(QIcon(str(icon_path)))

    win.show()

    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
