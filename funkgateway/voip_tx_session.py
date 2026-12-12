"""Independent state machine for VoIP-to-RF transmission sessions."""

from dataclasses import dataclass, field
from typing import Optional


@dataclass
class VoipTxSession:
    generation: int = 0
    phase: str = "idle"
    platforms: set[str] = field(default_factory=set)
    started_at: Optional[float] = None
    deadline: Optional[float] = None
    audio_active: bool = False
    roger_started: bool = False

    @property
    def active(self) -> bool:
        return self.phase != "idle"

    def reset(self) -> None:
        self.generation += 1
        self.phase = "idle"
        self.platforms.clear()
        self.roger_started = False
        self.started_at = None
        self.deadline = None
        self.audio_active = False

    def begin(self, platforms, now: float) -> None:
        self.reset()
        self.platforms.update(platforms)
        self.started_at = now
        self.audio_active = True
        self.phase = "speech"

    def resume(self, platforms, *, confirmed_audio=True) -> bool:
        if not self.active:
            return False

        self.generation += 1

        if confirmed_audio:
            self.roger_started = False

        self.platforms.update(platforms)
        self.audio_active = True
        self.deadline = None
        self.phase = "speech"
        return True

    def silence(self) -> None:
        self.audio_active = False

    def wait_for_roger(self, now: float, delay_ms: int) -> bool:
        if self.phase != "speech" or self.audio_active:
            return False

        self.phase = "waiting"
        self.deadline = now + max(0, delay_ms) / 1000.0
        return True

    def due(self, now: float) -> bool:
        return (
            self.phase in ("waiting", "tail")
            and self.deadline is not None
            and now >= self.deadline
        )

    def start_roger(self) -> bool:
        if self.phase != "waiting" or self.audio_active:
            return False

        if self.roger_started:
            return False

        self.roger_started = True
        self.phase = "roger"
        self.deadline = None
        return True

    def finish_roger(self, now: float, tail_ms: int) -> bool:
        if self.phase != "roger":
            return False

        self.phase = "tail"
        self.deadline = now + max(0, tail_ms) / 1000.0
        return True

    def valid_generation(self, token: int) -> bool:
        return self.active and token == self.generation
