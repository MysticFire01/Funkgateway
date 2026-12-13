"""Independent helper for controlled external restoration."""

import os
import socket
import sys

from pathlib import Path

from .backup_restore_process import (
    run_restore_protocol,
    RestoreProcessError,
)


EXIT_SUCCESS = 0
EXIT_FAILURE = 1
EXIT_CANCELLED = 3


def _check_parent_handle(pidfd):
    """Ensure the inherited pidfd refers to our actual parent."""

    with open(
        f"/proc/self/fdinfo/{pidfd}",
        encoding="ascii",
    ) as stream:
        lines = stream.read(4096).splitlines()

    values = [
        line.split(":", 1)[1].strip()
        for line in lines
        if line.startswith("Pid:")
    ]

    if (
        len(values) != 1
        or int(values[0]) != os.getppid()
    ):
        raise RestoreProcessError(
            "Ungueltige Elternprozess-Zuordnung."
        )


def _probe_executor(prepared, **options):
    """Exercise the protocol without changing configuration files."""

    return {
        "probe": True,
        "file_count": len(prepared.files),
    }


def _restore_executor(prepared, **options):
    """Execute real restoration with mandatory startup protection."""

    from .backup_coordinator import (
        execute_prepared_restore,
    )

    if "require_startup_review" in options:
        raise RestoreProcessError(
            "Startsicherung darf nicht extern veraendert werden."
        )

    result = execute_prepared_restore(
        prepared,
        require_startup_review=True,
        **options,
    )

    if result.get("startup_review_required") is not True:
        raise RestoreProcessError(
            "Startsicherung nicht bestaetigt."
        )

    return result


def _main(argv=None):
    if argv is None:
        argv = sys.argv[1:]

    if (
        len(argv) != 4
        or argv[0] not in ("--probe", "--restore")
    ):
        return EXIT_FAILURE

    executor = (
        _probe_executor
        if argv[0] == "--probe"
        else _restore_executor
    )

    connection = None
    pidfd = None

    try:
        socket_fd = int(argv[1])
        pidfd = int(argv[2])
        target = Path(argv[3])

        if (
            socket_fd < 3
            or pidfd < 3
            or socket_fd == pidfd
        ):
            pidfd = None

            return EXIT_FAILURE

        connection = socket.socket(
            fileno=socket_fd
        )

        _check_parent_handle(pidfd)

        result = run_restore_protocol(
            connection,
            target,
            pidfd,
            executor=executor,
        )

        if result["status"] == "completed":
            return EXIT_SUCCESS

        if result["status"] == "cancelled":
            return EXIT_CANCELLED

        return EXIT_FAILURE

    except Exception:
        # Never expose configuration contents or credentials.
        return EXIT_FAILURE

    finally:
        if connection is not None:
            connection.close()

        if pidfd is not None:
            try:
                os.close(pidfd)
            except OSError:
                pass


def _show_restore_result(exit_code):
    """Display the actual helper result after the parent has exited."""
    from PySide6.QtWidgets import QApplication, QMessageBox

    app = QApplication.instance() or QApplication(
        ["FunkGateway-Wiederherstellung"]
    )

    if exit_code == EXIT_SUCCESS:
        QMessageBox.information(
            None,
            "Wiederherstellung abgeschlossen",
            "Ihre Einstellungen wurden erfolgreich "
            "wiederhergestellt.\n\n"
            "Sie können FunkGateway jetzt erneut starten.\n\n"
            "Ein Neustart des Computers ist nicht erforderlich."
        )

    else:
        QMessageBox.warning(
            None,
            "Wiederherstellung fehlgeschlagen",
            "Die Wiederherstellung konnte nicht vollständig "
            "bestätigt werden.\n\n"
            "Bitte starten Sie FunkGateway erneut. "
            "Die vorhandenen Einstellungen und der "
            "Wiederherstellungszustand werden beim Start geprüft."
        )


def main(argv=None):
    """Keep headless tests separate from interactive restoration."""
    import select

    arguments = list(
        sys.argv[1:] if argv is None else argv
    )

    if not arguments or arguments[0] != "--restore-ui":
        return _main(arguments)

    if len(arguments) != 4:
        return EXIT_FAILURE

    monitor = None

    try:
        # Keep an independent handle for the result check.
        monitor = os.dup(int(arguments[2]))

        arguments[0] = "--restore"
        result = _main(arguments)

        poller = select.poll()
        poller.register(monitor, select.POLLIN)

        parent_exited = any(
            flags & select.POLLIN
            for _, flags in poller.poll(0)
        )

        if parent_exited and result != EXIT_CANCELLED:
            try:
                _show_restore_result(result)
            except Exception:
                # A display failure must not change the
                # actual restoration result.
                pass

        return result

    except Exception:
        return EXIT_FAILURE

    finally:
        if monitor is not None:
            os.close(monitor)



if __name__ == "__main__":
    sys.exit(main())
