"""Strict PTT shutdown for controlled restoration."""

from .ptt import (
    DryPTT,
    SerialPTT,
    CM108PTT,
    GPIOPTT,
)


class PTTShutdownError(RuntimeError):
    """PTT shutdown could not be confirmed."""


SUPPORTED_BACKENDS = (
    DryPTT,
    SerialPTT,
    CM108PTT,
    GPIOPTT,
)


def strict_ptt_shutdown(ptt):
    """Release PTT without suppressing hardware errors.

    This operation must be called only after transmission
    producers have been blocked.

    A successful return confirms the software operations,
    not an independent physical measurement of RF output.
    """

    if ptt is None:
        return "inactive"

    backend = type(ptt)

    if backend not in SUPPORTED_BACKENDS:
        raise PTTShutdownError(
            "Unbekanntes PTT-Verfahren. "
            "Sichere Abschaltung nicht bestaetigt."
        )

    try:
        # Always request the inactive state explicitly.
        # Do not rely on cached software TX state.
        ptt.key(False)

    except Exception:
        raise PTTShutdownError(
            "PTT konnte nicht sicher freigegeben werden."
        ) from None

    try:
        if backend is SerialPTT:
            # Avoid the legacy close() implementation,
            # which suppresses hardware exceptions.
            ptt.ser.close()

            if ptt.ser.is_open:
                raise RuntimeError()

        elif backend is GPIOPTT:
            if ptt.old:
                ptt.line.release()
                ptt.chip.close()

            else:
                ptt.req.release()

        elif backend is CM108PTT:
            # The external command has completed.
            # No persistent device handle is retained.
            pass

        elif backend is DryPTT:
            # No physical hardware is involved.
            pass

    except Exception:
        raise PTTShutdownError(
            "PTT-Geraet konnte nicht sicher "
            "geschlossen werden."
        ) from None

    return "released"


def shutdown_window_ptt(window):
    """Release the active PTT backend and clear confirmed state."""

    ptt = getattr(window, "ptt", None)

    if ptt is None and getattr(window, "tx", False):
        raise PTTShutdownError(
            "Sendezustand ohne zugeordnetes PTT-Geraet."
        )

    result = strict_ptt_shutdown(ptt)

    if result not in ("inactive", "released"):
        raise PTTShutdownError(
            "PTT-Abschaltung nicht bestaetigt."
        )

    # Clear the application state only after successful
    # completion of the strict hardware operation.
    window.ptt = None
    window.tx = False
    window.tx_since = None

    return result
