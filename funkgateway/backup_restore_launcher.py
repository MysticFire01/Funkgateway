"""Launch a private external restore process."""

import os
import socket
import subprocess
import sys

from pathlib import Path

from .backup_restore_ipc import (
    encode_restore_request,
    write_restore_message,
)

from .backup_restore_process import (
    READY,
    AUTHORIZE,
    CANCEL,
    TRANSFER_TIMEOUT,
    RestoreProcessError,
    open_process_handle,
    receive_control,
)


class RestoreProcessSession:
    """Own the private connection until authorization or cancellation."""

    def __init__(self, process, connection):
        self.process = process
        self._connection = connection
        self.state = "ready"

    def _require_ready(self):
        if self.state != "ready":
            raise RestoreProcessError(
                "Wiederherstellungsprozess nicht bereit."
            )

    def _close_connection(self):
        connection = self._connection
        self._connection = None

        if connection is not None:
            connection.close()

    def authorize(self):
        """Send explicit authorization only once."""

        self._require_ready()

        self.state = "authorization_pending"

        try:
            self._connection.sendall(AUTHORIZE)
            self.state = "authorized"

        finally:
            self._close_connection()

    def cancel(self):
        """Cancel before authorization and wait for helper exit."""

        self._require_ready()
        self.state = "cancelled"

        try:
            self._connection.sendall(CANCEL)

        finally:
            self._close_connection()

        return self.process.wait(timeout=10)

    def disconnect(self):
        """Close without authorizing the restore."""

        self._require_ready()
        self.state = "disconnected"

        self._close_connection()


def launch_restore_probe(prepared, options):
    """Start an isolated helper in non-writing test mode."""

    return _launch_restore_process(
        prepared,
        options,
        mode="--probe",
    )


def launch_restore_process(prepared, options):
    """Prepare a real restore without authorizing execution."""

    return _launch_restore_process(
        prepared,
        options,
        mode="--restore",
    )


def _launch_restore_process(prepared, options, *, mode):
    """Start the selected private helper process."""

    if mode not in ("--probe", "--restore", "--restore-ui"):
        raise RestoreProcessError(
            "Ungueltiger Hilfsprozessmodus."
        )

    parent = None
    child = None
    parent_pidfd = None
    process = None

    try:
        # Encoding must be inside the protected error boundary.
        payload = encode_restore_request(
            prepared,
            options,
        )

        parent, child = socket.socketpair()

        parent_pidfd = open_process_handle(
            os.getpid()
        )

        parent.settimeout(TRANSFER_TIMEOUT)

        project_root = (
            Path(__file__).resolve().parent.parent
        )

        process = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "funkgateway.backup_restore_helper",
                mode,
                str(child.fileno()),
                str(parent_pidfd),
                str(prepared.target),
            ],
            cwd=str(project_root),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            pass_fds=(
                child.fileno(),
                parent_pidfd,
            ),
            start_new_session=True,
        )

        child.close()
        child = None

        os.close(parent_pidfd)
        parent_pidfd = None

        with parent.makefile(
            "rwb",
            buffering=0,
        ) as stream:
            write_restore_message(
                stream,
                payload,
            )

            del payload

            response = receive_control(stream)

        if response != READY:
            raise RestoreProcessError(
                "Hilfsprozess nicht bereit."
            )

        if process.poll() is not None:
            raise RestoreProcessError(
                "Hilfsprozess vorzeitig beendet."
            )

        session = RestoreProcessSession(
            process,
            parent,
        )

        parent = None

        return session

    except Exception:
        if parent is not None:
            parent.close()
            parent = None

        # No authorization has been sent here.
        if process is not None:
            try:
                process.wait(timeout=3)

            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)

        raise RestoreProcessError(
            "Externer Wiederherstellungsprozess "
            "konnte nicht sicher vorbereitet werden."
        ) from None

    finally:
        if parent is not None:
            parent.close()

        if child is not None:
            child.close()

        if parent_pidfd is not None:
            os.close(parent_pidfd)


def launch_restore_ui_process(prepared, options):
    """Run restoration with a user-facing completion message."""
    return _launch_restore_process(
        prepared,
        options,
        mode="--restore-ui",
    )
