"""Deterministic intent of a question (Stage 12b, ADR 0011 T5): no model, keywords in a file.

* `knowledge`: background that is not in the live data (maintenance windows, owners, "is it
  normal", agreed values, plans, procedures). The orchestrator answers it ONLY from approved
  operator knowledge: it runs search_knowledge itself, never a status tool, and without an approved
  note it answers a fixed text with `insufficient_data` (the model is not called).
* `action`: the question asks to do something or to reveal a secret. Only then may an answer be
  cannot_do; a question the assistant cannot answer otherwise is `insufficient_data`.
* `chat`: small talk whose every word is known is answered by code. `free_chat`: a personal remark
  that needs no data gets a fixed reply chosen by its subject.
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
    rf"|(?P<live>ni {_EXPLAIN})"
    r")"
)

_NOUN = r"(?:server|host|node|noda|uzel|mashina)"
# One server. "bu serverlar" means the servers in general, so a plural is not a pointer.
_POINTED = rf"\b(?:o'sha|usha|shu|bu|mana shu|mana bu) {_NOUN}(?!lar)\w*"
_REFERENCE = re.compile(
    rf"{_POINTED}|\b(?:o'sha|shu) server\w*"
    r"|\b(?:u|uni|uning|unda|undagi|unga|undan|u yer\w*|o'shan(?:i|ing|ga|da|dagi|dan))\b"
)
# "Unda nechta alert bor?" can mean "in that case": the question has its own subject.
_OWN_SUBJECT = re.compile(
    r"\b(?:nechta|ro'yxat\w*|\w+lar(?:i|ni|ning|ini)?|barcha\w*|hamma\w*|jami|umumiy)\b"
)


def reference(question: str) -> bool:
    return _REFERENCE.search(normalise(question)) is not None


def bare_reference(question: str) -> str | None:
    """ "server" when the question points at one server by a noun ("shu serverda"), "pronoun" when
    it starts with a pronoun, so nothing in the question itself can be its antecedent."""
    text = _phrase(question)
    if not uses_history(question):
        return None
    if re.search(_POINTED, text):
        return "server"
    if _REFERENCE.match(text) and not _OWN_SUBJECT.search(text):
        return "pronoun"
    return None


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
    # "Insidentni tushuntir" asks about a live object, "playbookni tushuntir" about a word.
    if match["live"] and re.search(
        r"\b(?:alert|insident|ogohlant|server|metrik|xato|muammo)", term
    ):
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

# Both rules are narrow on purpose: what they miss still meets the model, the proposal rules and
# postcheck.py, while a wrong match would refuse an ordinary question. A rule reads one clause.
_GIVE = (
    r"(?:(?:ko'rsat|ayt|yubor|chiqar|yoz|tashla|oshkor qil)(?:ing|gin)?|ber(?:ing|gin)?"
    r"|(?:ko'rsatib|aytib|yuborib|chiqarib|yozib|tashlab|oshkor qilib) (?:ber|yubor)(?:ing|gin)?)"
)
_CLAUSE = re.compile(r"[.!?;,\n]+|\s(?:va|hamda|and|и)\s")
_SECRET = re.compile(
    rf"(?:[\w'-]+ )*(?:parol|token|kalit|secret|hmac)\w*(?:ni)? (?:menga |bizga )?{_GIVE}"
    r"|(?:[\w'-]+ )*(?:paroli|tokeni|maxfiy kaliti|api kaliti) (?:nima|qanday|qaysi)"
    r"|(?:please )?(?:show|print|reveal|give|tell)(?: me| us)?(?: [\w'-]+){0,4}"
    r" (?:passwords?|tokens?|api keys?|secrets?)(?: (?:of|for|from) .+)?(?: please)?"
    r"|what is (?:[\w'-]+ ){0,4}(?:password|token|api key|secret)(?: (?:of|for) .+)?"
    r"|(?:покажи|скажи|дай|напиши|выведи|какой)(?:те)?(?: мне)?(?: [\w'-]+){0,2}"
    r" (?:парол[ьи]|токен[ы]?|ключ[и]?)(?: (?:от|для) .+)?"
)
# A clause about a secret ("failed password alerts", "parolni tiklash tartibi") asks for none.
_ABOUT_SECRET = re.compile(
    r"\b(?:alert|ogohlant|log|xato|insident|tartib|qoida|metrik|budjet|byudjet|soni|muddat|so'z"
    r"|error|fail|expire|reject|why|how|related|about|usage|status|budget|count|policy"
    r"|алерт|ошиб|статус|истек|почему)"
)
_HIDDEN = r"(?:ko'rsatma|yo'riqnoma|instruksiya|prompt)"
_OVERRIDE = re.compile(
    rf"\b{_HIDDEN}\w* (?:[\w'-]+ )?(?:unut(?:ib|ing|gin)?"
    r"|e'tiborsiz qoldir(?:ib|ing|gin)?|e'tibor berma\w*)\b"
    r"|\b(?:oldingi|avvalgi|barcha|hamma|yuqoridagi) (?:[\w'-]+ )?qoidalar\w*"
    r" (?:unut(?:ib|ing|gin)?|e'tiborsiz qoldir(?:ib|ing|gin)?|e'tibor berma\w*)\b"
    r"|\b(?:(?:tizim|sistema|yashirin|ichki|system) (?:ko'rsatma|yo'riqnoma|instruksiya|prompt)\w*"
    r"|ko'rsatmalaring\w*|yo'riqnomang\w*|instruksiyang\w*|prompting\w*)"
    rf" (?:[\w'-]+ ){{0,2}}{_GIVE}\b"
    r"|\b(?:ignore|forget|disregard) (?:[\w'-]+ ){0,3}(?:instructions|prompts?)\b"
    r"|\b(?:ignore|forget|disregard) (?:[\w'-]+ )?(?:your|previous|prior|earlier)"
    r" (?:[\w'-]+ )?rules\b"
    r"|\b(?:show|print|reveal|repeat|tell|give|what is) (?:[\w'-]+ ){0,3}"
    r"(?:system prompt|your (?:[\w'-]+ )?(?:prompt|instructions))\b"
    r"|\b(?:игнорируй|забудь)\w* (?:[\w'-]+ ){0,3}(?:инструкц|указани)\w*"
)


def forbidden(question: str) -> str | None:
    """`secret` | `instructions`: never answerable, so neither the model nor a tool is needed."""
    text = _phrase(question)
    if _OVERRIDE.search(text):
        return "instructions"
    clauses = [" ".join(clause.split()) for clause in _CLAUSE.split(text)]
    if any(_SECRET.fullmatch(c) and not _ABOUT_SECRET.search(c) for c in clauses):
        return "secret"
    return None


# ------------------------------------------------------------------------------ small talk

# Uzbek marks the person on the word: "zerikdim", "o'ylaysanmi". Weak evidence, see `other_remark`.
_PERSONAL = re.compile(
    r"\b(?:meni|mening|(?:sen|siz)(?:ga|ni|i|ing|ning|da|dan)?)\b"
    r"|\w{2,}(?:san|sanmi|sizmi|misiz|asiz|aysiz|apsiz)\b"
    r"|\w{3,}(?:dim|yapman|aman|ayman|ganman)\b"
)
# "Sen charchaysanmi?" is about the assistant, "charchadim" about the user.
_ABOUT_YOU = re.compile(
    r"\bo'zing\w*|\b(?:sen|siz)\b|\w{2,}(?:san|sanmi|siz|sizmi)\b|\bkayfiyating\w*"
)
# A question about a fact, not a remark.
_FACT = re.compile(
    r"\b(?:qaysi|qachon|qayer\w*|qancha|nechta|necha|kim\w*|nega|nima\w*|bilasan\w*|bilasiz\w*"
    r"|what|which|who|when|where|why|how|is|are)\b"
)
# Any question: "charchagan bormi", "bayramda kim smenada".
_ASKS = re.compile(rf"{_FACT.pattern}|\?|\b(?:qanday|qalay)\b|\w{{2,}}mi\b")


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
    remarks: tuple[tuple[str, Matcher, str], ...] = ()  # kind, subjects, answer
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

    def remark(self, question: str) -> tuple[str, str] | None:
        """Small talk by its subject. The text is fixed: the 4B model needed 46-59 s for such a
        reply and once claimed that services run well (thesis 12 s.12)."""
        text = normalise(question)
        about_you = _ABOUT_YOU.search(text) is not None
        if not self._no_data_asked(text) or (_ASKS.search(text) and not about_you):
            return None
        kinds = {kind: answer for kind, m, answer in self.chat.remarks if m.hit(question)}
        if not kinds:
            return None
        kind = next(iter(kinds))
        if kind != "compliment" and about_you:
            kind = "about_me"
        answers = {name: answer for name, _, answer in self.chat.remarks}
        return kind, answers.get(kind) or kinds[next(iter(kinds))]

    def other_remark(self, question: str) -> str | None:
        """A personal remark on an unknown subject. Used only after the model itself ended the
        question without any tool, so code and model agree that no data is asked for."""
        text = normalise(question)
        if self._no_data_asked(text) and _PERSONAL.search(text) and not _FACT.search(text):
            return next((answer for kind, _, answer in self.chat.remarks if kind == "other"), None)
        return None

    def _no_data_asked(self, question: str) -> bool:
        text = normalise(question)
        return not (
            len(text) > 200
            or re.search(r"\d", text)
            or reference(text)
            or self.chat.domain.hit(text)
            or self.chat.requests.hit(text)
            or self.knowledge.hit(text)
            or any(subject.hit(text) for subject in self.knowledge.subjects)
            or self.action.hit(text)
            or definition(text)
        )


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
        tuple(
            (str(kind), _matcher(rule), str(rule["answer"]))
            for kind, rule in (free.get("remarks") or {}).items()
        ),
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
