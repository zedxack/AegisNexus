"""Deterministic intent of a question (Stage 12b, ADR 0011 T5): no model, keywords in a file.

* `knowledge`: background that is not in the live data (maintenance windows, owners, "is it
  normal", agreed values, plans, procedures). The orchestrator answers it ONLY from approved
  operator knowledge: it runs search_knowledge itself, never a status tool, and without an approved
  note it answers a fixed text with `insufficient_data` (the model is not called).
* `action`: the question asks to do something or to reveal a secret. Only then may an answer be
  cannot_do; a question the assistant cannot answer otherwise is `insufficient_data`.

Missing/invalid config: both detectors return False (logged once): the model path is the
pre-12b behaviour, never an error for every question.
"""

import logging
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import yaml

from app.assistant.guard import normalise

log = logging.getLogger(__name__)

NO_APPROVED = "Bu haqda tasdiqlangan ma'lumot yo'q."
_BROAD_TOPICS = frozenset({"normal", "procedure", "plans"})
_QUESTION_WORDS = frozenset(
    {
        "qancha",
        "qanday",
        "nechta",
        "qaysi",
        "bilan",
        "uchun",
        "haqida",
        "server",
        "serverda",
        "serverni",
        "serverning",
        "serverlar",
        "qayta",
        "ishga",
        "tushirish",
        "tushiriladi",
        "tartibi",
        "amal",
        "kerak",
        "bo'lgan",
        "bo'ladi",
        "what",
        "when",
        "does",
        "about",
    }
)
_WORD = re.compile(r"[\w']+", re.UNICODE)


@dataclass(frozen=True)
class Matcher:
    stems: tuple[str, ...]
    phrases: tuple[str, ...]

    def hit(self, value: str) -> bool:
        text = normalise(value)
        if any(p in text for p in self.phrases):
            return True
        return any(w.strip("'").startswith(self.stems) for w in _WORD.findall(text))


@dataclass(frozen=True)
class Topics:
    by_name: tuple[tuple[str, Matcher], ...]
    subjects: tuple[Matcher, ...] = ()

    def of(self, value: str) -> set[str]:
        return {name for name, m in self.by_name if m.hit(value)}

    def hit(self, value: str) -> bool:
        return any(m.hit(value) for _, m in self.by_name)

    def note_answers(self, question: str, note: str, hosts: tuple[str, ...]) -> bool:
        """Require the requested subjects, including host and metric, on the same note."""

        def named_hosts(value: str) -> set[str]:
            text = value.lower()
            return {h for h in hosts if re.search(rf"(?<![\w-]){re.escape(h)}(?![\d-])", text)}

        requested_hosts, note_hosts = named_hosts(question), named_hosts(note)
        topics = self.of(question)
        if requested_hosts != note_hosts or not topics <= self.of(note):
            return False
        anchors = [subject for subject in self.subjects if subject.hit(question)]
        if any(not subject.hit(note) for subject in anchors):
            return False
        if topics - _BROAD_TOPICS or anchors:
            return True

        # Similarity alone isn't evidence. A shared hostname isn't a subject either.
        def keywords(value: str) -> set[str]:
            return {
                w
                for w in _WORD.findall(normalise(value))
                if len(w) >= 4
                and w not in _QUESTION_WORDS
                and not self.hit(w)
                and not any(w in h.split("-") for h in hosts)
            }

        return bool(keywords(question) & keywords(note))


def _phrase(value: str) -> str:
    return " ".join(normalise(value).strip(" !?.,:;").split())


# This recognises candidates for an exact approved glossary lookup.
# The wording alone cannot decide the route.
_DEFINITION = re.compile(
    r"(?P<term>.+?)\s+(?:nima(?: degani)?|deganda nima tushuniladi|atamasini tushuntir)"
)


_REFERENCE = re.compile(
    r"\b(?:u|uni|uning|unda|unga|undan|o'sha server\w*|shu server\w*|o'shanda)\b"
)


def reference(question: str) -> bool:
    return _REFERENCE.search(normalise(question)) is not None


_SERVER_WORD = r"(?:server|host|node)\w*"
_SERVER_SELECTION = re.compile(
    r"\b(?:qaysi|barcha|har bir|boshqa|qolgan)\s+"
    rf"(?:(?:faol|nofaol|ishlayotgan)\s+)?{_SERVER_WORD}\b"
    rf"|\b{_SERVER_WORD}\s+(?:qaysi|ro'yxat)\w*\b"
    rf"|\b(?:eng|ro'yxat\w*)\b[^?.!]*\b{_SERVER_WORD}\b"
    r"|\bqaysi biri\b"
)


def uses_history(question: str) -> bool:
    text = normalise(question)
    # Ranking alert rules on "that server" still refers to a previous host.
    self_contained = re.sub(r"\b(?:o'sha|shu) server\w*\b", "", text)
    return bool(_REFERENCE.search(text) and not _SERVER_SELECTION.search(self_contained))


def definition(question: str) -> str | None:
    match = _DEFINITION.fullmatch(_phrase(question))
    if not match:
        return None
    term = match["term"].rstrip(" —-").removesuffix(" degani").strip()
    if not term or len(term.split()) > 4 or reference(term):
        return None
    if re.search(
        r"\b(?:hozir|bugun|kecha|qiymati|holati|paroli|tokeni|kaliti|passwordi)\b|\b\w+-\d+\b",
        term,
    ):
        return None
    return term


@dataclass(frozen=True)
class Intent:
    knowledge: Topics
    action: Matcher
    chat: tuple[tuple[str, tuple[str, ...], str], ...] = ()

    def reply(self, question: str, name: str) -> tuple[str, str] | None:
        value, who = _phrase(question), _phrase(name)
        if who:
            value = (
                value.removeprefix(who + " ")
                .removeprefix(who + ", ")
                .removesuffix(" " + who)
                .rstrip(",")
            )
        for kind, phrases, answer in self.chat:
            if value in phrases:
                return kind, answer.replace("{name}", name)
        return None


_NONE = Matcher((), ())
EMPTY = Intent(Topics(()), _NONE)


def _matcher(section: object) -> Matcher:
    sec = section if isinstance(section, dict) else {}
    stems = [normalise(str(s)) for s in sec.get("stems") or [] if str(s).strip()]
    phrases = [normalise(str(p)) for p in sec.get("phrases") or [] if str(p).strip()]
    bad = [s for s in stems if not _WORD.fullmatch(s)]
    if bad:  # a stem is matched against single words: one with a space would never match
        raise ValueError(f"stems must be single words ({len(bad)} are not)")
    return Matcher(tuple(dict.fromkeys(stems)), tuple(dict.fromkeys(phrases)))


@lru_cache(maxsize=4)
def _load(path: str, mtime: float) -> Intent:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    knowledge = data.get("knowledge") or {}
    topics = knowledge.get("topics") or {}
    subjects = tuple(_matcher(value) for value in (knowledge.get("subjects") or {}).values())
    if not isinstance(topics, dict):
        raise ValueError("knowledge.topics must be a mapping")
    by_name = tuple((str(k), _matcher(v)) for k, v in topics.items())
    chat = tuple(
        (str(kind), tuple(_phrase(x) for x in rule["match"]), str(rule["answer"]))
        for kind, rule in (data.get("chat") or {}).items()
    )
    return Intent(Topics(by_name, subjects), _matcher(data.get("action")), chat)


_warned = False


def load(path: Path) -> Intent:
    global _warned
    try:
        return _load(str(path), path.stat().st_mtime)
    except Exception:
        if not _warned:
            log.error("assistant intent config unreadable: knowledge routing is OFF")
            _warned = True
        return EMPTY
