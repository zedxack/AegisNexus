"""Speech to text: ovoz-stt-v1-220m (Apache-2.0, fine-tuned from GigaAM Multilingual, MIT).
Two ONNX graphs, audio -> features -> character log-probabilities, then greedy CTC decoding."""

import json
from pathlib import Path

import numpy as np
import onnxruntime as ort
from numpy.typing import NDArray

from aegis_voice.wav import Audio

SILENCE_RMS = 0.002  # about -54 dBFS: nobody spoke, and the model would invent a word


def session(path: Path, threads: int) -> ort.InferenceSession:
    options = ort.SessionOptions()
    options.intra_op_num_threads = threads
    return ort.InferenceSession(str(path), options, providers=["CPUExecutionProvider"])


def greedy(log_probs: NDArray[np.float32], tokens: list[str]) -> str:
    """Best symbol per step, repeats merged, blank (the index after the last token) dropped."""
    best = log_probs.argmax(axis=-1)
    kept = best[np.insert(best[1:] != best[:-1], 0, True)] if len(best) else best
    return " ".join("".join(tokens[i] for i in kept if i < len(tokens)).split())


class SpeechToText:
    def __init__(self, folder: Path, threads: int) -> None:
        self.tokens: list[str] = json.loads((folder / "tokens.json").read_text(encoding="utf-8"))
        self.features = session(folder / "features.onnx", 1)
        self.model = session(folder / "ctc.int8.onnx", threads)

    def __call__(self, audio: Audio) -> str:
        if float(np.sqrt(np.mean(np.square(audio)))) < SILENCE_RMS:
            return ""
        features, length = self.features.run(["features", "length"], {"audio": audio[None]})
        log_probs, steps = self.model.run(
            ["log_probs", "encoded_lengths"],
            {"features": features, "feature_lengths": length.astype(np.int64)},
        )
        return greedy(log_probs[0][: int(steps[0])], self.tokens)
