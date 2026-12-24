"""Audio limits, CTC decoding and the spoken form of an answer need no model. The models themselves
run in the tests marked `voice_model` (files from `make voice-models`; skipped when absent)."""

import asyncio
import contextlib
import io
import json
import os
import time
import wave
from collections.abc import Iterator, MutableMapping
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import pytest

from aegis_voice import server, tts, wav
from aegis_voice.front import number, ordinal, spoken
from aegis_voice.stt import greedy
from aegis_voice.tts import Deeper, TextToSpeech, Tone

MODELS = Path(__file__).resolve().parents[2] / "deploy/models/voice"


def clip(seconds: float, *, rate: int = 16_000, channels: int = 1, width: int = 2) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as f:
        f.setnchannels(channels)
        f.setsampwidth(width)
        f.setframerate(rate)
        f.writeframes(b"\0" * int(seconds * rate) * channels * width)
    return out.getvalue()


def test_a_clip_is_read_and_samples_are_written() -> None:
    tone = np.sin(np.arange(16_000) / 20).astype(np.float32) / 2
    out = io.BytesIO()
    with wave.open(out, "wb") as f:
        f.setparams((1, 2, 16_000, 0, "NONE", ""))
        f.writeframes(wav.pcm(tone))
    back = wav.read(out.getvalue())
    assert back.dtype == np.float32 and np.abs(back - tone).max() < 1e-3
    assert len(wav.read(clip(30))) == 480_000


@pytest.mark.parametrize(
    "data",
    [b"", b"RIFF", b"\x1aE\xdf\xa3" * 50, clip(0.1), clip(30.1), clip(200), clip(1, rate=48_000),
     clip(1, channels=2), clip(1, width=1)],
)  # fmt: skip
def test_anything_but_a_short_pcm_clip_is_refused(data: bytes) -> None:
    with pytest.raises(wav.BadAudio):
        wav.read(data)


def test_greedy_merges_repeats_and_drops_blanks() -> None:
    tokens = ["a", "l", " ", "o"]
    path = [2, 0, 0, 4, 1, 4, 1, 1, 3, 2, 4, 2]  # 4 is the blank; the double l needs one between
    assert greedy(np.eye(5, dtype=np.float32)[path], tokens) == "allo"
    assert greedy(np.zeros((0, 5), dtype=np.float32), tokens) == ""


@pytest.mark.parametrize(
    ("n", "words"),
    [(0, "nol"), (10, "o'n"), (21, "yigirma bir"), (100, "yuz"), (215, "ikki yuz o'n besh"),
     (1000, "bir ming"),
     (1_250_000, "bir million ikki yuz ellik ming"), (90_005, "to'qson ming besh")],
)  # fmt: skip
def test_numbers(n: int, words: str) -> None:
    assert number(n) == words


def test_ordinals() -> None:
    assert [ordinal(n) for n in (1, 2, 6, 20, 40)] == [
        "birinchi", "ikkinchi", "oltinchi", "yigirmanchi", "qirqinchi",
    ]  # fmt: skip


@pytest.mark.parametrize(
    ("written", "heard"),
    [
        (
            "web-01 serverida CPU yuklanishi 97.2 % (chegara 90 %).",
            "veb nol bir serverida si pi yu yuklanishi to'qson yetti butun o'ndan ikki foiz, "
            "chegara to'qson foiz.",
        ),
        (
            "- db-01 da /var papkasi 86,4% band [d1]\n- RAM 3.2 GB",
            "di bi nol bir da var papkasi sakson olti butun o'ndan to'rt foiz band. "
            "ram uch butun o'ndan ikki gigabayt.",
        ),
        ("2026-12-05 kuni 20:05 da", "beshinchi dekabr kuni yigirma nol besh da."),
        ("file-01 – oflayn. O‘rtacha 0.05 s", "fayl nol bir – oflayn. O'rtacha nol butun yuzdan "
         "besh soniya."),
        ("1 250 000 qator, 100.0 %", "bir million ikki yuz ellik ming qator, yuz foiz."),
        ("[d1]", ""),
        ("Insident ochiq (i144d5a): db-01.", "Insident ochiq: di bi nol bir."),
        ("iaa3e0d insidenti yopildi", "insidenti yopildi."),
        ("05.12.2026 da yopildi", "beshinchi dekabr da yopildi."),
        ("2026-12-05T20:05:00Z", "beshinchi dekabr yigirma nol besh."),
        ("10.0.1.12 dan", "o'n nuqta nol nuqta bir nuqta o'n ikki dan."),
        ("load1 1.85", "loud bir bir butun yuzdan sakson besh."),
    ],
)  # fmt: skip
def test_an_answer_is_spoken_in_words(written: str, heard: str) -> None:
    assert spoken(written) == heard
    assert not any(c.isdigit() for c in heard)


