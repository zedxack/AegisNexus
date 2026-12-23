"""Speech for the assistant page (ADR 0012): the backend's side of the `assistant-voice` service.

Speech never asks a question by itself: recognised text goes back to the page, where the user reads
it, corrects it and sends it. Only a stored answer is read aloud, never text sent by the browser.
No audio is stored; the audit holds lengths and times, not words."""

import re
from collections.abc import Iterable
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.assistant.proposals import Actor
from app.assistant.service import AssistantError, gate
from app.auth.audit import audit_event
from app.core.config import Settings

HEARD = "assistant.voice_heard"
SPOKEN = "assistant.voice_spoken"
MAX_SPOKEN = 1500  # as voice/aegis_voice/tts.py: longer answers are cut at a sentence
REST_ON_SCREEN = " Davomi ekranda."
_SENTENCE = re.compile(r"[.!?\n](?=\s|$)")


# How a server's name is said (and how the model writes it down): "web-01" as "veb nol bir".
_ONES = ("nol", "bir", "ikki", "uch", "to'rt", "besh", "olti", "yetti", "sakkiz", "to'qqiz")
_TENS = ("", "o'n", "yigirma", "o'ttiz", "qirq", "ellik", "oltmish", "yetmish", "sakson", "to'qson")
_NAME_PARTS = {
    "web": ("veb",), "db": ("di bi", "dibi", "de be", "debe"), "file": ("fayl", "fail"),
    "mail": ("meyl",), "app": ("ep", "app"), "cache": ("kesh",),
}  # fmt: skip
_TERMS = {
    "nginx": re.compile(r"\b(?:en ?[gj]i?niks|en ?ginix)(?![a-z])", re.IGNORECASE),
    "CPU": re.compile(r"\bsi ?pi ?yu(?![a-z])", re.IGNORECASE),
}
_SUFFIX = r" ?(da|dagi|dan|ning|ni|ga|gacha|mi|dami)(?![\w'-])"
# no suffix: the number must end here ("veb o'n" is not web-10 in "veb o'n ikkida")
_END = rf"(?![\w'-])(?![ -](?:\d|{'|'.join((*_ONES, *_TENS[1:]))}))"
_APOSTROPHES = str.maketrans(dict.fromkeys("ʻʼ’‘`´", "'"))


