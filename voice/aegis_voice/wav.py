"""The only audio format this service reads and writes: 16-bit mono PCM in a WAV container.
The dashboard converts its recording: no media decoder (a large attack surface) is needed here."""

import io
import wave

import numpy as np
from numpy.typing import NDArray

RATE_IN = 16_000
MIN_SECONDS, MAX_SECONDS = 0.3, 30  # the recogniser was trained on clips of up to 30 s
MAX_BYTES = MAX_SECONDS * RATE_IN * 2 + 4096  # samples and a header with some extra chunks

Audio = NDArray[np.float32]


class BadAudio(ValueError):
    """The body is not a clip that can be recognised; the message is safe to show."""


def read(data: bytes) -> Audio:
    if len(data) > MAX_BYTES:
        raise BadAudio(f"at most {MAX_SECONDS} seconds")
    try:
        with wave.open(io.BytesIO(data), "rb") as f:
            form = (f.getnchannels(), f.getsampwidth(), f.getframerate())
            frames = f.readframes(f.getnframes())
    except (wave.Error, EOFError, RuntimeError) as e:
        raise BadAudio("not a WAV file") from e
    if form != (1, 2, RATE_IN):
        raise BadAudio("expected 16 kHz, mono, 16-bit PCM")
    samples = np.frombuffer(frames[: len(frames) // 2 * 2], dtype="<i2")
    if not MIN_SECONDS <= len(samples) / RATE_IN <= MAX_SECONDS:
        raise BadAudio(f"between {MIN_SECONDS} and {MAX_SECONDS} seconds")
    audio: Audio = samples.astype(np.float32) / np.float32(32768)
    return audio


def write(audio: Audio, rate: int) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(rate)
        f.writeframes((np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes())
    return out.getvalue()
