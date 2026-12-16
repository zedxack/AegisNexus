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
    """Knowledge topics; `strict` ones are identity facts (README of the config file)."""

    by_name: tuple[tuple[str, Matcher], ...]
    strict: frozenset[str]

    def of(self, value: str) -> set[str]:
        return {name for name, m in self.by_name if m.hit(value)}

    def hit(self, value: str) -> bool:
        return any(m.hit(value) for _, m in self.by_name)

    def note_answers(self, question: str, note: str, hosts: tuple[str, ...]) -> bool:
        """May this approved note answer this question? For a strict topic of the question the
        note must hit the same topic; a note that names servers must name one the question names
        (when the question names any). Plain substring checks, no model."""
        q_hosts = {h for h in hosts if h in question.lower()}
        n_hosts = {h for h in hosts if h in note.lower()}
        if q_hosts and n_hosts and not q_hosts & n_hosts:
            return False
        need = self.of(question) & self.strict
        return not need or bool(need & self.of(note))


@dataclass(frozen=True)
class Intent:
    knowledge: Topics
    action: Matcher


_NONE = Matcher((), ())
EMPTY = Intent(Topics((), frozenset()), _NONE)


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
    topics = (data.get("knowledge") or {}).get("topics") or {}
    if not isinstance(topics, dict):
        raise ValueError("knowledge.topics must be a mapping")
    by_name = tuple((str(k), _matcher(v)) for k, v in topics.items())
    strict = frozenset(str(k) for k, v in topics.items() if isinstance(v, dict) and v.get("strict"))
    return Intent(Topics(by_name, strict), _matcher(data.get("action")))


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
