"""Bounded shutdown and verification of background resources."""

import subprocess
import threading
import math


class ResourceShutdownError(RuntimeError):
    """Background resource shutdown could not be confirmed."""


def _validate_timeout(timeout):
    if (
        type(timeout) not in (int, float)
        or not math.isfinite(timeout)
        or not 0 < timeout <= 10
    ):
        raise ResourceShutdownError(
            "Ungueltige Abschaltwartezeit."
        )


def stop_process(process, *, timeout=2.0):
    """Terminate a subprocess and confirm that it has exited."""

    _validate_timeout(timeout)

    if process is None:
        return "inactive"

    try:
        if process.poll() is not None:
            return "already_stopped"

        process.terminate()

        try:
            process.wait(timeout=timeout)

        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=timeout)

        if process.poll() is None:
            raise RuntimeError()

    except Exception:
        raise ResourceShutdownError(
            "Hintergrundprozess konnte nicht "
            "sicher beendet werden."
        ) from None

    return "stopped"


def wait_for_thread(thread, *, timeout=2.0):
    """Confirm that a previously stopped worker has terminated."""

    _validate_timeout(timeout)

    if thread is None:
        return "inactive"

    try:
        if not thread.is_alive():
            return "already_stopped"

        if thread is threading.current_thread():
            raise RuntimeError()

        thread.join(timeout=timeout)

        if thread.is_alive():
            raise RuntimeError()

    except Exception:
        raise ResourceShutdownError(
            "Hintergrundthread konnte nicht "
            "sicher beendet werden."
        ) from None

    return "stopped"


def stop_timer(timer):
    """Stop a Qt timer and verify its inactive state."""

    if timer is None:
        return "inactive"

    try:
        timer.stop()

        if timer.isActive():
            raise RuntimeError()

    except Exception:
        raise ResourceShutdownError(
            "Timer konnte nicht sicher "
            "gestoppt werden."
        ) from None

    return "stopped"


def unique_resources(resources):
    """Keep live references and deduplicate by identity."""

    seen = set()
    result = []

    for resource in resources:
        if resource is None:
            continue

        identity = id(resource)

        if identity in seen:
            continue

        seen.add(identity)
        result.append(resource)

    return tuple(result)


def stop_resource_group(
    *,
    processes=(),
    threads=(),
    timers=(),
    timeout=2.0,
):
    """Attempt all requested shutdown operations.

    Threads must already have received their stop signals.
    No successful result is returned if any operation fails.
    """

    _validate_timeout(timeout)

    processes = unique_resources(processes)
    threads = unique_resources(threads)
    timers = unique_resources(timers)

    failures = []

    result = {
        "processes": 0,
        "threads": 0,
        "timers": 0,
    }

    for timer in timers:
        try:
            stop_timer(timer)
            result["timers"] += 1

        except Exception:
            failures.append("timer")

    for process in processes:
        try:
            stop_process(
                process,
                timeout=timeout,
            )

            result["processes"] += 1

        except Exception:
            failures.append("process")

    for thread in threads:
        try:
            wait_for_thread(
                thread,
                timeout=timeout,
            )

            result["threads"] += 1

        except Exception:
            failures.append("thread")

    if failures:
        raise ResourceShutdownError(
            f"{len(failures)} Hintergrundressourcen "
            "konnten nicht sicher beendet werden."
        )

    return result


def stop_audio_component(component, *, timeout=2.0):
    """Stop AudioBridge or RxActivityDetector and verify resources."""

    _validate_timeout(timeout)

    if component is None:
        return {
            "processes": 0,
            "threads": 0,
            "timers": 0,
        }

    # Legacy stop methods may discard their own references.
    # Retain them independently before requesting shutdown.
    processes = unique_resources(
        getattr(component, name, None)
        for name in (
            "proc",
            "proc_in",
            "proc_out",
        )
    )

    threads = unique_resources(
        (getattr(component, "thread", None),)
    )

    stop_failed = False

    try:
        component.stop()

    except Exception:
        stop_failed = True

    # Include any references still exposed after stop().
    processes = unique_resources(
        processes + tuple(
            getattr(component, name, None)
            for name in (
                "proc",
                "proc_in",
                "proc_out",
            )
        )
    )

    threads = unique_resources(
        threads + (
            getattr(component, "thread", None),
        )
    )

    result = stop_resource_group(
        processes=processes,
        threads=threads,
        timeout=timeout,
    )

    if stop_failed:
        raise ResourceShutdownError(
            "Audio-Abschaltung meldete einen Fehler."
        )

    return result
