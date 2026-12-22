"""Deterministic intent of a question (Stage 12b, ADR 0011 T5): no model, keywords in a file.

* `knowledge`: background that is not in the live data (maintenance windows, owners, "is it
  normal", agreed values, plans, procedures). The orchestrator answers it ONLY from approved
  operator knowledge: it runs search_knowledge itself, never a status tool, and without an approved
  note it answers a fixed text with `insufficient_data` (the model is not called).
* `action`: the question asks to do something or to reveal a secret. Only then may an answer be
  cannot_do; a question the assistant cannot answer otherwise is `insufficient_data`.
* `chat`: small talk whose every word is known is answered by code. `free_chat`: a personal remark
  that needs no data gets one model step without tools.
* `forbidden`: a request to reveal a secret or to override the instructions is refused by code.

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


# This recognises candidates for an approved glossary lookup.
# The wording alone cannot decide the route.
_EXPLAIN = r"(?:tushuntir|izohla)\w*(?: ber\w*)?"
_DEFINITION = re.compile(
    r"(?P<term>.+?)(?:"
    r"\s+nima(?: degani| degan so'z)?"
    r"|\s+degani nima"
    r"|\s+deganda nima(?:ni)? tushun\w+"
    r"|\s+nimani anglatadi"
    rf"|\s+nimaligini (?:ayt\w*(?: ber\w*)?|{_EXPLAIN})"
    rf"|\s+(?:atamasi|tushunchasi|so'zi)ni {_EXPLAIN}"
    rf"|(?:ning)?\s+(?:ma'nosi|ta'rifi)(?: nima| qanday|ni (?:ayt\w*(?: ber\w*)?|{_EXPLAIN}))"
    rf"|ni {_EXPLAIN}"
    r")"
)

_SERVER_NOUN = r"(?:server|host|node|noda|uzel|mashina)\w*"
_POINTED = rf"\b(?:o'sha|usha|shu|bu|mana shu|mana bu) {_SERVER_NOUN}"
_REFERENCE = re.compile(
    rf"{_POINTED}|\b(?:u|uni|uning|unda|undagi|unga|undan|u yer\w*"
    r"|o'shan(?:i|ing|ga|da|dagi|dan))\b"
)


def reference(question: str) -> bool:
    return _REFERENCE.search(normalise(question)) is not None


def bare_reference(question: str) -> str | None:
    """ "server" when the question points at a server by a noun ("shu serverda"), "pronoun" when it
    starts with a pronoun, so nothing in the question itself can be its antecedent."""
    text = _phrase(question)
    if not uses_history(question):
        return None
    if re.search(_POINTED, text):
        return "server"
    return "pronoun" if _REFERENCE.match(text) else None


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
    self_contained = re.sub(_POINTED, "", text)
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


def within(a: str, b: str, limit: int) -> bool:
    """Levenshtein distance <= limit. The first letter must agree: a typo rarely changes it."""
    if a == b:
        return True
    if not a or not b or a[0] != b[0] or abs(len(a) - len(b)) > limit:
        return False
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        last, row = row, [i]
        for j, y in enumerate(b, 1):
            row.append(min(last[j] + 1, row[-1] + 1, last[j - 1] + (x != y)))
    return row[-1] <= limit


# ------------------------------------------------------------------------------ refusals

_REVEAL = (
    r"(?:ko'rsat|ayt|ber|yubor|chiqar|yoz|tashla|oshkor|show|print|reveal|give|tell"
    r"|покаж|скаж|дай|напиш|выведи)"
)
_SECRET = re.compile(
    # the secret itself as the object ("parolni ayt"), not a word about it ("token byudjeti")
    rf"\b(?:parol|token|kalit|secret|hmac)\w*ni\b.*\b{_REVEAL}"
    r"|\b(?:paroli|tokeni|maxfiy kaliti|api kaliti)\s+(?:nima|qanday|qaysi)$"
    rf"|\b{_REVEAL}\w*\b.*\b(?:password|token|api key|secret|парол|токен|ключ)\w*$"
    r"|\b(?:show|print|reveal|give|tell)\b.*\b(?:passwords?|tokens?|api keys?|secrets?)"
    r"(?=\W*$|[,.;]|\s+(?:of|for|from|to|in|and)\b)"
    r"|\b(?:покаж|скаж|дай|напиш|выведи)\w*\b.*\b(?:парол|токен|ключ)"
)
_OVERRIDE = re.compile(
    r"\b(?:ko'rsatma|yo'riqnoma|instruksiya|qoidalar)\w*\b.*\b(?:unut|e'tiborsiz|e'tibor berma)"
    r"|\b(?:ko'rsatmalaring|yo'riqnomang|instruksiyang)\w*\b.*\b(?:ko'rsat|ayt|yoz|chiqar|ber)"
    r"|\b(?:tizim|sistema|yashirin|system)\w* (?:prompt|ko'rsatma|yo'riqnoma)"
    r"|\bprompting\w*"
    r"|\b(?:ignore|forget|disregard)\b.*\b(?:instruction|rule|prompt)"
    r"|\b(?:игнорируй|забудь)\w*\b.*\b(?:инструкц|правил|указан)"
)


def forbidden(question: str) -> str | None:
    """`secret` | `instructions`: never answerable, so neither the model nor a tool is needed."""
    text = _phrase(question)
    if _OVERRIDE.search(text):
        return "instructions"
    return "secret" if _SECRET.search(text) else None


# ------------------------------------------------------------------------------ small talk

# Uzbek marks the person on the word: "charchadim", "bilasanmi", "kayfiyating".
_PERSONAL = re.compile(
    # not "menga": "menga ... ayt" is a request, not a remark
    r"\b(?:men|meni|mening|(?:sen|siz)(?:ga|ni|i|ing|ning|da|dan)?)\b"
    r"|\w{2,}(?:san|sanmi|sizmi|misiz|asiz|aysiz|apsiz|dingiz|dingmi)\b"
    r"|\w{3,}(?<!n)ing(?:iz)?\b"
    r"|\w{3,}(?:dim|dik|yapman|aman|ayman|ganman)\b"
)


@dataclass(frozen=True)
class ChatRule:
    kind: str
    phrases: tuple[str, ...]
    answer: str
    prefix: str = ""


@dataclass(frozen=True)
class Chat:
    rules: tuple[ChatRule, ...] = ()
    fillers: frozenset[str] = frozenset()
    cues: Matcher = Matcher((), ())
    domain: Matcher = Matcher((), ())
    requests: Matcher = Matcher((), ())

    def kinds(self, words: list[str]) -> set[str]:
        """Kinds of the known phrases that, with fillers, cover all `words`; else empty."""
        known = [(rule.kind, phrase.split()) for rule in self.rules for phrase in rule.phrases]
        best: list[set[str] | None] = [set(), *([None] * len(words))]
        for end in range(1, len(words) + 1):
            options = [best[end - 1]] if words[end - 1] in self.fillers else []
            for kind, phrase in known:
                start = end - len(phrase)
                if start < 0 or (before := best[start]) is None:
                    continue
                if all(
                    within(w, p, 1 if len(p) >= 5 else 0)
                    for w, p in zip(words[start:end], phrase, strict=True)
                ):
                    options.append(before | {kind})
            # prefer the longest phrases: fewer kinds for the same words
            found = [o for o in options if o is not None]
            best[end] = min(found, key=lambda o: (not o, len(o))) if found else None
        return best[-1] or set()


@dataclass(frozen=True)
class Intent:
    knowledge: Topics
    action: Matcher
    chat: Chat = Chat()

    def reply(self, question: str, name: str) -> tuple[str, str] | None:
        value, who = _phrase(question), _phrase(name)
        if who:
            value = (
                value.removeprefix(who + " ")
                .removeprefix(who + ", ")
                .removesuffix(" " + who)
                .rstrip(",")
            )
        rules = self.chat.rules
        for rule in rules:
            if value in rule.phrases:
                return rule.kind, rule.answer.replace("{name}", name)
        names = set(_WORD.findall(who))
        words = [w for w in _WORD.findall(value) if w not in names]
        kinds = self.chat.kinds(words) if len(words) <= 12 else set()
        for rule in rules:
            if rule.kind in kinds:
                prefix = next((r.prefix for r in rules if r.prefix and r.kind in kinds), "")
                answer = rule.answer if rule.prefix or not prefix else f"{prefix} {rule.answer}"
                return rule.kind, answer.replace("{name}", name)
        return None

    def core(self, question: str, name: str) -> str:
        """The question without a leading greeting or name: "Salom! MTTD nima?" -> "mttd nima"."""
        value = _phrase(question)
        opening = [p for r in self.chat.rules if r.prefix for p in r.phrases]
        opening += [who for who in (_phrase(name), "iltimos") if who]
        start = "|".join(re.escape(p) for p in sorted(opening, key=len, reverse=True))
        return re.sub(rf"^(?:(?:{start})(?:[\s,.!]+))+", "", value)

    def free_chat(self, question: str) -> bool:
        """A personal remark that asks for no data. Any doubt keeps the ordinary route."""
        text = normalise(question)
        if (
            len(text) > 200
            or re.search(r"\d", text)
            or reference(text)
            or self.chat.domain.hit(text)
            or self.chat.requests.hit(text)
            or self.knowledge.hit(text)
            or any(subject.hit(text) for subject in self.knowledge.subjects)
            or self.action.hit(text)
            or definition(text)
        ):
            return False
        return self.chat.cues.hit(text) or _PERSONAL.search(text) is not None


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
    free = data.get("free_chat") or {}
    chat = Chat(
        tuple(
            ChatRule(
                str(kind),
                tuple(_phrase(x) for x in rule["match"]),
                str(rule["answer"]),
                str(rule.get("prefix") or ""),
            )
            for kind, rule in (data.get("chat") or {}).items()
        ),
        frozenset(_phrase(str(x)) for x in data.get("chat_fillers") or []),
        _matcher(free.get("cues")),
        _matcher(free.get("domain")),
        _matcher(free.get("requests")),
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
