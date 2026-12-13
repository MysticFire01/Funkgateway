"""Fail-closed shutdown coordination before external restoration."""

from dataclasses import dataclass


class RestoreShutdownError(RuntimeError):
    """Controlled shutdown could not be confirmed."""


SHUTDOWN_STAGES = (
    "block_transmission",
    "release_ptt",
    "stop_timers",
    "stop_audio",
    "stop_voip",
    "verify_resources",
    "save_configuration",
)


@dataclass(frozen=True)
class ShutdownReport:
    completed: tuple
    failed: tuple

    @property
    def successful(self):
        return (
            not self.failed
            and self.completed == SHUTDOWN_STAGES
        )


class RestoreShutdownCoordinator:
    """Coordinate shutdown without authorizing restoration itself."""

    def __init__(
        self,
        *,
        block_transmission,
        release_ptt,
        stop_timers,
        stop_audio,
        stop_voip,
        verify_resources,
        save_configuration,
    ):
        self._callbacks = {
            "block_transmission": block_transmission,
            "release_ptt": release_ptt,
            "stop_timers": stop_timers,
            "stop_audio": stop_audio,
            "stop_voip": stop_voip,
            "verify_resources": verify_resources,
            "save_configuration": save_configuration,
        }

        if not all(
            callable(callback)
            for callback in self._callbacks.values()
        ):
            raise RestoreShutdownError(
                "Ungueltige Abschaltschnittstelle."
            )

        self._state = "ready"
        self._report = None

    @property
    def state(self):
        return self._state

    @property
    def report(self):
        return self._report

    @property
    def authorization_allowed(self):
        return (
            self._state == "completed"
            and self._report is not None
            and self._report.successful
        )

    def execute(self):
        """Attempt all safety stages exactly once.

        Each callback must explicitly return True after
        verifying its own successful completion.

        Failed stages never authorize restoration.
        """

        if self._state != "ready":
            raise RestoreShutdownError(
                "Abschaltvorgang bereits ausgefuehrt."
            )

        self._state = "running"

        completed = []
        failed = []

        try:
            for name in SHUTDOWN_STAGES:
                # Do not publish configuration after an
                # incomplete or uncertain shutdown.
                if (
                    name == "save_configuration"
                    and failed
                ):
                    failed.append(name)
                    continue

                try:
                    result = self._callbacks[name]()

                    if result is not True:
                        raise RestoreShutdownError(
                            "Abschaltung nicht bestaetigt."
                        )

                    completed.append(name)

                except Exception:
                    # Preserve only fixed stage identifiers.
                    # Never expose credentials or device data.
                    failed.append(name)

            self._report = ShutdownReport(
                completed=tuple(completed),
                failed=tuple(failed),
            )

            self._state = (
                "completed"
                if self._report.successful
                else "failed"
            )

            return self._report

        finally:
            if self._state == "running":
                self._state = "failed"
