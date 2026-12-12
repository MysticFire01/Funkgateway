"""Independent native PulseAudio/PipeWire playback instances."""

import os
import select
import shutil
import subprocess
import threading
import time

from funkgateway.audio_latency import get_audio_latency


class NativeAudioOutput:
    """Named PCM playback stream with independent process ownership."""

    STREAM_NAMES = {
        "mumble_native": "FunkGateway-Mumble-RX",
        "frn": "FunkGateway-FRN-RX",
        "zello": "FunkGateway-Zello-RX",
    }

    def __init__(
        self,
        platform,
        samplerate=48000,
        device="@DEFAULT_SINK@",
        latency_ms=None,
        write_timeout_ms=500,
    ):
        if platform not in self.STREAM_NAMES:
            raise ValueError(f"Unknown audio platform: {platform}")

        self.platform = platform
        self.samplerate = int(samplerate)
        self.device = str(device or "@DEFAULT_SINK@")
        self.latency_ms = (
            get_audio_latency().pacat_latency_ms()
            if latency_ms is None
            else int(latency_ms)
        )
        self.write_timeout_ms = int(write_timeout_ms)

        if not 50 <= self.write_timeout_ms <= 5000:
            raise ValueError("Invalid audio write timeout")
        self.stream_name = self.STREAM_NAMES[platform]

        if not 8000 <= self.samplerate <= 192000:
            raise ValueError("Invalid sample rate")

        if not 10 <= self.latency_ms <= 1000:
            raise ValueError("Invalid audio latency")

        self._proc = None
        self._lock = threading.RLock()
        self._write_lock = threading.Lock()

    def command(self):
        return [
            "pacat",
            "--playback",
            "--raw",
            f"--client-name={self.stream_name}",
            f"--stream-name={self.stream_name}",
            f"--device={self.device}",
            f"--rate={self.samplerate}",
            "--channels=1",
            "--format=s16le",
            f"--latency-msec={self.latency_ms}",
            "--property=media.role=phone",
            f"--property=application.id=org.funkgateway.{self.platform}",
        ]

    @property
    def active(self):
        with self._lock:
            return self._proc is not None and self._proc.poll() is None

    def playback_ready(self):
        """Check process readiness without waiting for lifecycle locks."""
        if not self._lock.acquire(blocking=False):
            return False

        try:
            proc = self._proc

            return bool(
                proc is not None
                and proc.poll() is None
                and proc.stdin is not None
                and not proc.stdin.closed
            )
        except Exception:
            return False
        finally:
            self._lock.release()

    def start(self):
        with self._lock:
            if self.active:
                return self

            if self._proc is not None:
                self.stop()

            if shutil.which("pacat") is None:
                raise RuntimeError("pacat is not installed")

            self._proc = subprocess.Popen(
                self.command(),
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                bufsize=0,
            )

            try:
                os.set_blocking(self._proc.stdin.fileno(), False)
            except Exception:
                self.stop()
                raise

        return self

    def write(self, pcm):
        if not pcm:
            return

        deadline = time.monotonic() + self.write_timeout_ms / 1000.0

        if not self._write_lock.acquire(
            timeout=self.write_timeout_ms / 1000.0
        ):
            raise TimeoutError("Native audio writer is busy")

        try:
            with self._lock:
                proc = self._proc

            if proc is None or proc.poll() is not None:
                raise RuntimeError("Native audio output is not active")

            data = memoryview(pcm)

            while data:
                remaining = deadline - time.monotonic()

                if remaining <= 0:
                    raise TimeoutError("Native audio write timeout")

                with self._lock:
                    if self._proc is not proc or proc.poll() is not None:
                        raise RuntimeError("Native audio output stopped")

                    fd = proc.stdin.fileno()

                    try:
                        written = os.write(fd, data)
                    except BlockingIOError:
                        written = 0

                if written:
                    data = data[written:]
                else:
                    select.select([], [fd], [], min(remaining, 0.05))

        finally:
            self._write_lock.release()

    def stop(self):
        with self._lock:
            proc = self._proc
            self._proc = None

            if proc is None:
                return

            try:
                if proc.poll() is None:
                    proc.terminate()

                    try:
                        proc.wait(timeout=0.5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=0.5)
            finally:
                if proc.stdin is not None:
                    proc.stdin.close()

    def abort(self):
        self.stop()

    def close(self):
        self.stop()

    def __enter__(self):
        return self.start()

    def __exit__(self, exc_type, exc_value, traceback):
        self.close()
        return False


def playback_output_ready(stream):
    """Check native or SoundDevice playback availability."""
    if stream is None:
        return False

    try:
        if isinstance(stream, NativeAudioOutput):
            return stream.playback_ready()

        return bool(
            not stream.closed
            and stream.active
        )
    except Exception:
        return False
