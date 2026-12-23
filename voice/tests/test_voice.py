"""Audio limits, CTC decoding and the spoken form of an answer need no model. The models themselves
run in the tests marked `voice_model` (files from `make voice-models`; skipped when absent)."""

import asyncio
import contextlib
import io
import json
import os
import re
import wave
from pathlib import Path

import httpx
import numpy as np
import pytest

from aegis_voice import server, tts, wav
from aegis_voice.front import number, ordinal, spoken
from aegis_voice.stt import greedy
from aegis_voice.tts import PUNCTUATION, TextToSpeech

MODELS = Path(__file__).resolve().parents[2] / "deploy/models/voice"


def clip(seconds: float, *, rate: int = 16_000, channels: int = 1, width: int = 2) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as f:
        f.setnchannels(channels)
        f.setsampwidth(width)
        f.setframerate(rate)
        f.writeframes(b"\0" * int(seconds * rate) * channels * width)
    return out.getvalue()


def test_a_clip_is_read_and_written_back() -> None:
    tone = np.sin(np.arange(16_000) / 20).astype(np.float32) / 2
    back = wav.read(wav.write(tone, 16_000))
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


class Silent:
    """In place of the ONNX model: one sample per symbol, so the length tells what was spoken."""

    def __init__(self) -> None:
        self.fed: list[int] = []

    def run(self, _: list[str], feed: dict[str, np.ndarray]) -> list[np.ndarray]:
        self.fed.append(feed["tokens"].shape[1])
        return [np.zeros((1, feed["tokens"].shape[1]), dtype=np.float32)]


@pytest.fixture
def say(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> TextToSpeech:
    symbols = ["<pad>", "<bos>", "<eos>", "<sp>", "<unk>", *PUNCTUATION]
    symbols += ["o'", "g'", "sh", "ch", "ng", "'", *"abcdefghijklmnopqrstuvwxyz"]
    config = {"sample_rate": 24_000, "symbols": symbols}
    (tmp_path / "nano.json").write_text(json.dumps(config), encoding="utf-8")
    monkeypatch.setattr(tts, "session", lambda *_: Silent())
    return TextToSpeech(tmp_path, 1)


def test_no_word_of_a_long_answer_is_lost(say: TextToSpeech) -> None:
    back = {i: s for s, i in say.ids.items()}

    def words(text: str) -> list[str]:
        out = "".join(back[i] for ids in say.utterances(text) for i in ids)
        return re.findall(r"[a-z']+", re.sub(r"<\w+>", " ", out))

    sentence = "Serverda uchta alert bor, xotira to'lgan. "
    assert words(sentence * 30) == ["serverda", "uchta", "alert", "bor", "xotira", "to'lgan"] * 30
    endless = " ".join(["so'z"] * 300)  # no punctuation at all
    assert words(endless) == ["so'z"] * 300
    assert all(len(ids) <= tts.PIECE for ids in say.utterances(endless))
    assert say.utterances("... !!") == [] and len(say("— — —")) == 0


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
            assert r.headers["content-type"] == "audio/wav" and r.content[:4] == b"RIFF"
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

    asyncio.run(scenario())


@pytest.mark.voice_model
def test_real_models_understand_each_other() -> None:
    """Text -> speech -> text with both real models. Not a quality figure: see ADR 0012."""
    from aegis_voice.stt import SpeechToText

    if not (MODELS / "stt/ctc.int8.onnx").is_file() or not (MODELS / "tts/nano.onnx").is_file():
        pytest.skip("speech models missing: make voice-models")
    threads = os.cpu_count() or 1
    say, hear = TextToSpeech(MODELS / "tts", threads), SpeechToText(MODELS / "stt", threads)
    audio = say("Hozir qaysi server ishlamayapti?")
    assert say.rate == 24_000 and 1 < len(audio) / say.rate < 8
    at = np.arange(0, len(audio) / say.rate, 1 / wav.RATE_IN)
    text = hear(np.interp(at, np.arange(len(audio)) / say.rate, audio).astype(np.float32))
    assert "server" in text.lower()
    assert hear(np.zeros(wav.RATE_IN, dtype=np.float32)) == ""
