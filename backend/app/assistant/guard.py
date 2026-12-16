"""Abusive-language pre-check (ADR 0011 T5): deterministic, before the model, config in a file.

A match never leaves this module as text: callers get a bool, the answer is a fixed neutral
paragraph, the audit gets the flag name `abusive`. Missing/invalid config disables the check
(logged once, without any word): it is a courtesy filter, not an access control.
"""

import logging
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import yaml

log = logging.getLogger(__name__)

NEUTRAL = (
    "Men serverlar monitoringi bo'yicha yordamchiman: serverlar holati, alertlar, insidentlar "
    "va amallar haqida savol bering. Qo'pol so'zlarga javob bermayman."
)
FLAG = "abusive"

_APOSTROPHES = str.maketrans({"ʻ": "'", "ʼ": "'", "’": "'", "‘": "'", "`": "'", "´": "'", "ё": "е"})
_WORD = re.compile(r"[\w']+", re.UNICODE)


_REPEAT = re.compile(r"(\w)\1{2,}", re.UNICODE)


def normalise(value: str) -> str:
    """Lower case, apostrophe look-alikes -> ', ё -> е; a letter repeated 3+ times -> once."""
    return _REPEAT.sub(r"\1", value.lower().translate(_APOSTROPHES))


@dataclass(frozen=True)
class Profanity:
    words: frozenset[str]
    prefixes: tuple[str, ...]
    phrases: tuple[str, ...]

    def hit(self, value: str) -> bool:
        text = normalise(value)
        if any(p in text for p in self.phrases):
            return True
        for w in _WORD.findall(text):
            w = w.strip("'")
            if w in self.words or w.startswith(self.prefixes):
                return True
        return False


EMPTY = Profanity(frozenset(), (), ())


@lru_cache(maxsize=4)
def _load(path: str, mtime: float) -> Profanity:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    words: set[str] = set()
    prefixes: list[str] = []
    phrases: list[str] = []
    for lang in data.values():
        words.update(normalise(str(w)) for w in lang.get("words") or [] if str(w).strip())
        prefixes += [normalise(str(p)) for p in lang.get("prefixes") or [] if str(p).strip()]
        phrases += [normalise(str(p)) for p in lang.get("phrases") or [] if str(p).strip()]
    return Profanity(frozenset(words), tuple(dict.fromkeys(prefixes)), tuple(phrases))


_warned = False


def load(path: Path) -> Profanity:
    """Cached per file modification time (an edit is picked up without a restart)."""
    global _warned
    try:
        return _load(str(path), path.stat().st_mtime)
    except Exception:  # unreadable or malformed: never turn into an error for every question
        if not _warned:
            log.error("abusive-language config unreadable: the pre-check is OFF")
            _warned = True
        return EMPTY
