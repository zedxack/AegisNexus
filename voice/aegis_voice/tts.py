"""Text to speech: Gapiring Edge v2 by Gapi (https://gapi.uz), CC BY 4.0, the male voice, 24 kHz.

The runtime is the `gapiring` package (MIT). It makes the audio in small chunks, so the first words
are heard long before the last ones are ready. `Deeper` and `Tone` give the voice its assistant
character. The larger model of the same family adds words of its own to short phrases (measured)."""

from collections.abc import Iterator
from pathlib import Path

import numpy as np
from gapiring.engine import PocketONNX

from aegis_voice.front import spoken
from aegis_voice.wav import Audio

MAX_CHARS = 1500
VOICE, ROLE, MANNER = "m1", "assistant_formal", "calm"
RATE = 24_000
DEPTH = 0.93  # pitch and pace of the voice: 1 leaves them alone


def kernel(rate: int = RATE) -> Audio:
    """The voice as if it came from the room's own speakers: no rumble, a little more presence,
    three close reflections and a short, quiet tail. One impulse response does all of it."""
    n = int(0.25 * rate)
    t = np.arange(n) / rate
    out = np.zeros(n)
    out[0] = 1.0
    for ms, gain in ((7, 0.22), (13, -0.16), (23, 0.10)):
        out[int(ms / 1000 * rate)] += gain
    tail = np.random.default_rng(1).standard_normal(n) * np.exp(-t / 0.05)
    tail[: int(0.02 * rate)] = 0
    out += tail * 0.12 / np.sqrt(np.sum(tail**2))
    size = 2 * n
    s = 1j * np.fft.rfftfreq(size, 1 / rate)
    low = s**2 / (s**2 + np.sqrt(2) * 90 * s + 90**2)  # high-pass at 90 Hz
    presence = (s**2 + 1.2 * 3000 * s + 3000**2) / (s**2 + 0.85 * 3000 * s + 3000**2)  # +3 dB
    shaped = np.fft.irfft(np.fft.rfft(out, size) * low * presence, size)[:n]
    return np.asarray(shaped / np.sqrt(np.sum(shaped**2)), dtype=np.float32)


class Deeper:
    """Plays a stream of chunks slower by `depth`: lower, larger and calmer, as a slower record."""

    def __init__(self, depth: float) -> None:
        self.step = depth
        self.at = 0.0  # where the next sample is taken from, in `self.rest`
        self.rest = np.zeros(0, dtype=np.float32)

    def __call__(self, chunk: Audio) -> Audio:
        x = np.concatenate([self.rest, chunk])
        count = max(0, int((len(x) - 1 - self.at) // self.step) + 1)
        out = np.interp(self.at + self.step * np.arange(count), np.arange(len(x)), x)
        after = self.at + self.step * count
        kept = min(int(after), len(x) - 1)
        self.rest, self.at = x[kept:], after - kept
        return np.asarray(out, dtype=np.float32)


class Tone:
    """Runs a stream of chunks through one impulse response (overlap-add)."""

    def __init__(self, response: Audio) -> None:
        self.response = response
        self.rest = np.zeros(len(response) - 1, dtype=np.float32)

    def __call__(self, chunk: Audio) -> Audio:
        n, m = len(chunk), len(self.response)
        size = 1 << (n + m - 2).bit_length()
        full = np.fft.irfft(np.fft.rfft(chunk, size) * np.fft.rfft(self.response, size), size)
        out = full[: n + m - 1].astype(np.float32)
        out[: m - 1] += self.rest
        self.rest = out[n:]
        return np.clip(out[:n], -1, 1)

    def end(self) -> Audio:
        return np.clip(self.rest, -1, 1)


class TextToSpeech:
    rate = RATE

    def __init__(self, folder: Path, threads: int) -> None:
        self.engine = PocketONNX(folder, threads=threads, suffix="_int8")
        if self.engine.meta["sample_rate"] != RATE:
            raise ValueError(f"{folder}: expected a {RATE} Hz model")
        self.engine.voice_state(VOICE)  # once, at the start, not in the first answer
        self.response = kernel()

    def __call__(self, text: str) -> Iterator[Audio]:
        """Chunks of speech as they are made; none when there is nothing to pronounce."""
        words = spoken(text)
        if not any(c.isalpha() for c in words):
            return
        deeper, tone = Deeper(DEPTH), Tone(self.response)
        for chunk in self.engine.speak(words, VOICE, ROLE, MANNER):
            yield tone(deeper(chunk))
        yield tone.end()
