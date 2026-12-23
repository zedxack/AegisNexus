"""Speech endpoints (ADR 0012): off by default, login and CSRF, own answers only, limits, audit
without words, and what the user is told when the speech service is busy or down. The service at the
other end is a small HTTP server here; the real one with its models: voice/tests/test_voice.py."""

import asyncio
import json
import threading
import time
from collections.abc import Iterator, MutableMapping
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.api.v1.assistant import SpeechResponse
from app.assistant import facts, voice
from app.assistant.voice import (
    MAX_SPOKEN,
    REST_ON_SCREEN,
    addressed,
    as_asked,
    heard,
    to_speak,
    wants_silence,
)
from app.core.config import get_settings
from tests.api_helpers import audit_rows, logged_in

BASE = "/api/v1/assistant"
WAV = {"Content-Type": "audio/wav"}


class SpeechServer:
    def __init__(self) -> None:
        self.requests: list[tuple[str, bytes]] = []
        self.status = 200
        self.detail = "busy"
        self.said = "alertlar bormi"
        self.endless = False
        self.sent = 0
        self.dropped = threading.Event()
        stub = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a: Any) -> None:
                pass

            def _send(self, status: int, kind: str, body: bytes) -> None:
                self.send_response(status)
                self.send_header("content-type", kind)
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self) -> None:
                self._send(200, "application/json", b'{"status": "ok"}')

            def do_POST(self) -> None:
                body = self.rfile.read(int(self.headers["content-length"]))
                stub.requests.append((self.path, body))
                if stub.status != 200:
                    reply = json.dumps({"detail": stub.detail}).encode()
                    self._send(stub.status, "application/json", reply)
                elif self.path == "/stt":
                    reply = {"text": stub.said, "audio_s": 2.5, "took_s": 0.4}
                    self._send(200, "application/json", json.dumps(reply).encode())
                elif stub.endless:
                    self.send_response(200)
                    self.end_headers()
                    try:
                        for _ in range(2000):
                            self.wfile.write(b"\0" * 5760)
                            stub.sent += 1
                            time.sleep(0.005)
                    except OSError:
                        stub.dropped.set()
                else:
                    self._send(200, "audio/pcm;rate=24000", b"samples!")

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._server.server_port}"
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()


@pytest.fixture
def speech(monkeypatch: pytest.MonkeyPatch) -> Iterator[SpeechServer]:
    server = SpeechServer()
    for key, value in {
        "ASSISTANT_ENABLED": "true",
        "ASSISTANT_VOICE_ENABLED": "true",
        "ASSISTANT_VOICE_URL": server.url,
        "ASSISTANT_LLM_URL": "http://127.0.0.1:9",
        "ASSISTANT_VOICE_RATE_LIMIT_COUNT": "3",
    }.items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()
    try:
        yield server
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()
        server.close()


async def stored(engine: AsyncEngine, username: str, content: str, role: str = "assistant") -> str:
    now = datetime.now(UTC)
    async with engine.begin() as conn:
        sid = await conn.scalar(
            text(
                "INSERT INTO assistant_sessions (user_id, actor, role, channel, created_at, "
                "last_activity_at) VALUES ((SELECT id FROM users WHERE username = :u), :a, "
                "'viewer', 'api', :now, :now) RETURNING id"
            ),
            {"u": username, "a": f"user:{username}", "now": now},
        )
        mid = await conn.scalar(
            text(
                "INSERT INTO assistant_messages (session_id, role, content, created_at) "
                "VALUES (:s, :r, :c, :now) RETURNING id"
            ),
            {"s": sid, "r": role, "c": content, "now": now},
        )
    return str(mid)


