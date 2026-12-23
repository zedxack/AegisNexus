"""Speech for the assistant page (ADR 0012): the backend's side of the `assistant-voice` service.

Two ways to speak. The microphone button fills the question box: the user reads the text, corrects
it and sends it. In a conversation, which the user switches on, a clip counts only when it starts
(or ends) with the assistant's name; what was said to nobody is dropped here, before it reaches the
page, a log or the audit. Speech can ask, never act: a proposal is still accepted by hand.

Only a stored answer or one of the fixed PHRASES is read aloud, never text sent by the browser. No
audio is stored; the audit holds lengths and times, not words."""

import contextlib
import re
import time
from collections import defaultdict, deque
from collections.abc import AsyncGenerator, Iterable
from datetime import datetime, timedelta
from difflib import SequenceMatcher
from typing import Any, Literal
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

Phrase = Literal["hello", "listening", "checking", "unclear", "failed", "bye"]
PHRASES: dict[Phrase, str] = {
    "hello": "Assalomu alaykum. Men {name}man. Savolingiz bo'lsa, ismimni ayting.",
    "listening": "Eshitaman.",
    "checking": "Tekshiryapman.",
    "unclear": "Kechirasiz, tushunmadim.",
    "failed": "Kechirasiz, bu savolga javob bera olmadim.",
    "bye": "Xo'p, shu yerdaman.",
}
CLIPS_PER_MINUTE = 60  # of a conversation, per user: more than anyone can say
RETRY_AFTER = {"voice_busy": 2, "clip_limit": 10}  # seconds; other refusals do not pass by waiting
# How people ask aloud -> the same question in the words that code answers at once (`facts.detect`),
# without the minute the model needs. The page shows the question that was asked.
_WARNINGS = r"(?:alert|ogohlantirish|insident|muammo)(?:lar)?"
_ALOUD = {
    "Serverlar holati qanday?": re.compile(
        r"(?:hozir )?(?:(?:serverlar|tizim)(?:imiz)? (?:qanday|qalay|qanday ishlayapti|nima gap"
        r"|holatini (?:ayt|aytib ber)|haqida (?:ayt|aytib ber))"
        r"|(?:ahvol|vaziyat|holat|ishlar) (?:qanday|qalay)|(?:holat|vaziyat)ni (?:ayt|aytib ber)"
        r"|(?:holat haqida )?hisobot ber|nima yangilik(?:lar)?(?: bor)?"
        rf"|(?:(?:ochiq|yangi|yonib turgan|hal bo'lmagan|biror) )?{_WARNINGS} (?:bormi|yo'qmi)"
        rf"|nechta (?:ochiq |yangi )?{_WARNINGS} (?:bor|ochiq))"
    ),
    "Qaysi serverda CPU eng yuqori?": re.compile(
        r"(?:hozir )?(?:eng (?:ko'p )?yuklangan server qaysi|qaysi server eng (?:ko'p )?yuklangan)"
    ),
    "Qaysi serverda disk eng to'la?": re.compile(
        r"(?:hozir )?(?:disk(?:i)? eng to'la server qaysi|qaysi server(?:da|ning) (?:diski?|joy)"
        r" (?:kam|oz) qol(?:di|gan)|disklar qanday)"
    ),
}
_GREETINGS = {"hey", "xey", "ey", "hoy", "salom", "assalomu", "alaykum", "ok", "okey", "mister"}
_STOP = re.compile(
    r"(?:bo'ldi |xo'p |katta )*(?:to'xta(?:t|ng)?|jim(?: bo'l)?|bas|bo'ldi|yetarli|kerak emas"
    r"|bekor(?: qil)?|xayr|rahmat)(?: rahmat| xayr| bo'ldi)*"
)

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


def _is_name(word: str, name: str, alike: float = 0.75) -> bool:
    """The recogniser spells a foreign name by ear: "jarviz", "charvis"."""
    if len(name) < 5:
        return word == name
    return SequenceMatcher(None, word, name).ratio() >= alike


def addressed(recognised: str, name: str) -> str | None:
    """What was said to the assistant: the words after its name, also when a greeting comes first,
    or before it ("serverlar qanday, Jarvis?"). None: the words were not for the assistant."""
    words = recognised.translate(_APOSTROPHES).split()
    plain = [w.strip(",.!?:;-").lower() for w in words]
    name = name.lower()
    for i, word in enumerate(plain[:3]):
        if _is_name(word, name):
            return " ".join(words[i + 1 :])
        if len(plain) > i + 1 and _is_name(word + plain[i + 1], name, 0.9):  # "jar vis"
            return " ".join(words[i + 2 :])
        if word not in _GREETINGS:
            break
    if len(plain) > 1 and _is_name(plain[-1], name):
        return " ".join(words[:-1]).rstrip(" ,")
    return None


def _plain(said: str) -> str:
    return " ".join(re.sub(r"[^\w' -]+", " ", said.lower().translate(_APOSTROPHES)).split())


def wants_silence(said: str) -> bool:
    return _STOP.fullmatch(_plain(said)) is not None


def as_asked(said: str) -> str:
    """The question of a conversation: in the words that code can answer, when it is one of them."""
    words = re.sub(r"^(?:iltimos|qani|ayt-?chi) ", "", _plain(said))
    return next((q for q, aloud in _ALOUD.items() if aloud.fullmatch(words)), said)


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


def _down(e: httpx.HTTPError) -> AssistantError:
    return AssistantError(
        503, f"the speech service does not answer ({type(e).__name__})", "voice_down"
    )


