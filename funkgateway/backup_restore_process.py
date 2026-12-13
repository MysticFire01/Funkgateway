"""Controlled external restore process protocol."""

import os
import select
import socket
import time

from .backup_restore_ipc import (
    read_restore_message,
    decode_restore_request,
    RestoreIPCError,
)


READY = b"FGREADY1"
AUTHORIZE = b"FGAPPLY1"
CANCEL = b"FGABORT1"
SUCCESS = b"FGDONE01"
FAILURE = b"FGFAIL01"

TRANSFER_TIMEOUT = 120
SHUTDOWN_TIMEOUT = 120


class RestoreProcessError(RestoreIPCError):
    """External restore could not be safely authorized."""


def open_process_handle(pid):
    """Open a stable Linux process handle."""

    if type(pid) is not int or pid <= 0:
        raise RestoreProcessError(
            "Ungueltige Prozessnummer."
        )

    if not hasattr(os, "pidfd_open"):
        raise RestoreProcessError(
            "Sichere Prozessueberwachung nicht verfuegbar."
        )

    try:
        return os.pidfd_open(pid, 0)

    except OSError:
        raise RestoreProcessError(
            "Prozess konnte nicht sicher ueberwacht werden."
        ) from None


def wait_for_process_exit(pidfd, timeout=SHUTDOWN_TIMEOUT):
    """Wait for termination without relying on reusable PIDs."""

    if type(pidfd) is not int or pidfd < 0:
        raise RestoreProcessError(
            "Ungueltiger Prozessdeskriptor."
        )

    if not 0 < timeout <= SHUTDOWN_TIMEOUT:
        raise RestoreProcessError(
            "Ungueltige Wartezeit."
        )

    try:
        with open(
            f"/proc/self/fdinfo/{pidfd}",
            encoding="ascii",
        ) as stream:
            info = stream.read(4096)

        if not any(
            line.startswith("Pid:")
            for line in info.splitlines()
        ):
            raise RestoreProcessError(
                "Kein gueltiger PID-Dateideskriptor."
            )

        poller = select.poll()
        poller.register(pidfd, select.POLLIN)

        deadline = time.monotonic() + timeout

        while True:
            remaining = deadline - time.monotonic()

            if remaining <= 0:
                return False

            events = poller.poll(
                max(1, int(remaining * 1000))
            )

            for fd, flags in events:
                if fd != pidfd:
                    continue

                if flags & (
                    select.POLLERR | select.POLLNVAL
                ):
                    raise RestoreProcessError(
                        "Prozessueberwachung fehlgeschlagen."
                    )

                if flags & select.POLLIN:
                    return True

    except OSError:
        raise RestoreProcessError(
            "Prozessueberwachung fehlgeschlagen."
        ) from None


def receive_control(stream):
    """Read one complete eight-byte control message."""

    result = bytearray()

    while len(result) < 8:
        chunk = stream.read(8 - len(result))

        if not chunk:
            raise RestoreProcessError(
                "Prozessverbindung ohne Freigabe beendet."
            )

        result.extend(chunk)

    return bytes(result)


def send_control(stream, message):
    """Send one protocol control message."""

    if message not in (
        READY, AUTHORIZE, CANCEL, SUCCESS, FAILURE
    ):
        raise RestoreProcessError(
            "Unbekannte Prozessnachricht."
        )

    remaining = memoryview(message)

    while remaining:
        written = stream.write(remaining)

        if not written:
            raise RestoreProcessError(
                "Prozessnachricht konnte nicht gesendet werden."
            )

        remaining = remaining[written:]

    stream.flush()


def run_restore_protocol(
    connection,
    expected_target,
    parent_pidfd,
    *,
    executor,
    wait_for_exit=wait_for_process_exit,
    timeout=TRANSFER_TIMEOUT,
):
    """Validate, require authorization, then wait for parent exit.

    The caller must supply the actual restoration executor.
    Production integration must install its startup interlock
    before invoking the restoration coordinator.
    """

    if not callable(executor):
        raise RestoreProcessError(
            "Keine Wiederherstellungsausfuehrung vorhanden."
        )

    if not 0 < timeout <= TRANSFER_TIMEOUT:
        raise RestoreProcessError(
            "Ungueltige Uebertragungswartezeit."
        )

    prepared = None

    try:
        connection.settimeout(timeout)

        with connection.makefile(
            "rwb",
            buffering=0,
        ) as stream:
            payload = read_restore_message(stream)

            prepared, options = decode_restore_request(
                payload,
                expected_target,
            )

            del payload

            send_control(stream, READY)

            command = receive_control(stream)

            if command == CANCEL:
                return {
                    "status": "cancelled",
                }

            if command != AUTHORIZE:
                raise RestoreProcessError(
                    "Keine gueltige Wiederherstellungsfreigabe."
                )

        # A closed connection alone is never authorization.
        # The parent must have sent AUTHORIZE explicitly.

        connection.close()

        if not wait_for_exit(
            parent_pidfd,
            SHUTDOWN_TIMEOUT,
        ):
            raise RestoreProcessError(
                "Hauptprogramm wurde nicht vollstaendig beendet."
            )

        result = executor(prepared, **options)

        return {
            "status": "completed",
            "result": result,
        }

    except (TimeoutError, socket.timeout):
        raise RestoreProcessError(
            "Zeitlimit der Prozesskommunikation ueberschritten."
        ) from None

    except OSError:
        raise RestoreProcessError(
            "Private Prozesskommunikation fehlgeschlagen."
        ) from None

    finally:
        prepared = None
        connection.close()
