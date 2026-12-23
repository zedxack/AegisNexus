"""Text to speech: Gapiring Nano by Gapi (https://gapi.uz), CC BY 4.0, one voice, 24 kHz.

The text-to-symbols part follows nano.py of the Gapiring 0.2.0 package (MIT, copyright Gapi; the
licence is in LICENSE-gapiring): the model only knows the symbols that this code produces."""

import json
import re
import unicodedata
from pathlib import Path

import numpy as np

from aegis_voice.front import spoken
from aegis_voice.stt import session
from aegis_voice.wav import Audio

MAX_CHARS = 1500
PIECE = 200  # symbols the model speaks in one pass
PUNCTUATION = (",", ".", "?", "!", ";", ":", '"', "(", ")", "—", "…")
_QUOTES = str.maketrans(dict.fromkeys("“”«»„", '"'))
_LETTERS = re.compile(r"o'|g'|sh|ch|ng|[a-z']")


def normalise(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).translate(_QUOTES).lower()
    text = re.sub(r"\.{3,}", "…", text)
    text = re.sub(r"-{2,}|\s[-–]\s|–", "—", text)
    text = re.sub("c(?!h)", "k", re.sub("c(?=[eiy])", "s", text.replace("w", "v")))
    return re.sub(r"\s+", " ", text).strip()


class TextToSpeech:
    def __init__(self, folder: Path, threads: int) -> None:
        config = json.loads((folder / "nano.json").read_text(encoding="utf-8"))
        self.rate: int = config["sample_rate"]
        symbols: list[str] = config["symbols"]
        self.ids = {symbol: i for i, symbol in enumerate(symbols)}
        self.phones = set(symbols[5 + len(PUNCTUATION) :])
        self.model = session(folder / "nano.onnx", threads)

    def symbols(self, text: str) -> list[int]:
        """Symbol ids of one utterance; empty when there is nothing to pronounce."""
        out = ["<bos>"]
        for piece in re.findall(r"[a-z']+|[^a-z'\s]", normalise(text)):
            if piece in PUNCTUATION:
                if out[-1] != piece:
                    out.append(piece)
                continue
            word = _LETTERS.findall(piece.strip("'")) if re.match(r"[a-z']", piece) else []
            if word:
                out += (["<sp>"] if out[-1] in self.phones else []) + word
        out.append("<eos>")
        return [self.ids[x] for x in out] if any(x in self.phones for x in out) else []

    def _fit(self, part: str) -> list[list[int]]:
        ids = self.symbols(part)
        if len(ids) <= PIECE:
            return [ids] if ids else []
        clauses = re.split(r"(?<=[,;:—])\s+", part)
        if len(clauses) == 1:
            words = part.split(" ")
            if len(words) < 2:
                return []
            half = (len(words) + 1) // 2
            clauses = [" ".join(words[:half]), " ".join(words[half:])]
        return [ids for clause in clauses for ids in self._fit(clause)]

    def utterances(self, text: str) -> list[list[int]]:
        """Neighbouring sentences go together while they fit into one pass."""
        packed: list[str] = []
        for sentence in re.split(r"(?<=[.!?…])\s+", text.strip()):
            joined = f"{packed[-1]} {sentence}" if packed else ""
            if joined and len(self.symbols(joined)) <= PIECE:
                packed[-1] = joined
            else:
                packed.append(sentence)
        return [ids for part in packed for ids in self._fit(part)]

    def __call__(self, text: str) -> Audio:
        pieces = []
        for ids in self.utterances(spoken(text)):
            feed = {
                "tokens": np.array([ids], dtype=np.int64),
                "stress": np.zeros((1, len(ids)), dtype=np.int64),
                "voice": np.array([0], dtype=np.int64),
                "speed": np.array([1.0], dtype=np.float32),
                "pitch_shift": np.array([0.0], dtype=np.float32),
                "pitch_range": np.array([1.0], dtype=np.float32),
            }
            pieces.append(self.model.run(["audio"], feed)[0][0])
        return np.concatenate(pieces) if pieces else np.zeros(0, dtype=np.float32)
