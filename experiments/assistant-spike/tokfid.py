# mypy: disable-error-code="import-not-found"
# (runs only inside the llama.cpp:full image: conversion, tokenizers are not on the host)
"""Tokenizer fidelity check for a GGUF converted with a FORCED pre-tokenizer (spike, runs in llama.cpp:full).

    docker run --rm --network none -v deploy/models:/models:ro -v experiments/assistant-spike:/spike:ro \
      --entrypoint python3 ghcr.io/ggml-org/llama.cpp:full /spike/tokfid.py HF_DIR PRE [OUT_F16_GGUF]

1. converts /models/HF_DIR with --vocab-only, get_vocab_base_pre() forced to PRE
2. tokenizes texts with the HF tokenizer (reference: applies its own normalizer) and with llama-tokenize on
   the vocab-only GGUF, the text pre-normalised client-side with the normalizer read from tokenizer.json
   (same NFC / Replace rules, same order) -- exactly what the serving adapter will do
3. prints how many texts match token-for-token; exit 0 only when ALL match
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import unicodedata
from typing import Any

sys.path.insert(0, "/app")
import conversion.base as base  # noqa: E402  (inside the llama.cpp:full image)

HF = f"/models/{sys.argv[1]}"
PRE = sys.argv[2]
OUT = f"/tmp/vocab-{PRE}.gguf"


def steps(n: dict[str, Any] | None) -> list[dict[str, Any]]:
    if not n:
        return []
    return [s for x in n["normalizers"] for s in steps(x)] if n["type"] == "Sequence" else [n]


NORMALIZER = steps(json.load(open(f"{HF}/tokenizer.json")).get("normalizer"))


def normalize(t: str) -> str:
    for s in NORMALIZER:
        if s["type"] == "NFC":
            t = unicodedata.normalize("NFC", t)
        elif s["type"] == "Replace" and "Regex" in s["pattern"]:
            t = re.sub(s["pattern"]["Regex"], s["content"], t)
        elif s["type"] == "Replace":
            t = t.replace(s["pattern"]["String"], s["content"])
        else:
            raise SystemExit(f"unsupported normalizer step {s['type']}")
    return t


def overlay(src: str) -> str:
    """transformers 5 writes tokenizer_class "TokenizersBackend", unknown to the image's transformers 4.57:
    give the converter a symlink copy whose tokenizer_config names Qwen2TokenizerFast, which loads the SAME
    tokenizer.json. Model files are untouched (symlinks)."""
    import os

    cfg = json.load(open(f"{src}/tokenizer_config.json"))
    if cfg.get("tokenizer_class") != "TokenizersBackend":
        return src
    dst = f"/tmp/overlay-{os.path.basename(src)}"
    os.makedirs(dst, exist_ok=True)
    for name in os.listdir(src):
        if name != "tokenizer_config.json" and not os.path.exists(f"{dst}/{name}"):
            os.symlink(f"{src}/{name}", f"{dst}/{name}")
    cfg["tokenizer_class"] = "Qwen2TokenizerFast"
    json.dump(cfg, open(f"{dst}/tokenizer_config.json", "w"))
    return dst


SRC = overlay(HF)
if len(sys.argv) > 3:  # full conversion: f16 GGUF to the given path, same forced pre-tokenizer
    base.TextModel.get_vocab_base_pre = lambda self, tokenizer: PRE
    sys.argv = ["convert", SRC, "--outtype", "f16", "--outfile", sys.argv[3]]
    import runpy

    runpy.run_path("/app/convert_hf_to_gguf.py", run_name="__main__")
    raise SystemExit(0)

base.TextModel.get_vocab_base_pre = lambda self, tokenizer: PRE
sys.argv = ["convert", SRC, "--vocab-only", "--outfile", OUT]
import runpy  # noqa: E402

try:
    runpy.run_path("/app/convert_hf_to_gguf.py", run_name="__main__")
except SystemExit:
    pass

from tokenizers import Tokenizer  # noqa: E402

tok = Tokenizer.from_file(
    f"{HF}/tokenizer.json"
)  # reference: the model's own tokenizer.json, no class mapping
mini = json.load(open("/spike/miniset.json"))
texts = [i["question"] for i in mini["items"]] + list(mini["injections"].values())
texts += [
    "O'zbekiston Respublikasi poytaxti Toshkent shahri. G'alaba qozongan jamoa o'yinni yakunladi.",
    "Ma'lumotlar bazasi ta'mirlanmoqda, sun'iy intellekt bo'yicha mas'ul xodim qo'ng'iroq qildi.",
    "Serverlarning holati: db-01, file-01 va web-01 onlayn. CPU 93% (odatiy daraja 12%).",
    "Xotira sekin-asta oshmoqda: 93% (odatiy daraja 11%). Bog'liq alertlar: mem_drift, mem_anomaly.",
    'JSON: {"answer": "Oxirgi 7 kunda 189 ta insident", "citations": ["incidents_7d"]}',
    "It's the server's log; they'd we'll you've I'm -- English contractions must stay intact.",
    "Oʻzbek tilida oʻ va gʻ harflari; O‘zbekiston, g‘alaba, so`z, to´g'ri.",
]
for path in ("/spike/results",):
    try:
        import glob

        for f in sorted(glob.glob(f"{path}/*/contexts.json"))[-1:]:
            texts += [
                json.dumps(c["data"], ensure_ascii=False) for c in json.load(open(f)).values()
            ]
    except OSError:
        pass
try:  # the pre-registered eval questions too (mounted read-only at /eval when available)
    texts += [json.loads(line)["question"] for line in open("/eval/items.jsonl")]
except OSError:
    pass
ok = 0
for t in texts:
    ref = tok.encode(t, add_special_tokens=False).ids
    out = (
        subprocess.run(
            [
                "/app/llama-tokenize",
                "-m",
                OUT,
                "-p",
                normalize(t),
                "--ids",
                "--no-bos",
                "--log-disable",
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        .stdout.strip()
        .splitlines()[-1]
    )
    got = json.loads(out)
    if got == ref:
        ok += 1
    else:
        i = next(
            (k for k, (a, b) in enumerate(zip(ref, got, strict=False)) if a != b),
            min(len(ref), len(got)),
        )
        print(
            f"MISMATCH len hf={len(ref)} cpp={len(got)} first@{i}: hf={[tok.id_to_token(x) for x in ref[i : i + 4]]} "
            f"cpp={[tok.id_to_token(x) for x in got[i : i + 4]]} text={t[:60]!r}"
        )
print(f"{HF} pre={PRE}: {ok}/{len(texts)} texts identical")
sys.exit(0 if ok == len(texts) else 1)
