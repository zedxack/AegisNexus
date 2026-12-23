"""Speech measurement of thesis 12 s.14.2: a fixed random sample of FLEURS uz_uz (test split, CC BY 4.0)
through the running speech service, plus twelve typical answers read aloud. Standard library only.

  python3 experiments/voice/measure.py --url http://IP:8080 --fleurs DIR --out DIR [--n 100] [--seed N]

DIR of --fleurs holds test.tsv and the unpacked wav files (16 kHz) of the test split. Writes
summary.json and clips.jsonl (public sentences only). Private recordings do not belong here."""

import argparse
import csv
import io
import json
import random
import re
import statistics
import time
import urllib.request
import wave
from pathlib import Path

APOSTROPHES = str.maketrans(dict.fromkeys("ʻʼ‘’′ʹ`´", "'"))
ANSWERS = (
    "Salom! Men Jarvisman. Serverlar, alertlar va insidentlar haqida so'rang.",
    "Hozir 2 ta alert yonib turibdi: web-01 da cpu_high (97.2 %), db-01 da disk_warn (86.4 %).",
    "web-01 serverida CPU yuklanishi 97.2 %, chegara 90 %.",
    "Hozir hech qanday alert yonmayapti.",
    "Oxirgi insident 2026-12-14 kuni 14:05 da file-01 serverida ochilgan va hal bo'lgan.",
    "Qaysi serverni nazarda tutdingiz: web-01, db-01 yoki file-01?",
    "db-01 da /var bo'limi 86.4 % band. Shu tezlikda taxminan 3 soatdan keyin to'ladi.",
    "Kecha 7 ta alert bo'lgan: 4 tasi web-01 da, 3 tasi db-01 da.",
    "file-01 onlayn, oxirgi ma'lumot 12 soniya oldin kelgan.",
    "Eng yuqori protsessor yuklanishi web-01 da: 97.2 %. Undan keyin db-01: 41.5 %.",
    "Xotira yetishmasligi sababli nginx qayta ishga tushirilgan. Operator tasdig'i kutilmoqda.",
    "Bu savolga javob berish uchun ma'lumot yetarli emas.",
)


def normal(text: str) -> str:
    text = text.lower().translate(APOSTROPHES)
    return " ".join(re.sub(r"[^\w' ]+", " ", text).split())


def distance(a: list[str], b: list[str]) -> int:
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        last, row[0] = row[0], i
        for j, y in enumerate(b, 1):
            last, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, last + (x != y))
    return row[-1]


def rates(pairs: list[tuple[str, str]]) -> dict[str, float]:
    words = sum(distance(r.split(), h.split()) for r, h in pairs)
    chars = sum(distance(list(r), list(h)) for r, h in pairs)
    return {
        "clips": len(pairs),
        "wer": round(words / sum(len(r.split()) for r, _ in pairs), 4),
        "cer": round(chars / sum(len(r) for r, _ in pairs), 4),
        "exact": sum(r == h for r, h in pairs),
    }


def post(url: str, body: bytes, kind: str) -> tuple[bytes, float]:
    request = urllib.request.Request(url, data=body, headers={"Content-Type": kind})
    start = time.monotonic()
    with urllib.request.urlopen(request, timeout=120) as r:
        return r.read(), time.monotonic() - start


def speak(url: str, text: str) -> tuple[float, float, float]:
    """Seconds to the first samples, to the last ones, and of speech (24 kHz, 16-bit, raw)."""
    request = urllib.request.Request(
        url, data=json.dumps({"text": text}).encode(), headers={"Content-Type": "application/json"}
    )
    start = time.monotonic()
    with urllib.request.urlopen(request, timeout=300) as r:
        size = len(r.read1())
        first = time.monotonic() - start
        while piece := r.read1():
            size += len(piece)
    return first, time.monotonic() - start, size / 48_000


def pcm16(path: Path) -> tuple[bytes, float]:
    """FLEURS stores some clips as float WAV, which the service refuses: convert those."""
    data = path.read_bytes()
    try:
        with wave.open(io.BytesIO(data)) as f:
            if (f.getnchannels(), f.getsampwidth(), f.getframerate()) != (1, 2, 16_000):
                raise SystemExit(f"{path.name}: not 16 kHz mono")
            return data, f.getnframes() / 16_000
    except wave.Error:
        pass
    import array  # float32 payload after the "data" chunk header

    at = data.index(b"data") + 8
    floats = array.array("f", data[at : at + (len(data) - at) // 4 * 4])
    ints = array.array("h", (round(max(-1.0, min(1.0, x)) * 32767) for x in floats))
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16_000)
        w.writeframes(ints.tobytes())
    return out.getvalue(), len(ints) / 16_000


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--url", required=True)
    p.add_argument("--fleurs", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--commit", required=True)
    p.add_argument("--condition", required=True, help='e.g. "container, Qwen loaded and idle"')
    p.add_argument("--n", type=int, default=100)
    p.add_argument("--seed", type=int, default=20261223)
    a = p.parse_args()

    with (a.fleurs / "test.tsv").open(encoding="utf-8") as f:
        rows = list(csv.reader(f, delimiter="\t", quoting=csv.QUOTE_NONE))
    files = {x.name: x for x in a.fleurs.rglob("*.wav")}
    rows = sorted((r for r in rows if r[1] in files), key=lambda r: r[1])
    clips = []
    for row in random.Random(a.seed).sample(rows, a.n):
        audio, seconds = pcm16(files[row[1]])
        if seconds > 30:
            print("skipped, over 30 s:", row[1])
            continue
        reply, took = post(a.url + "/stt", audio, "audio/wav")
        heard = json.loads(reply)["text"]
        clips.append({"file": row[1], "gender": row[-1], "audio_s": round(seconds, 2),
                      "took_s": round(took, 3), "reference": row[2], "heard": heard})  # fmt: skip
    speech = [speak(a.url + "/tts", answer) for answer in ANSWERS]

    pairs = [(normal(c["reference"]), normal(c["heard"])) for c in clips]
    audio_s = sum(c["audio_s"] for c in clips)
    took_all = [c["took_s"] for c in clips]
    summary = {
        "commit": a.commit, "condition": a.condition, "data": "FLEURS uz_uz test (CC BY 4.0)",
        "seed": a.seed, "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "audio_s": round(audio_s, 1),
        "genders": {g: sum(c["gender"] == g for c in clips) for g in {c["gender"] for c in clips}},
        "all": rates(pairs),
        "no_digits": rates([x for x in pairs if not re.search(r"\d", x[0])]),
        "digits": rates([x for x in pairs if re.search(r"\d", x[0])]),
        "stt_s_per_audio_s": round(sum(took_all) / audio_s, 4),
        "stt_s": {"median": round(statistics.median(took_all), 3), "max": max(took_all)},
        "tts_s": {
            "first_median": round(statistics.median(f for f, _, _ in speech), 3),
            "first_max": round(max(f for f, _, _ in speech), 3),
            "median": round(statistics.median(t for _, t, _ in speech), 3),
            "max": round(max(t for _, t, _ in speech), 3),
            "per_audio_s": round(sum(t for _, t, _ in speech) / sum(s for _, _, s in speech), 4),
        },
    }  # fmt: skip
    a.out.mkdir(parents=True, exist_ok=True)
    text = json.dumps(summary, ensure_ascii=False, indent=2)
    (a.out / "summary.json").write_text(text + "\n", encoding="utf-8")
    with (a.out / "clips.jsonl").open("w", encoding="utf-8") as f:
        f.writelines(json.dumps(c, ensure_ascii=False) + "\n" for c in clips)
    print(text)


if __name__ == "__main__":
    main()
