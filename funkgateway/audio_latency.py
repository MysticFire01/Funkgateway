"""Central audio latency configuration for FunkGateway."""

from dataclasses import dataclass, asdict
from threading import RLock


MIN_LATENCY_MS = 10
MAX_LATENCY_MS = 1000
DEFAULT_LATENCY_MS = 60


def _valid_mode(value, allowed, default):
    return value if isinstance(value, str) and value in allowed else default


def _valid_ms(value, default=DEFAULT_LATENCY_MS):
    if isinstance(value, bool):
        return default

    try:
        number = int(value)
    except (TypeError, ValueError, OverflowError):
        return default

    if not MIN_LATENCY_MS <= number <= MAX_LATENCY_MS:
        return default

    return number


@dataclass(frozen=True)
class AudioLatencyConfig:
    """Immutable snapshot of all configurable latency settings."""

    sd_input_mode: str = "low"
    sd_input_ms: int = 60

    sd_output_mode: str = "low"
    sd_output_ms: int = 60

    parec_mode: str = "default"
    parec_ms: int = 60

    pacat_mode: str = "default"
    pacat_ms: int = 60

    @classmethod
    def from_dict(cls, data):
        if not isinstance(data, dict):
            data = {}

        sd_modes = ("low", "high", "custom")
        pulse_modes = ("default", "custom")

        return cls(
            sd_input_mode=_valid_mode(
                data.get("sd_input_mode"), sd_modes, "low"
            ),
            sd_input_ms=_valid_ms(data.get("sd_input_ms")),

            sd_output_mode=_valid_mode(
                data.get("sd_output_mode"), sd_modes, "low"
            ),
            sd_output_ms=_valid_ms(data.get("sd_output_ms")),

            parec_mode=_valid_mode(
                data.get("parec_mode"), pulse_modes, "default"
            ),
            parec_ms=_valid_ms(data.get("parec_ms")),

            pacat_mode=_valid_mode(
                data.get("pacat_mode"), pulse_modes, "default"
            ),
            pacat_ms=_valid_ms(data.get("pacat_ms")),
        )

    def to_dict(self):
        return asdict(self)

    def sounddevice_input(self):
        if self.sd_input_mode == "custom":
            return self.sd_input_ms / 1000.0
        return self.sd_input_mode

    def sounddevice_output(self):
        if self.sd_output_mode == "custom":
            return self.sd_output_ms / 1000.0
        return self.sd_output_mode

    def parec_latency_ms(self):
        if self.parec_mode == "custom":
            return self.parec_ms
        return DEFAULT_LATENCY_MS

    def pacat_latency_ms(self):
        if self.pacat_mode == "custom":
            return self.pacat_ms
        return DEFAULT_LATENCY_MS

    def parec_argument(self):
        return f"--latency-msec={self.parec_latency_ms()}"

    def pacat_argument(self):
        return f"--latency-msec={self.pacat_latency_ms()}"


_lock = RLock()
_current = AudioLatencyConfig()


def get_audio_latency():
    """Return the current immutable configuration snapshot."""
    with _lock:
        return _current


def set_audio_latency(config):
    """Validate and publish settings without restarting audio streams."""
    global _current

    if isinstance(config, AudioLatencyConfig):
        config = config.to_dict()

    validated = AudioLatencyConfig.from_dict(config)

    with _lock:
        _current = validated

    return validated