def _said(digits: str) -> set[str]:
    """ "01": nol bir, bir, 01, 1. "12": o'n ikki, bir ikki, 12."""
    value = int(digits)
    zeros = len(digits) - len(str(value))
    words = {" ".join(_ONES[int(d)] for d in str(value))}
    if 10 <= value <= 99:
        words.add(f"{_TENS[value // 10]} {_ONES[value % 10]}" if value % 10 else _TENS[value // 10])
    forms = {" ".join(["nol"] * zeros + [w]) for w in words} | words
    return forms | {digits, str(value)}


def _article(form: str) -> bool:
    """ "veb bir necha marta": without a case suffix "bir" is the word "a", not a number."""
    return form.endswith(" bir") and " nol " not in form


def heard(recognised: str, hosts: Iterable[str]) -> str:
    """The recognised text with server names written the way they are registered. Only a name that
    fits exactly one server is replaced; everything else stays for the user to correct."""
    owners: dict[str, set[str]] = {}
    for host in hosts:
        m = re.fullmatch(r"([a-z]+)-?(\d{1,3})", host.lower())
        if m is None:
            continue
        for name in (m[1], *_NAME_PARTS.get(m[1], ())):
            for digits in _said(m[2]):
                owners.setdefault(f"{name} {digits}", set()).add(host)
    text_ = recognised.translate(_APOSTROPHES).strip()
    for term, pattern in _TERMS.items():
        text_ = pattern.sub(term, text_)
    for form in sorted(owners, key=len, reverse=True):
        if len(owners[form]) > 1:
            continue
        [host] = owners[form]
        said = re.escape(form).replace(r"\ ", "[ -]?")
        end = _SUFFIX if _article(form) else f"(?:{_SUFFIX}|{_END})"
        text_ = re.sub(
            rf"(?<![\w'-]){said}{end}",
            lambda m, h=host: f"{h} {m[1]}" if m[1] else h,  # type: ignore[misc]
            text_,
            flags=re.IGNORECASE,
        )
    return text_


async def _open(
    engine: AsyncEngine, settings: Settings, now: datetime, actor: Actor, action: str
) -> None:
    if not settings.assistant_voice_enabled:
        raise AssistantError(404, "speech is disabled (ASSISTANT_VOICE_ENABLED=false)", "disabled")
    await gate(engine, settings)
    window = settings.assistant_rate_limit_window_seconds
    async with engine.connect() as conn:
        used = await conn.scalar(
            text(
                "SELECT count(*) FROM audit_logs WHERE action = :a AND ts > :since "
                "AND actor_type = 'user' AND actor_id = :u"
            ),
            {"a": action, "since": now - timedelta(seconds=window), "u": actor.actor_id},
        )
    if used >= settings.assistant_voice_rate_limit_count:
        raise AssistantError(
            429,
            f"rate limit: {settings.assistant_voice_rate_limit_count} per {window // 60} minutes",
            "rate_limit",
        )


async def _post(settings: Settings, path: str, **body: Any) -> httpx.Response:
    try:
        async with httpx.AsyncClient(timeout=settings.assistant_voice_timeout_seconds) as c:
            r = await c.post(settings.assistant_voice_url + path, **body)
    except httpx.HTTPError as e:
        raise AssistantError(
            503, f"the speech service does not answer ({type(e).__name__})", "voice_down"
        ) from e
    if r.status_code == 200:
        return r
    if r.status_code in (413, 422):
        raise AssistantError(r.status_code, str(r.json().get("detail", "bad audio")), "bad_audio")
    if r.status_code == 503:
        raise AssistantError(503, "the speech service is busy, try again", "voice_busy")
    raise AssistantError(502, f"the speech service failed (HTTP {r.status_code})", "voice_failed")


async def transcribe(
    engine: AsyncEngine, settings: Settings, now: datetime, actor: Actor, wav: bytes
) -> dict[str, Any]:
    await _open(engine, settings, now, actor, HEARD)
    r = await _post(settings, "/stt", content=wav, headers={"Content-Type": "audio/wav"})
    got = r.json()
    async with engine.begin() as conn:
        hosts = await conn.scalars(text("SELECT hostname FROM servers WHERE is_active"))
        words = heard(got["text"], hosts)
        details = {"audio_s": got["audio_s"], "took_s": got["took_s"], "chars": len(words)}
        await _audit(conn, now, actor, HEARD, None, details)
    return {"text": words, "audio_s": got["audio_s"], "took_s": got["took_s"]}


def to_speak(answer: str) -> str:
    """The whole answer, or its sentences up to the limit and a word that the rest is on screen."""
    if len(answer) <= MAX_SPOKEN:
        return answer
    head = answer[: MAX_SPOKEN - len(REST_ON_SCREEN)]
    ends = [m.end() for m in _SENTENCE.finditer(head)]
    cut = ends[-1] if ends else (head.rfind(" ") if " " in head else len(head))
    return head[:cut].rstrip() + REST_ON_SCREEN


async def speak(
    engine: AsyncEngine, settings: Settings, now: datetime, actor: Actor, message_id: UUID
) -> bytes:
    await _open(engine, settings, now, actor, SPOKEN)
    async with engine.connect() as conn:
        answer = await conn.scalar(
            text(
                "SELECT m.content FROM assistant_messages m "
                "JOIN assistant_sessions s ON s.id = m.session_id "
                "WHERE m.id = :m AND m.role = 'assistant' AND s.actor = :a"
            ),
            {"m": message_id, "a": f"user:{actor.actor_id}"},
        )
    if not answer:
        raise AssistantError(404, "no such answer", "not_found")
    spoken = to_speak(answer)
    r = await _post(settings, "/tts", json={"text": spoken})
    async with engine.begin() as conn:
        await _audit(conn, now, actor, SPOKEN, message_id, {"chars": len(spoken)})
    return r.content


async def _audit(
    conn: AsyncConnection,
    now: datetime,
    actor: Actor,
    action: str,
    message_id: UUID | None,
    details: dict[str, Any],
) -> None:
    await audit_event(
        conn, now, actor_id=actor.actor_id, action=action, details=details, ip=actor.ip,
        entity_type="assistant_message" if message_id else None, entity_id=message_id,
    )  # fmt: skip