async def post(path: str, **body: object) -> int:
    transport = httpx.ASGITransport(app=server.app)  # no lifespan: no model is loaded
    async with httpx.AsyncClient(transport=transport, base_url="http://voice") as c:
        return (await c.post(path, **body)).status_code  # type: ignore[arg-type]


def test_a_bad_request_never_reaches_a_model() -> None:
    assert asyncio.run(post("/stt", content=b"not audio")) == 422
    assert asyncio.run(post("/stt", content=b"0" * (wav.MAX_BYTES + 1))) == 413
    assert asyncio.run(post("/tts", json={"text": ""})) == 422
    assert asyncio.run(post("/tts", json={"text": "a" * 1501})) == 422
    assert asyncio.run(post("/tts", json={"text": "salom", "voice": "m1"})) == 422


def test_a_broken_chunk_size_is_bad_audio_not_a_crash() -> None:
    data = bytearray(clip(1))
    for at in range(4, 44):
        for value in (0, 1, 0x7F, 0xFF):
            changed = bytes(data[:at]) + bytes([value]) + bytes(data[at + 1 :])
            with contextlib.suppress(wav.BadAudio):
                wav.read(changed)


class Engine:
    """In place of the ONNX model: every word becomes 100 samples of 0.5, one chunk per word."""

    meta = {"sample_rate": tts.RATE}

    def __init__(self, folder: Path, threads: int, suffix: str) -> None:
        self.said: list[str] = []
        self.made = 0

    def voice_state(self, voice: str) -> None:
        assert voice == "m1"

    def speak(self, text: str, voice: str, role: str, manner: str) -> Iterator[np.ndarray]:
        self.said.append(text)
        for _ in text.split():
            self.made += 1
            time.sleep(0.001)
            yield np.full(100, 0.5, dtype=np.float32)


