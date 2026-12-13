"""Main-window shutdown adapter for controlled restoration."""

from PySide6.QtCore import QTimer

from .backup_ptt_shutdown import (
    shutdown_window_ptt,
)

from .backup_resource_shutdown import (
    ResourceShutdownError,
    unique_resources,
    stop_resource_group,
    stop_audio_component,
)


AUDIO_PROCESS_FIELDS = (
    "id_proc",
    "parrot_beacon_proc",
    "parrot_capture_proc",
    "parrot_proc",
    "pc_mic_monitor_proc",
    "pc_parrot_proc",
    "protection_announcement_proc",
    "roger_proc",
    "voip_parrot_play_proc",
    "voip_parrot_proc",
    "voip_roger_proc",
)


AUDIO_THREAD_FIELDS = (
    "parrot_capture_thread",
    "pc_mic_monitor_thread",
    "voip_parrot_thread",
)


AUDIO_STOP_EVENTS = (
    "parrot_capture_stop",
    "pc_mic_monitor_stop",
    "voip_parrot_stop",
)


class WindowRestoreShutdown:
    """Adapt existing window components to strict shutdown stages.

    This adapter must run on the GUI thread.
    It does not authorize or start a restoration.
    """

    def __init__(self, window):
        self.window = window
        self._processes = ()
        self._threads = ()
        self._timers = ()
        self._audio_components = ()
        self._failures = []

    def _require_interlock(self):
        if getattr(
            self.window,
            "_restore_transmission_blocked",
            False,
        ) is not True:
            raise ResourceShutdownError(
                "Wiederherstellungs-Sendesperre nicht aktiv."
            )

    def block_transmission(self):
        self.window._block_restore_transmission()
        self._require_interlock()
        return True

    def release_ptt(self):
        self._require_interlock()

        result = shutdown_window_ptt(self.window)

        if result not in (
            "inactive",
            "released",
        ):
            raise ResourceShutdownError(
                "PTT-Abschaltung nicht bestaetigt."
            )

        if (
            getattr(self.window, "ptt", None)
            is not None
            or getattr(self.window, "tx", False)
        ):
            raise ResourceShutdownError(
                "PTT-Zustand weiterhin aktiv."
            )

        if hasattr(self.window, "tx_lbl"):
            self.window.tx_lbl.setText("● PTT AUS")

        return True

    def stop_timers(self):
        self._require_interlock()

        self._timers = unique_resources(
            self._timers
            + tuple(
                self.window.findChildren(QTimer)
            )
        )

        stop_resource_group(
            timers=self._timers,
        )

        return True

    def _capture_audio_resources(self):
        window = self.window

        self._processes = unique_resources(
            self._processes
            + tuple(
                getattr(window, name, None)
                for name in AUDIO_PROCESS_FIELDS
            )
        )

        self._threads = unique_resources(
            self._threads
            + tuple(
                getattr(window, name, None)
                for name in AUDIO_THREAD_FIELDS
            )
        )

        self._audio_components = unique_resources(
            self._audio_components
            + tuple(
                getattr(window, name, None)
                for name in (
                    "bridge",
                    "rx_detector",
                )
            )
        )

        for component in self._audio_components:
            self._processes = unique_resources(
                self._processes
                + tuple(
                    getattr(component, name, None)
                    for name in (
                        "proc",
                        "proc_in",
                        "proc_out",
                    )
                )
            )

            self._threads = unique_resources(
                self._threads
                + (
                    getattr(
                        component,
                        "thread",
                        None,
                    ),
                )
            )

    def _attempt(self, name, callback):
        try:
            callback()

        except Exception:
            self._failures.append(name)

    def stop_audio(self):
        self._require_interlock()
        window = self.window

        self._capture_audio_resources()

        # Signal producers before terminating subprocesses.
        for name in AUDIO_STOP_EVENTS:
            event = getattr(window, name, None)

            if event is not None:
                self._attempt(
                    name,
                    event.set,
                )

        self._attempt(
            "invalidate_roger_routes",
            window._invalidate_voip_roger_routes,
        )

        self._attempt(
            "cancel_voip_session",
            lambda: window._cancel_voip_tx_session(
                "Wiederherstellungsabschaltung"
            ),
        )

        self._attempt(
            "stop_pc_monitor",
            window._stop_pc_mic_monitor,
        )

        if (
            getattr(
                window,
                "voip_parrot_running",
                False,
            )
            or getattr(
                window,
                "voip_parrot_proc",
                None,
            ) is not None
            or getattr(
                window,
                "voip_parrot_play_proc",
                None,
            ) is not None
            or getattr(
                window,
                "voip_parrot_thread",
                None,
            ) is not None
        ):
            self._attempt(
                "stop_voip_parrot",
                window.stop_voip_parrot,
            )

        if (
            getattr(
                window,
                "pc_parrot_running",
                False,
            )
            or getattr(
                window,
                "pc_parrot_proc",
                None,
            ) is not None
        ):
            self._attempt(
                "stop_pc_parrot",
                window.stop_pc_parrot,
            )

        self._attempt(
            "stop_parrot_capture",
            window._stop_parrot_capture,
        )

        for component in self._audio_components:
            self._attempt(
                "stop_audio_component",
                lambda component=component:
                    stop_audio_component(component),
            )

        # Include resources created or retained while
        # legacy stop functions were executing.
        self._capture_audio_resources()

        self._attempt(
            "verify_audio_resources",
            lambda: stop_resource_group(
                processes=self._processes,
                threads=self._threads,
            ),
        )

        if self._failures:
            raise ResourceShutdownError(
                "Audio-Abschaltung nicht "
                "vollstaendig bestaetigt."
            )

        return True

    def verify_audio_shutdown(self):
        self._require_interlock()
        self._capture_audio_resources()

        if self._failures:
            raise ResourceShutdownError(
                "Vorheriger Abschaltfehler."
            )

        try:
            for process in self._processes:
                if process.poll() is None:
                    raise RuntimeError()

            for thread in self._threads:
                if thread.is_alive():
                    raise RuntimeError()

            for timer in unique_resources(
                self._timers
                + tuple(
                    self.window.findChildren(QTimer)
                )
            ):
                if timer.isActive():
                    raise RuntimeError()

            if (
                getattr(
                    self.window,
                    "ptt",
                    None,
                ) is not None
                or getattr(
                    self.window,
                    "tx",
                    False,
                )
            ):
                raise RuntimeError()

        except Exception:
            raise ResourceShutdownError(
                "Betriebsressourcen weiterhin aktiv."
            ) from None

        return True
