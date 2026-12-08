"""Token cost of the alert-bearing tool blocks with the served model's own tokenizer.

Run from backend/ with ASSISTANT_LLM_URL pointing at the llama-server:
    PYTHONPATH=. uv run python ../experiments/assistant-core/format_tokens.py
Read-only (the aegis_assistant role). The window and the incidents are pinned, so two code
versions are measured on the same rows. Prints, per call: tokens of the whole result, and rows
shown within the 600-token budget.
"""

import asyncio
from datetime import UTC, datetime

from app.assistant import facts, tools
from app.assistant.llm import LlmClient
from app.core.config import get_settings
from sqlalchemy import text

NOW = datetime(2026, 12, 8, 2, 30, tzinfo=UTC)
CALLS = [
    ("list_alerts", {"hostname": "web-01", "since_hours": 3}),
    ("list_alerts", {"since_hours": 24}),
    ("list_alerts", {"rule_key": "mem_drift", "since_hours": 24}),
]


async def main() -> None:
    s = get_settings()
    llm = LlmClient(s.assistant_llm_url)
    engine = tools.assistant_engine(s)
    async with engine.connect() as conn:
        enums = await tools.load_enums(conn)
        incidents = (
            (
                await conn.execute(
                    text(
                        "SELECT i.id FROM incidents i JOIN alerts a ON a.incident_id = i.id "
                        "WHERE i.detected_at < :now GROUP BY i.id, i.detected_at "
                        "HAVING count(*) >= 3 ORDER BY i.detected_at DESC LIMIT 3"
                    ),
                    {"now": NOW},
                )
            )
            .scalars()
            .all()
        )
        await conn.rollback()
        calls = CALLS + [("get_incident", {"incident_id": str(i)}) for i in incidents]
        calls += [("postmortem_facts", {"incident_id": str(i)}) for i in incidents]
        for name, args in calls:
            out = []
            for budget in (100_000, 600):
                ctx = tools.ToolContext(
                    conn, s, NOW, llm.count_tokens, enums, budget, 1
                )
                if name == "postmortem_facts":
                    got = await facts.skeleton(
                        ctx, facts.Spec("postmortem", incident=args["incident_id"])
                    )
                    block = got[0] if got else None
                else:
                    res = await tools.run_tool(
                        ctx, name, tools.validate_args(name, args, enums)
                    )
                    block = res.block
                    await conn.rollback()
                assert block is not None, name
                out.append((block.tokens, block.rows_shown, block.rows_total))
            label = name + " " + " ".join(f"{k}={str(v)[-6:]}" for k, v in args.items())
            print(
                f"{label:48s} full {out[0][0]:5d} tok ({out[0][2]} rows) | "
                f"budget 600: {out[1][0]:3d} tok, {out[1][1]}/{out[1][2]} rows"
            )
    await engine.dispose()


asyncio.run(main())