async def test_off_by_default_also_while_the_assistant_is_on(
    api: httpx.AsyncClient, engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ASSISTANT_ENABLED", "true")
    monkeypatch.setenv("ASSISTANT_LLM_URL", "http://127.0.0.1:9")
    get_settings.cache_clear()
    assert get_settings().assistant_voice_enabled is False
    _, h = await logged_in(engine, api, "admin")
    r = await api.post(f"{BASE}/transcribe", content=b"x", headers=h | WAV)
    assert r.status_code == 404
    assert (await api.post(f"{BASE}/messages/{uuid4()}/speech", headers=h)).status_code == 404
    assert (await api.get("/api/v1/assistant-status")).json()["voice"] is False
    monkeypatch.undo()
    get_settings.cache_clear()


async def test_speech_comes_back_as_text_and_is_not_a_question(
    api: httpx.AsyncClient, engine: AsyncEngine, speech: SpeechServer
) -> None:
    username, h = await logged_in(engine, api, "viewer")
    assert (await api.get("/api/v1/assistant-status")).json()["voice"] is True
    r = await api.post(f"{BASE}/transcribe", content=b"RIFFaudio", headers=h | WAV)
    assert r.status_code == 200 and r.json()["text"] == "alertlar bormi"
    assert speech.requests == [("/stt", b"RIFFaudio")]
    assert (await api.get(f"{BASE}/sessions")).json() == []
    [row] = await audit_rows(engine, "assistant.voice_heard", actor_id=username)
    assert row.details == {"audio_s": 2.5, "took_s": 0.4, "chars": 14} and row.ip


async def test_login_csrf_and_the_content_type_are_checked_first(
    api: httpx.AsyncClient, engine: AsyncEngine, speech: SpeechServer
) -> None:
    assert (await api.post(f"{BASE}/transcribe", content=b"x", headers=WAV)).status_code == 401
    _, h = await logged_in(engine, api, "viewer")
    assert (await api.post(f"{BASE}/transcribe", content=b"x", headers=WAV)).status_code == 403
    r = await api.post(f"{BASE}/transcribe", json={"a": 1}, headers=h)
    assert r.status_code == 415
    big = b"\0" * (1024 * 1024 + 1)
    assert (await api.post(f"{BASE}/transcribe", content=big, headers=h | WAV)).status_code == 413
    assert speech.requests == []


async def test_only_ones_own_answer_is_read_aloud(
    api: httpx.AsyncClient, engine: AsyncEngine, speech: SpeechServer
) -> None:
    other, _ = await logged_in(engine, api, "operator")
    foreign = await stored(engine, other, "Boshqa odamning javobi.")
    username, h = await logged_in(engine, api, "admin")
    mine = await stored(engine, username, "web-01 da 2 ta alert yonmoqda [d1].")
    question = await stored(engine, username, "alertlar bormi", role="user")
    for mid in (foreign, question, str(uuid4())):
        assert (await api.post(f"{BASE}/messages/{mid}/speech", headers=h)).status_code == 404
    r = await api.post(f"{BASE}/messages/{mine}/speech", headers=h)
    assert (r.status_code, r.headers["content-type"], r.content) == (
        200,
        "audio/pcm;rate=24000",
        b"samples!",
    )
    assert r.headers["cache-control"] == "no-store"
    [(path, body)] = speech.requests
    assert path == "/tts" and json.loads(body) == {"text": "web-01 da 2 ta alert yonmoqda [d1]."}
    [row] = await audit_rows(engine, "assistant.voice_spoken", actor_id=username)
    assert row.entity_id == mine and row.details == {"chars": 35}


async def test_a_refused_answer_is_an_error_not_a_silent_stream(
    api: httpx.AsyncClient, engine: AsyncEngine, speech: SpeechServer
) -> None:
    username, h = await logged_in(engine, api, "viewer")
    mid = await stored(engine, username, "Javob.")
    speech.status = 503
    r = await api.post(f"{BASE}/messages/{mid}/speech", headers=h)
    assert r.status_code == 503 and "busy" in r.json()["detail"]
    assert (await api.post(f"{BASE}/phrases/unclear/speech", headers=h)).status_code == 503
    assert await audit_rows(engine, "assistant.voice_spoken", actor_id=username) == []


async def test_the_service_is_left_when_the_listener_goes_away(speech: SpeechServer) -> None:
    speech.endless = True
    heard_some = asyncio.Event()

    async def receive() -> dict[str, Any]:
        await heard_some.wait()
        return {"type": "http.disconnect"}

    async def send(message: MutableMapping[str, Any]) -> None:
        if message.get("body"):
            heard_some.set()

    samples = await voice._started(voice._speech(get_settings(), "uzun javob"))
    scope = {"type": "http", "asgi": {"spec_version": "2.3"}}
    async with asyncio.timeout(5):
        await SpeechResponse(samples)(scope, receive, send)
    assert await asyncio.to_thread(speech.dropped.wait, 5) and speech.sent < 1000


async def test_a_conversation_hears_only_what_is_said_to_the_assistant(
    api: httpx.AsyncClient, engine: AsyncEngine, speech: SpeechServer
) -> None:
    username, h = await logged_in(engine, api, "viewer")

    async def say(words: str, named: bool = True) -> dict[str, str]:
        speech.said = words
        url = f"{BASE}/listen?named={str(named).lower()}"
        r = await api.post(url, content=b"RIFFaudio", headers=h | WAV)
        assert r.status_code == 200
        out: dict[str, str] = r.json()
        return out

    nothing = {"event": "nothing", "text": ""}
    assert await say("parolim bir ikki uch") == nothing  # said to somebody else in the room
    assert await say("", named=False) == nothing
    assert await say("jarvis") == {"event": "called", "text": ""}
    assert await say("jarvis to'xta") == {"event": "stop", "text": ""}
    assert await say("rahmat", named=False) == {"event": "stop", "text": ""}
    assert await audit_rows(engine, "assistant.voice_heard", actor_id=username) == []
    asked = {"event": "question", "text": "oxirgi insident nima edi"}
    assert await say("jarvis oxirgi insident nima edi") == asked
    assert await say("oxirgi insident nima edi", named=False) == asked  # right after an answer
    rows = await audit_rows(engine, "assistant.voice_heard", actor_id=username)
    assert [r.details["chars"] for r in rows] == [24, 24]
    assert (await api.get(f"{BASE}/sessions")).json() == []


async def test_a_conversation_cannot_flood_the_recogniser(
    api: httpx.AsyncClient, engine: AsyncEngine, speech: SpeechServer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    monkeypatch.setattr(voice, "CLIPS_PER_MINUTE", 2)
    _, h = await logged_in(engine, api, "viewer")
    got = [await api.post(f"{BASE}/listen", content=b"x", headers=h | WAV) for _ in range(3)]
    assert [r.status_code for r in got] == [200, 200, 429] and len(speech.requests) == 2
    assert got[-1].headers["retry-after"] == "10"


async def test_a_fixed_phrase_is_made_once_and_names_the_assistant(
    api: httpx.AsyncClient, engine: AsyncEngine, speech: SpeechServer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    monkeypatch.setattr(voice, "_phrases", {})
    assert (await api.post(f"{BASE}/phrases/hello/speech")).status_code == 401
    _, h = await logged_in(engine, api, "viewer")
    for _ in range(2):
        r = await api.post(f"{BASE}/phrases/hello/speech", headers=h)
        assert r.status_code == 200 and r.content == b"samples!"
    assert len(speech.requests) == len(voice.PHRASES)  # the greeting made the others, once
    (_, body), *_ = speech.requests
    assert f"Men {get_settings().assistant_name}man." in json.loads(body)["text"]
    assert (await api.post(f"{BASE}/phrases/other/speech", headers=h)).status_code == 422


@pytest.mark.parametrize(
    ("said", "want"),
    [
        ("Jarvis, serverlar holati qanday?", "serverlar holati qanday?"),
        ("jarviz alertlar bormi", "alertlar bormi"),
        ("jar vis alertlar bormi", "alertlar bormi"),
        ("Hey Jarvis", ""),
        ("Heyjarvis", ""),
        ("Assalomu alaykum, Jarvis! web nol birda nima bo'ldi", "web nol birda nima bo'ldi"),
        ("Serverlar holati qanday, Jarvis?", "Serverlar holati qanday"),
        ("servis to'xtadi", None),
        ("server ishlamayapti", None),
        ("men jarvis haqida gapirdim", None),
        ("salom", None),
        ("", None),
    ],
)
def test_who_is_spoken_to(said: str, want: str | None) -> None:
    assert addressed(said, "Jarvis") == want


def test_a_short_name_must_be_exact() -> None:
    assert addressed("ali alertlar bormi", "Ali") == "alertlar bormi"
    assert addressed("ari alertlar bormi", "Ali") is None


@pytest.mark.parametrize("said", ["to'xta", "Toʻxta!", "bo'ldi, rahmat", "jim bo'l", "Rahmat."])
def test_words_that_end_a_conversation(said: str) -> None:
    assert wants_silence(said)


@pytest.mark.parametrize("said", ["nginx to'xtadimi", "to'xtagan xizmatlar bormi", "bas keldi"])
def test_words_that_do_not(said: str) -> None:
    assert not wants_silence(said)


@pytest.mark.parametrize(
    "said",
    ["serverlar qanday", "Tizim qanday ishlayapti?", "ahvol qanday", "serverlar holatini aytib ber",
     "ochiq ogohlantirishlar bormi", "alertlar bormi", "nechta insident ochiq", "hisobot ber",
     "eng yuklangan server qaysi", "qaysi serverda joy kam qoldi", "iltimos holatni ayt"],
)  # fmt: skip
def test_a_common_question_is_put_in_words_that_code_answers(said: str) -> None:
    question = as_asked(said)
    assert question != said
    spec = facts.detect(question, ("web-01", "db-01"), datetime.now(UTC))
    assert spec is not None and spec.complete


@pytest.mark.parametrize(
    "said",
    ["web-01 da alertlar bormi", "kecha alertlar bormi edi", "nega alertlar yo'q",
     "web-01 qanday", "nginxni restart qil"],
)  # fmt: skip
def test_any_other_question_stays_as_it_was_said(said: str) -> None:
    assert as_asked(said) == said


async def test_each_user_has_a_limit(
    api: httpx.AsyncClient, engine: AsyncEngine, speech: SpeechServer
) -> None:
    _, h = await logged_in(engine, api, "viewer")
    codes = [
        (await api.post(f"{BASE}/transcribe", content=b"x", headers=h | WAV)).status_code
        for _ in range(4)
    ]
    assert codes == [200, 200, 200, 429]
    _, h2 = await logged_in(engine, api, "viewer")
    r = await api.post(f"{BASE}/transcribe", content=b"x", headers=h2 | WAV)
    assert r.status_code == 200


@pytest.mark.parametrize(
    ("status", "detail", "want", "said"),
    [
        (503, "busy", 503, "busy"),
        (422, "too short", 422, "too short"),
        (413, "at most 30 seconds", 413, "at most 30 seconds"),
        (500, "secret trace", 502, "HTTP 500"),
    ],
)
async def test_a_refusal_of_the_service_is_said_and_costs_no_limit(
    api: httpx.AsyncClient, engine: AsyncEngine, speech: SpeechServer,
    status: int, detail: str, want: int, said: str,
) -> None:  # fmt: skip
    username, h = await logged_in(engine, api, "viewer")
    speech.status, speech.detail = status, detail
    r = await api.post(f"{BASE}/transcribe", content=b"x", headers=h | WAV)
    assert r.status_code == want and said in r.json()["detail"] and "trace" not in r.text
    assert r.headers.get("retry-after") == ("2" if status == 503 else None)
    assert await audit_rows(engine, "assistant.voice_heard", actor_id=username) == []


async def test_speech_pauses_with_the_assistant_during_an_experiment(
    api: httpx.AsyncClient, engine: AsyncEngine, speech: SpeechServer
) -> None:
    username, h = await logged_in(engine, api, "viewer")
    mid = await stored(engine, username, "Javob.")
    async with engine.begin() as conn:
        run = await conn.scalar(
            text(
                "INSERT INTO experiment_runs (name, mode, plan_sha256) "
                "VALUES ('t', 'full', 'x') RETURNING id"
            )
        )
    try:
        r = await api.post(f"{BASE}/transcribe", content=b"x", headers=h | WAV)
        assert r.status_code == 503 and "experiment" in r.json()["detail"]
        assert (await api.post(f"{BASE}/messages/{mid}/speech", headers=h)).status_code == 503
        assert speech.requests == []
    finally:
        async with engine.begin() as conn:
            await conn.execute(text("DELETE FROM experiment_runs WHERE id = :i"), {"i": run})


async def test_a_stopped_service_hides_the_buttons_and_answers_503(
    api: httpx.AsyncClient, engine: AsyncEngine, speech: SpeechServer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    monkeypatch.setenv("ASSISTANT_VOICE_URL", "http://127.0.0.1:9")
    get_settings.cache_clear()
    _, h = await logged_in(engine, api, "viewer")
    assert (await api.get("/api/v1/assistant-status")).json()["voice"] is False
    r = await api.post(f"{BASE}/transcribe", content=b"x", headers=h | WAV)
    assert r.status_code == 503 and "does not answer" in r.json()["detail"]


def test_a_long_answer_is_cut_at_a_sentence() -> None:
    assert to_speak("Qisqa javob.") == "Qisqa javob."
    line = "web-01 da CPU 97.5 foiz.\n"
    cut = to_speak(line * 100)
    assert len(cut) <= MAX_SPOKEN and cut.endswith("97.5 foiz." + REST_ON_SCREEN)
    assert to_speak("so'z " * 500).endswith("so'z" + REST_ON_SCREEN)
    assert len(to_speak("a" * 5000)) == MAX_SPOKEN


HOSTS = ["web-01", "db-01", "file-01", "db-12", "web-10", "web-20"]


@pytest.mark.parametrize(
    ("said", "want"),
    [
        # the first six: spellings the real speech model produced
        ("Veb birda nima boʻldi?", "web-01 da nima bo'ldi?"),
        ("Vebbirda nima boʻldi?", "web-01 da nima bo'ldi?"),
        ("Veb nol birda protsessor yuklanishi qancha?", "web-01 da protsessor yuklanishi qancha?"),
        ("Baza serverida disk toʻlayaptimi?", "Baza serverida disk to'layaptimi?"),
        ("Fayl serverlari ishlayaptimi?", "Fayl serverlari ishlayaptimi?"),
        ("EnGinix xizmatini qayta ishga tushir.", "nginx xizmatini qayta ishga tushir."),
        ("di bi nol birning xotirasi", "db-01 ning xotirasi"),
        ("Fayl birda nima gap", "file-01 da nima gap"),
        ("veb o'n ikkida nima gap", "veb o'n ikkida nima gap"),  # no web-12: not web-10 either
        ("veb yigirma birda", "veb yigirma birda"),
        ("veb nol bir ikki", "veb nol bir ikki"),
        ("veb o'nda", "web-10 da"),
        ("veb bir necha marta o'chdi", "veb bir necha marta o'chdi"),  # "bir" as the article
        ("fayl bir soatdan beri yo'q", "fayl bir soatdan beri yo'q"),
        ("veb nol birda ikkita alert bormi", "web-01 da ikkita alert bormi"),
        ("dibi oʻn ikkida nima gap", "db-12 da nima gap"),
        ("veb-01 va web 1", "web-01 va web-01"),
        ("web-01 da alert bormi", "web-01 da alert bormi"),
        ("veb birinchi navbatda", "veb birinchi navbatda"),
        ("veb nol ikkida", "veb nol ikkida"),  # not registered: left for the user
        ("si pi yu qancha", "CPU qancha"),
    ],
)
def test_spoken_server_names_are_written_as_registered(said: str, want: str) -> None:
    assert heard(said, HOSTS) == want


def test_a_name_that_fits_two_servers_is_left_alone() -> None:
    assert heard("veb birda", ["web-1", "web-01"]) == "veb birda"
    assert heard("veb nol birda", ["web-1", "web-01"]) == "web-01 da"
