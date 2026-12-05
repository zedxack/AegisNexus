"""Stage 11a-1 spike: similar-incident retrieval on the DEV split only (no baseline/holdout incident is used).

    cd backend && uv run python ../experiments/assistant-spike/retrieval.py [--out DIR]

Corpus and queries: incidents of the dev runs (smoke, fullcheck, webcheck, tuning, tuning-ml) that have a
known injected fault with alert evidence (same labelling rule as docs/assistant/eval). Methods:
  structured  Jaccard over alert rule keys (+0.1 same host)
  embed       cosine of nomic-embed-text-v2-moe embeddings (Apache-2.0, ggml-org GGUF q8_0; llama.cpp --embedding)
  hybrid      0.5 * structured + 0.5 * embed
Also 8 Uzbek free-text symptom queries (fixed below, written before the first run) against the same corpus.
Caveat (stated in the thesis): labels come from alert metrics, so `structured` is favoured by construction
for incident->incident queries; free-text queries are where embeddings are needed at all.
"""

from __future__ import annotations

import argparse
import http.client
import json
import math
import random
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from build_eval import known_incidents, psql  # noqa: E402  (sibling spike modules)
from spike import MODELS_DIR, NETWORK, cgroup_file, sh, vm_hwm_kib, wait_health  # noqa: E402

DEV_RUNS = {"smoke", "fullcheck", "webcheck", "tuning", "tuning-ml"}
EMBED_IMAGE = "ghcr.io/ggml-org/llama.cpp:server@sha256:6b0fd6310fcc703a1a28159848a4c34f4342b739c0bbe3d6ad681ed9b561faca"
EMBED_GGUF = "nomic-embed-v2/nomic-embed-text-v2-moe-q8_0.gguf"
CONTAINER = "aegis-embed-spike"

TEXT_QUERIES = [
    ("Protsessor 100 foizgacha band bo'lib qoldi, server sekinlashdi", "cpu_saturation"),
    ("CPU yuklanishi uzoq vaqt odatdagidan ancha yuqori", "cpu_saturation"),
    ("Operativ xotira asta-sekin to'lib bormoqda", "memory_pressure"),
    ("RAM deyarli tugadi, xotira juda yuqori", "memory_pressure"),
    ("Diskda bo'sh joy tugayapti", "disk_full"),
    ("Disk to'lishi prognoz qilinmoqda, bandlik oshib boryapti", "disk_full"),
    ("Servis to'xtab qoldi va ishlamayapti", "service_down"),
    ("Servis tez-tez o'chib-yonib turibdi", "service_down"),
]


def incident_docs(ids: list[str]) -> dict[str, dict[str, Any]]:
    rows = psql(
        "SELECT i.id, s.hostname, i.title, coalesce(string_agg(DISTINCT a.rule_key, ','), ''), "
        "coalesce(string_agg(DISTINCT a.message, ' | '), '') FROM incidents i JOIN servers s ON s.id = i.server_id "
        "LEFT JOIN alerts a ON a.incident_id = i.id WHERE i.id = ANY(string_to_array(:'ids', ',')::uuid[]) "
        "GROUP BY i.id, s.hostname, i.title",
        {"ids": ",".join(ids)},
    )
    out = {}
    for line in rows:
        iid, host, title, rules, msgs = line.split("|", 4)
        out[iid] = {
            "host": host,
            "title": title,
            "rules": set(filter(None, rules.split(","))),
            "text": f"{title}. {msgs}",
        }
    return out


def start_embed() -> tuple[str, str]:
    sh("docker", "rm", "-f", CONTAINER, check=False)
    cid = sh(
        "docker", "run", "-d", "--name", CONTAINER, "--network", NETWORK, "--memory", "1g", "--memory-swap", "1g",
        "--cpus", "4", "--read-only", "--tmpfs", "/tmp", "--security-opt", "no-new-privileges", "--cap-drop", "ALL",
        "-v", f"{MODELS_DIR}:/models:ro", EMBED_IMAGE, "-m", f"/models/{EMBED_GGUF}", "--host", "0.0.0.0",
        "--port", "8080", "--embedding", "--pooling", "mean", "-c", "512", "-b", "512", "-ub", "512", "-t", "4",
        "--load-mode", "none", "--no-webui",
    )  # fmt: skip
    ip = sh(
        "docker",
        "inspect",
        "-f",
        f'{{{{(index .NetworkSettings.Networks "{NETWORK}").IPAddress}}}}',
        cid,
    )
    return cid, ip


def embed(ip: str, texts: list[str]) -> list[list[float]]:
    """One request per text: every input must fit the model's 512-token window on its own."""
    out = []
    for t in texts:
        c = http.client.HTTPConnection(ip, 8080, timeout=600)
        c.request(
            "POST",
            "/v1/embeddings",
            json.dumps({"input": [t]}),
            {"Content-Type": "application/json"},
        )
        r = c.getresponse()
        body = r.read()
        if r.status != 200:
            raise RuntimeError(f"HTTP {r.status}: {body[:300]!r}")
        out.append(json.loads(body)["data"][0]["embedding"])
    return out