@pytest.fixture
def say(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> TextToSpeech:
    monkeypatch.setattr(tts, "PocketONNX", Engine)
    return TextToSpeech(tmp_path, 1)


def test_an_answer_is_spoken_chunk_by_chunk(say: TextToSpeech) -> None:
    chunks = list(say("web-01 da 3 ta alert bor [d1]."))
    assert say.engine.said == ["veb nol bir da uch ta alert bor."]
    assert len(chunks) == 9 and sum(map(len, chunks[:-1])) == int(799 / tts.DEPTH) + 1
    assert len(chunks[-1]) == len(say.response) - 1
    assert list(say("[d1]")) == list(say("... !!")) == []


def test_a_deeper_voice_is_the_same_voice_slower_and_lower_however_the_sound_is_cut() -> None:
    sound = np.sin(np.arange(24_000) * 2 * np.pi * 200 / tts.RATE).astype(np.float32)
    whole = Deeper(0.8)(sound)
    assert len(whole) == 29_999  # the last sample has no neighbour to blend with
    assert np.argmax(np.abs(np.fft.rfft(whole))) * tts.RATE / len(whole) == pytest.approx(
        160, abs=1
    )
    for sizes in ([1, 7, 23_992], [1920] * 12 + [960]):
        deeper, at, out = Deeper(0.8), 0, []
        for n in sizes:
            out.append(deeper(sound[at : at + n]))
            at += n
        assert np.abs(np.concatenate(out) - whole).max() < 1e-4


def test_the_tone_is_the_same_however_the_sound_is_cut() -> None:
    sound = np.random.default_rng(0).uniform(-0.2, 0.2, 5000).astype(np.float32)
    response = tts.kernel()
    whole = np.convolve(sound, response)
    for sizes in ([5000], [1, 7, 4992], [1920] * 3):
        tone, at, out = Tone(response), 0, []
        for n in sizes:
            out.append(tone(sound[at : at + n]))
            at += n
        assert np.abs(np.concatenate([*out, tone.end()]) - whole).max() < 1e-4


def test_the_tone_stays_quiet_next_to_the_voice() -> None:
    """The words must stay clear: most of the energy arrives in the first 5 ms, no low rumble."""
    r = tts.kernel()
    assert np.isclose(np.sum(r**2), 1, atol=1e-3)
    assert np.sum(r[: tts.RATE // 200] ** 2) > 0.9
    spectrum = np.abs(np.fft.rfft(r, tts.RATE))  # one bin per Hz
    assert spectrum[30] < 0.1 * spectrum[1000]


def test_the_service_answers_and_lets_the_next_request_wait(
    say: TextToSpeech, monkeypatch: pytest.MonkeyPatch
) -> None:
    models = server.Models.__new__(server.Models)
    models.say, models.lock = say, asyncio.Lock()
    models.hear = lambda audio: f"{len(audio)} samples"  # type: ignore[assignment]
    monkeypatch.setattr(server.app.state, "models", models, raising=False)

    async def scenario() -> None:
        transport = httpx.ASGITransport(app=server.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://voice") as c:
            r = await c.post("/stt", content=clip(1))
            assert r.json()["text"] == "16000 samples" and r.json()["audio_s"] == 1.0
            r = await c.post("/tts", json={"text": "Salom."})
            assert r.headers["content-type"] == "audio/pcm;rate=24000"
            assert len(r.content) == 2 * (107 + len(say.response) - 1) and not models.lock.locked()
            assert (await c.post("/tts", json={"text": "[d1]"})).status_code == 422
            await models.lock.acquire()
            waiting = asyncio.create_task(c.post("/stt", content=clip(1)))
            await asyncio.sleep(0.05)
            models.lock.release()
            assert (await waiting).status_code == 200
            monkeypatch.setattr(server, "WAIT_SECONDS", 0.05)
            await models.lock.acquire()
            busy = await c.post("/stt", content=clip(1))
            assert busy.status_code == 503 and busy.headers["retry-after"] == "2"
            assert (await c.post("/tts", json={"text": "Salom."})).status_code == 503

    asyncio.run(scenario())


@pytest.mark.parametrize("leaves", [True, False])
def test_a_listener_who_leaves_or_reads_slowly_blocks_nobody(
    say: TextToSpeech, monkeypatch: pytest.MonkeyPatch, leaves: bool
) -> None:
    models = server.Models.__new__(server.Models)
    models.say, models.lock = say, asyncio.Lock()
    monkeypatch.setattr(server.app.state, "models", models, raising=False)
    body = json.dumps({"text": "so'z " * 250}).encode()
    scope = {
        "type": "http", "asgi": {"version": "3.0", "spec_version": "2.3"}, "http_version": "1.1",
        "method": "POST", "path": "/tts", "raw_path": b"/tts", "query_string": b"",
        "headers": [(b"content-type", b"application/json")], "server": ("voice", 80),
        "scheme": "http", "client": ("test", 1), "root_path": "",
    }  # fmt: skip

    async def scenario() -> None:
        heard, asked = asyncio.Event(), False

        async def receive() -> dict[str, object]:
            nonlocal asked
            if not asked:
                asked = True
                return {"type": "http.request", "body": body, "more_body": False}
            await (heard if leaves else asyncio.Event()).wait()
            return {"type": "http.disconnect"}

        async def send(message: MutableMapping[str, Any]) -> None:
            if message["type"] == "http.response.body":
                heard.set()
                await (asyncio.sleep(0.01) if leaves else asyncio.Event().wait())

        if leaves:
            await server.app(scope, receive, send)
            assert say.engine.made < 250
        else:
            stuck = asyncio.create_task(server.app(scope, receive, send))
            await heard.wait()
            async with asyncio.timeout(5):
                while models.lock.locked():  # noqa: ASYNC110
                    await asyncio.sleep(0.01)
            assert say.engine.made == 250
            stuck.cancel()
        assert not models.lock.locked()

    asyncio.run(scenario())


@pytest.mark.voice_model
def test_real_models_understand_each_other() -> None:
    """Text -> speech -> text with both real models. Not a quality figure: see ADR 0012."""
    from aegis_voice.stt import SpeechToText

    if (
        not (MODELS / "stt/ctc.int8.onnx").is_file()
        or not (MODELS / "tts/flow_lm_main_int8.onnx").is_file()
    ):
        pytest.skip("speech models missing: make voice-models")
    say, hear = TextToSpeech(MODELS / "tts", 2), SpeechToText(MODELS / "stt", os.cpu_count() or 1)
    audio = np.concatenate(list(say("Hozir qaysi server ishlamayapti?")))
    assert say.rate == 24_000 and 1 < len(audio) / say.rate < 8
    at = np.arange(0, len(audio) / say.rate, 1 / wav.RATE_IN)
    text = hear(np.interp(at, np.arange(len(audio)) / say.rate, audio).astype(np.float32))
    assert "server" in text.lower()
    assert hear(np.zeros(wav.RATE_IN, dtype=np.float32)) == ""