def _refused(r: httpx.Response) -> AssistantError:
    if r.status_code in (413, 422):
        return AssistantError(r.status_code, str(r.json().get("detail", "bad audio")), "bad_audio")
    if r.status_code == 503:
        return AssistantError(503, "the speech service is busy, try again", "voice_busy")
    return AssistantError(502, f"the speech service failed (HTTP {r.status_code})", "voice_failed")


async def _recognise(settings: Settings, wav: bytes) -> dict[str, Any]:
    try:
        async with httpx.AsyncClient(timeout=settings.assistant_voice_timeout_seconds) as c:
            r = await c.post(
                settings.assistant_voice_url + "/stt",
                content=wav,
                headers={"Content-Type": "audio/wav"},
            )
    except httpx.HTTPError as e:
        raise _down(e) from e
    if r.status_code != 200:
        raise _refused(r)
    got: dict[str, Any] = r.json()
    return got


async def _speech(settings: Settings, words: str) -> AsyncGenerator[bytes]:
    """The samples as the service makes them. Closing this generator closes the connection, and
    the service stops."""
    timeout = settings.assistant_voice_timeout_seconds
    try:
        async with (
            httpx.AsyncClient(timeout=timeout) as c,
            c.stream("POST", settings.assistant_voice_url + "/tts", json={"text": words}) as r,
        ):
            if r.status_code != 200:
                await r.aread()
                raise _refused(r)
            async for chunk in r.aiter_bytes():
                yield chunk
    except httpx.HTTPError as e:
        raise _down(e) from e


async def _started(speech: AsyncGenerator[bytes]) -> AsyncGenerator[bytes]:
    """The same samples, after the first of them have come: until then a refusal is an error, not
    an answer cut short."""
    first = await anext(speech, b"")

    async def chunks() -> AsyncGenerator[bytes]:
        async with contextlib.aclosing(speech):
            yield first
            async for chunk in speech:
                yield chunk

    return chunks()


async def transcribe(
    engine: AsyncEngine, settings: Settings, now: datetime, actor: Actor, wav: bytes
) -> dict[str, Any]:
    await _open(engine, settings, now, actor, HEARD)
    got = await _recognise(settings, wav)
    words = await _heard(engine, now, actor, got, got["text"])
    return {"text": words, "audio_s": got["audio_s"], "took_s": got["took_s"]}


async def _heard(
    engine: AsyncEngine, now: datetime, actor: Actor, got: dict[str, Any], said: str
) -> str:
    async with engine.begin() as conn:
        hosts = await conn.scalars(text("SELECT hostname FROM servers WHERE is_active"))
        words = heard(said, hosts)
        details = {"audio_s": got["audio_s"], "took_s": got["took_s"], "chars": len(words)}
        await _audit(conn, now, actor, HEARD, None, details)
    return words


_clips: defaultdict[str, deque[float]] = defaultdict(deque)  # one backend process


def _count_clip(user: str) -> None:
    now, clips = time.monotonic(), _clips[user]
    while clips and clips[0] < now - 60:
        clips.popleft()
    if len(clips) >= CLIPS_PER_MINUTE:
        raise AssistantError(429, f"rate limit: {CLIPS_PER_MINUTE} clips per minute", "clip_limit")
    clips.append(now)


async def listen(
    engine: AsyncEngine,
    settings: Settings,
    now: datetime,
    actor: Actor,
    wav: bytes,
    *,
    named: bool,
) -> dict[str, str]:
    """One clip of a conversation. `named`: it counts only with the assistant's name in it.
    Event: `nothing` (not said to the assistant), `called` (only the name), `stop`, `question`."""
    await _open(engine, settings, now, actor, HEARD)
    _count_clip(actor.actor_id)
    got = await _recognise(settings, wav)
    said = addressed(got["text"], settings.assistant_name)
    if said is None:
        if named or not got["text"].strip():
            return {"event": "nothing", "text": ""}
        said = got["text"]
    if not said.strip():
        return {"event": "called", "text": ""}
    if wants_silence(said):
        return {"event": "stop", "text": ""}
    return {"event": "question", "text": as_asked(await _heard(engine, now, actor, got, said))}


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
) -> AsyncGenerator[bytes]:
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
    speech = await _started(_speech(settings, spoken))
    async with engine.begin() as conn:
        await _audit(conn, now, actor, SPOKEN, message_id, {"chars": len(spoken)})
    return speech


_phrases: dict[str, bytes] = {}  # text -> samples: made once per process


async def _phrase(settings: Settings, key: Phrase) -> bytes:
    words = PHRASES[key].format(name=settings.assistant_name)
    if words not in _phrases:
        _phrases[words] = b"".join([chunk async for chunk in _speech(settings, words)])
    return _phrases[words]


async def make_phrases(settings: Settings) -> None:
    """While the greeting plays: "Tekshiryapman." is needed when the language model is busy, and
    the two models together are several times slower than one."""
    with contextlib.suppress(AssistantError):
        for key in PHRASES:
            await _phrase(settings, key)


async def phrase(engine: AsyncEngine, settings: Settings, key: Phrase) -> bytes:
    """A fixed phrase of a conversation. Nobody's data, so no audit row and no limit."""
    if not settings.assistant_voice_enabled:
        raise AssistantError(404, "speech is disabled (ASSISTANT_VOICE_ENABLED=false)", "disabled")
    await gate(engine, settings)
    return await _phrase(settings, key)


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