def cos(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True)) / (
        math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    )


def jaccard(a: set[str], b: set[str]) -> float:
    return len(a & b) / len(a | b) if a | b else 0.0


def at_k(ranked: list[str], relevant: set[str], k: int = 3) -> tuple[int, float]:
    top = ranked[:k]
    hits = sum(1 for x in top if x in relevant)
    return int(hits > 0), hits / k


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--out",
        default=str(
            HERE / "results" / ("retrieval-" + datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ"))
        ),
    )
    a = ap.parse_args()
    out = Path(a.out)
    incs = [x for x in known_incidents() if x["run"] in DEV_RUNS]
    docs = incident_docs([x["id"] for x in incs])
    label = {x["id"]: set(x["accepted"]) for x in incs}
    when = {x["id"]: x["detected_at"] for x in incs}
    cid, ip = start_embed()
    try:
        load_s = wait_health(ip)
        ids = sorted(docs)
        t0 = time.monotonic()
        vecs = dict(
            zip(
                ids,
                embed(ip, ["search_document: " + docs[i]["text"][:1000] for i in ids]),
                strict=True,
            )
        )
        corpus_s = time.monotonic() - t0
        qdoc = dict(
            zip(
                ids,
                embed(ip, ["search_query: " + docs[i]["text"][:1000] for i in ids]),
                strict=True,
            )
        )
        t0 = time.monotonic()
        qvecs = embed(ip, ["search_query: " + q for q, _ in TEXT_QUERIES])
        query_s = time.monotonic() - t0
        peak_mib = round((cgroup_file(cid, "memory.peak") or 0) / 2**20)
        rss_peak_mib = round((vm_hwm_kib(cid) or 0) / 1024)
    finally:
        sh("docker", "rm", "-f", CONTAINER, check=False)

    res: dict[str, list[tuple[int, float]]] = {
        "random": [],
        "structured": [],
        "embed": [],
        "hybrid": [],
    }
    rng = random.Random(11)
    n_queries = 0
    for q in ids:
        cands = [c for c in ids if c != q and when[c] < when[q]]
        rel = {c for c in cands if label[c] & label[q]}
        if len(cands) < 3 or not rel:
            continue
        n_queries += 1
        s = {
            c: jaccard(docs[q]["rules"], docs[c]["rules"])
            + (0.1 if docs[q]["host"] == docs[c]["host"] else 0)
            for c in cands
        }
        e = {c: cos(qdoc[q], vecs[c]) for c in cands}
        res["structured"].append(at_k(sorted(cands, key=lambda c: -s[c]), rel))
        res["embed"].append(at_k(sorted(cands, key=lambda c: -e[c]), rel))
        res["hybrid"].append(at_k(sorted(cands, key=lambda c: -(0.5 * s[c] + 0.5 * e[c])), rel))
        res["random"].append(at_k(rng.sample(cands, len(cands)), rel))
    text_res: list[dict[str, Any]] = []
    for (qtext, cls), qv in zip(TEXT_QUERIES, qvecs, strict=True):
        ranked = sorted(ids, key=lambda c: -cos(qv, vecs[c]))
        rel = {c for c in ids if cls in label[c]}
        hit, p = at_k(ranked, rel, 3)
        text_res.append(
            {
                "query": qtext,
                "class": cls,
                "hit@3": hit,
                "p@3": round(p, 2),
                "relevant_in_corpus": len(rel),
            }
        )
    summary = {
        "corpus": len(ids),
        "incident_queries": n_queries,
        "embed_model": "nomic-ai/nomic-embed-text-v2-moe (Apache-2.0), ggml-org GGUF q8_0, llama.cpp --embedding --pooling mean",
        "dim": len(next(iter(vecs.values()))),
        "load_s": round(load_s, 1),
        "corpus_embed_s": round(corpus_s, 2),
        "docs_per_s": round(len(ids) / corpus_s, 1),
        "text_queries_s": round(query_s, 2),
        "rss_peak_mib": rss_peak_mib,
        "cgroup_peak_mib": peak_mib,
        "incident_to_incident": {
            k: {
                "hit@3": round(sum(h for h, _ in v) / len(v), 3),
                "p@3": round(sum(p for _, p in v) / len(v), 3),
            }
            for k, v in res.items()
        },
        "text_to_incident": {
            "hit@3": round(sum(t["hit@3"] for t in text_res) / len(text_res), 3),
            "p@3": round(sum(t["p@3"] for t in text_res) / len(text_res), 3),
            "per_query": text_res,
        },
    }
    out.mkdir(parents=True, exist_ok=True)
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1) + "\n")
    print(json.dumps(summary, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
