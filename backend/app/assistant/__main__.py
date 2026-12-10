"""`python -m app.assistant index`: embed incidents for find_similar_incidents (ADR 0011 s.6);
`python -m app.assistant eval ...`: the evaluation harness (evaluate.py).

Only new or changed incidents are embedded (text_sha256). Uses the application role (the
assistant's own role is read-only) and the assistant-embed container."""

import argparse
import asyncio
import sys
import time

from app.assistant import knowledge
from app.assistant.llm import LlmClient, LlmUnavailable
from app.assistant.retrieval import EMBED_MODEL, index_incidents
from app.core.config import get_settings
from app.db.session import dispose_engine, get_engine


async def _index() -> int:
    s = get_settings()
    t0 = time.monotonic()
    try:
        done, same = await index_incidents(get_engine(), LlmClient(s.assistant_embed_url))
    except LlmUnavailable as e:
        print(f"embedding service unavailable ({s.assistant_embed_url}): {e}", file=sys.stderr)
        return 1
    finally:
        await dispose_engine()
    print(f"{EMBED_MODEL}: embedded {done}, unchanged {same}, {time.monotonic() - t0:.1f} s")
    try:
        kdone, ksame = await knowledge.index(get_engine(), LlmClient(s.assistant_embed_url))
    finally:
        await dispose_engine()
    print(f"knowledge: embedded {kdone}, unchanged {ksame}")
    return 0


def main() -> None:
    if sys.argv[1:2] == ["eval"]:  # evaluation harness (docs/assistant/eval, Stage 11a-3)
        from app.assistant.evaluate import main_eval

        sys.exit(main_eval(sys.argv[2:]))
    if sys.argv[1:2] == ["eval-learning"]:  # Stage 11c learning evaluation
        from app.assistant.learning import main as learning_main

        sys.exit(learning_main(sys.argv[2:]))
    p = argparse.ArgumentParser(prog="python -m app.assistant")
    p.add_argument("command", choices=["index", "eval"])
    p.parse_args()
    sys.exit(asyncio.run(_index()))


if __name__ == "__main__":
    main()
