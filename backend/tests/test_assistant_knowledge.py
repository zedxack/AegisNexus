# ruff: noqa: E501  (long SQL and Uzbek fixture lines)
"""Approved operator knowledge (ADR 0011 T5): lifecycle, roles, the read-only view, audit without
text, the tool's safety rules, and the abusive-language pre-check. Real Postgres; the real
embedding server only in the `assistant_model` tests at the end."""

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.assistant import guard, knowledge
from app.assistant import tools as T
from app.assistant.format import Block, render_block
from app.assistant.llm import LlmClient
from app.assistant.proposals import Actor
from app.core.config import get_settings
from tests.api_helpers import audit_rows, logged_in
from tests.assistant_helpers import NOW, playbooks, ro_conn, seed, tool_ctx
from tests.test_assistant_api import BASE, events

KB = "/api/v1/assistant/knowledge"
TEXT = "db-01 serverida xizmat oynasi har yakshanba 02:00 da"
REPO = Path(__file__).resolve().parents[2]


@pytest.fixture
def enabled(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("ASSISTANT_ENABLED", "true")
    monkeypatch.setenv("ASSISTANT_LLM_URL", "http://127.0.0.1:9")
    monkeypatch.setenv(
        "ASSISTANT_EMBED_URL", "http://127.0.0.1:9"
    )  # closed: approval stays unindexed
    get_settings.cache_clear()
    try:
        yield
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()


async def propose(api: httpx.AsyncClient, h: dict[str, str], body: str = TEXT, **extra: Any) -> Any:
    return await api.post(KB, json={"title": "Xizmat oynasi", "body": body, **extra}, headers=h)


# ---------------------------------------------------------------------------------- lifecycle


async def as_role(
    api: httpx.AsyncClient, engine: AsyncEngine, role: str
) -> tuple[str, dict[str, str]]:
    """A fresh login (the client keeps one session cookie at a time)."""
    api.cookies.clear()
    return await logged_in(engine, api, role)


async def test_operator_proposes_only_admin_approves_and_retires(
    api: httpx.AsyncClient, engine: AsyncEngine, enabled: None
) -> None:
    _, hv = await as_role(api, engine, "viewer")
    assert (await propose(api, hv)).status_code == 403  # a viewer cannot propose
    assert (await api.get(KB)).json() == []  # ... and sees approved texts only

    _, ho = await as_role(api, engine, "operator")
    assert (await api.post(KB, json={"title": "t", "body": TEXT})).status_code == 403  # no CSRF
    r = await propose(api, ho)
    assert r.status_code == 201
    draft = r.json()
    assert draft["status"] == "draft" and draft["source"] == "manual"
    kid = draft["id"]
    for verb in ("approve", "retire"):  # nobody but an admin decides
        assert (await api.post(f"{KB}/{kid}/{verb}", headers=ho)).status_code == 403
    assert [x["id"] for x in (await api.get(KB)).json()] == [kid]  # an operator sees drafts
    assert (await api.get(f"{KB}?state=approved")).json() == []

    admin, ha = await as_role(api, engine, "admin")
    r = await api.post(f"{KB}/{kid}/approve", headers=ha)
    assert r.status_code == 200 and r.json()["status"] == "approved"
    assert r.json()["indexed"] is False  # the embedding service is down here: said, not hidden
    assert (await api.post(f"{KB}/{kid}/approve", headers=ha)).status_code == 409  # not twice
    assert (await api.delete(f"{KB}/{kid}", headers=ha)).status_code == 404  # only drafts
    r = await api.post(f"{KB}/{kid}/retire", headers=ha)
    assert r.json()["status"] == "retired"
    assert (await api.post(f"{KB}/{kid}/approve", headers=ha)).status_code == 409  # no way back
    assert (await api.post(f"{KB}/{uuid4()}/approve", headers=ha)).status_code == 404

    # the audit names the action, the actor and the text's hash, never the text
    for action in ("created", "approved", "retired"):
        (row,) = await audit_rows(engine, f"assistant.knowledge_{action}", entity_id=kid)
        assert set(row.details) <= {"source", "text_sha256"}
        assert TEXT not in json.dumps(row.details)
    (row,) = await audit_rows(engine, "assistant.knowledge_approved", entity_id=kid)
    assert row.actor_id == admin


async def test_validation_limits_and_withdrawing_a_draft(
    api: httpx.AsyncClient, engine: AsyncEngine, enabled: None
) -> None:
    _, ho = await as_role(api, engine, "operator")
    assert (await propose(api, ho, "x" * 801)).status_code == 422
    assert (await propose(api, ho, "ab")).status_code == 422
    assert (
        await api.post(KB, json={"title": "t" * 121, "body": TEXT}, headers=ho)
    ).status_code == 422
    assert (
        await api.post(KB, json={"title": "t", "body": TEXT, "x": 1}, headers=ho)
    ).status_code == 422
    kid = (await propose(api, ho)).json()["id"]
    for _ in range(knowledge.MAX_OPEN_DRAFTS - 1):
        assert (await propose(api, ho)).status_code == 201
    assert (await propose(api, ho)).status_code == 429  # a flood is not a review queue

    _, h2 = await as_role(api, engine, "operator")
    assert (await api.delete(f"{KB}/{kid}", headers=h2)).status_code == 404  # not yours
    _, ha = await as_role(api, engine, "admin")
    assert (await api.delete(f"{KB}/{kid}", headers=ha)).status_code == 204  # an admin may
    (row,) = await audit_rows(engine, "assistant.knowledge_deleted", entity_id=kid)
    assert set(row.details) == {"text_sha256"}


async def test_off_when_the_assistant_is_off(api: httpx.AsyncClient, engine: AsyncEngine) -> None:
    _, h = await logged_in(engine, api, "admin")
    assert get_settings().assistant_enabled is False
    assert (await api.get(KB)).status_code == 404
    assert (await propose(api, h)).status_code == 404


async def test_a_postmortem_text_must_come_from_your_own_postmortem_answer(
    api: httpx.AsyncClient, engine: AsyncEngine, enabled: None
) -> None:
    user, h = await logged_in(engine, api, "operator")
    done = events((await api.post(f"{BASE}/ask", json={"question": "salom"}, headers=h)).text)[-1][
        1
    ]
    mid = done["message_id"]
    assert (await propose(api, h, from_message_id=mid)).status_code == 404  # not a postmortem
    async with engine.begin() as conn:
        await conn.execute(
            text("UPDATE assistant_messages SET steps = CAST(:s AS jsonb) WHERE id = :m"),
            {"s": json.dumps([{"tool": "postmortem_facts", "outcome": "ok"}]), "m": UUID(mid)},
        )
    r = await propose(api, h, from_message_id=mid)
    assert r.status_code == 201 and r.json()["source"] == "postmortem"
    api.cookies.clear()
    _, h2 = await logged_in(engine, api, "operator")  # someone else's answer
    assert (await propose(api, h2, from_message_id=mid)).status_code == 404
    assert user


# ------------------------------------------------------------------- "wrong" + correction


async def test_a_wrong_rating_with_a_correction_becomes_one_draft(
    api: httpx.AsyncClient, engine: AsyncEngine, enabled: None
) -> None:
    user, h = await logged_in(engine, api, "viewer")  # any role may correct
    mid = events((await api.post(f"{BASE}/ask", json={"question": "salom"}, headers=h)).text)[-1][
        1
    ]["message_id"]

    async def rate(rating: str, correction: str | None) -> Any:
        r = await api.post(
            f"{BASE}/feedback",
            json={"message_id": mid, "rating": rating, "correction": correction},
            headers=h,
        )
        assert r.status_code == 200
        return r.json()["knowledge"]

    assert await rate("down", None) is None  # no text, no draft
    assert await rate("up", "bu ahamiyatsiz") is None
    assert await rate("down", "ab") == "skipped"  # too short
    assert await rate("down", "x" * 801) == "too_long"
    assert await rate("down", "db-01 xizmat oynasi yakshanba 02:00") == "created"
    assert await rate("down", "db-01 xizmat oynasi yakshanba 02:00-04:00") == "updated"
    async with engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    "SELECT status, source, body, created_by FROM assistant_knowledge "
                    "WHERE origin_message_id = :m"
                ),
                {"m": UUID(mid)},
            )
        ).all()
    assert [(r.status, r.source, r.created_by) for r in rows] == [("draft", "feedback", user)]
    assert rows[0].body.endswith("02:00-04:00")
    api.cookies.clear()
    await logged_in(engine, api, "viewer")
    assert (await api.get(KB)).json() == []  # a draft is not visible to a viewer


async def test_deleting_the_conversation_keeps_the_draft_but_drops_the_link(
    api: httpx.AsyncClient, engine: AsyncEngine, enabled: None
) -> None:
    _, h = await logged_in(engine, api, "viewer")
    done = events((await api.post(f"{BASE}/ask", json={"question": "salom"}, headers=h)).text)[-1][
        1
    ]
    await api.post(
        f"{BASE}/feedback",
        json={"message_id": done["message_id"], "rating": "down", "correction": "tuzatish matni"},
        headers=h,
    )
    assert (await api.delete(f"{BASE}/sessions/{done['session_id']}", headers=h)).status_code == 204
    async with engine.connect() as conn:
        row = (
            await conn.execute(
                text("SELECT origin_message_id, status FROM assistant_knowledge WHERE body = :b"),
                {"b": "tuzatish matni"},
            )
        ).one()
    assert row.origin_message_id is None and row.status == "draft"


# ----------------------------------------------------------- the read-only view and the role


async def _knowledge(
    engine: AsyncEngine, title: str, body: str, status: str, embedding: list[float] | None = None
) -> UUID:
    approved = status == "approved"
    async with engine.begin() as conn:
        kid = await conn.scalar(
            text(
                "INSERT INTO assistant_knowledge (title, body, source, status, created_by, "
                "text_sha256, embedding, embed_model, approved_by, approved_at, retired_by, "
                "retired_at) VALUES (:t, :b, 'manual', :s, 'seed', 'h', :e, :m, "
                "CASE WHEN :ap THEN 'admin' END, CASE WHEN :ap THEN now() END, "
                "CASE WHEN :s = 'retired' THEN 'admin' END, CASE WHEN :s = 'retired' THEN now() END) "
                "RETURNING id"
            ),
            {"t": title, "b": body, "s": status, "e": embedding, "ap": approved or status == "retired",
             "m": "nomic-embed-text-v2-moe-q8_0" if embedding else None},
        )  # fmt: skip
    return UUID(str(kid))


async def test_the_assistant_role_sees_approved_rows_through_the_view_only(
    engine: AsyncEngine,
) -> None:
    await _knowledge(engine, "ok", "tasdiqlangan matn", "approved")
    await _knowledge(engine, "qoralama", "draft matni", "draft")
    await _knowledge(engine, "eskirgan", "retired matni", "retired")
    async with ro_conn() as ro:
        got = (
            (await ro.execute(text("SELECT body FROM assistant_knowledge_approved")))
            .scalars()
            .all()
        )
        assert "tasdiqlangan matn" in got
        assert "draft matni" not in got and "retired matni" not in got
        for sql in (
            "SELECT body FROM assistant_knowledge",
            "SELECT status FROM assistant_knowledge",
            "SELECT count(*) FROM assistant_knowledge",
        ):
            with pytest.raises(DBAPIError, match="permission denied"):
                await ro.execute(text(sql))
            await ro.rollback()
        await ro.rollback()
        await ro.execute(text("SET TRANSACTION READ WRITE"))
        for sql in (
            "UPDATE assistant_knowledge_approved SET body = 'x'",
            "DELETE FROM assistant_knowledge_approved",
            "INSERT INTO assistant_knowledge (title, body, source, created_by, text_sha256) "
            "VALUES ('a', 'b', 'manual', 'x', 'h')",
        ):
            with pytest.raises(DBAPIError, match="permission denied"):
                await ro.execute(text(sql))
            await ro.rollback()
            await ro.execute(text("SET TRANSACTION READ WRITE"))


# -------------------------------------------------------------------- the tool's safety rules


async def test_a_proposal_is_refused_once_a_note_is_in_the_context(engine: AsyncEngine) -> None:
    s = await seed(engine)
    await playbooks(engine)
    async with ro_conn() as ro:
        ctx = await tool_ctx(ro)
        sent = []

        async def propose_fn(a: T.ProposeAction) -> tuple[dict[str, Any], list[dict[str, Any]]]:
            sent.append(a)
            return {"x": 1}, [{"a": "b"}]

        ctx.propose = propose_fn
        args = T.validate_args(
            "propose_action",
            {"playbook_key": "kill_cpu_hog", "hostname": "web-01", "reason": "cpu yuqori"},
            ctx.enums,
        )
        ctx.blocks.append(  # a knowledge block was read for this question
            await render_block(
                "k1", {"tool": "search_knowledge"}, ["db-01 egasi - Arxiv."], 600, ctx.count
            )
        )
        assert ctx.blocks[-1].rows_shown == 1  # a note really is in the context
        with pytest.raises(T.ToolRefused, match="bilim asosida"):
            await T.run_tool(ctx, "propose_action", args)
        assert sent == [] and s


def test_grammar_has_the_tool_only_when_knowledge_is_on() -> None:
    on = T.Enums(("web-01",), ("cpu.percent",), (), knowledge=True)
    off = T.Enums(("web-01",), ("cpu.percent",), ())
    names = lambda e: {b["properties"]["tool"]["const"] for b in T.tool_branches(e)}  # noqa: E731
    assert "search_knowledge" in names(on) and "search_knowledge" not in names(off)
    from app.assistant import prompts

    assert "search_knowledge" in prompts.system_prompt(get_settings(), on)
    assert "search_knowledge" not in prompts.system_prompt(get_settings(), off)
    assert prompts.PROMPT_VERSION == "p13"
    pattern = prompts._ANSWER_ARGS["citations"]["items"]["pattern"]  # type: ignore[index]
    import re

    assert re.match(pattern, "k12") and re.match(pattern, "d3") and not re.match(pattern, "x1")


# ------------------------------------------------------------------------- abusive language


def test_the_precheck_hits_whole_words_and_never_the_look_alikes() -> None:
    g = guard.load(get_settings().profanity_file)
    for q in (
        "Sen ahmoq botsan",
        "Ты тупой бот",
        "you are a STUPID bot",
        "Ahmoq, nega CPU oshdi?",
        "Ты идиот,отвечай",
        "Shut up and answer",
        "SIKTIR",
    ):
        assert g.hit(q), q
    for q in (
        "Zaxira nusxa olish sikli qachon boshlanadi?",
        "Analizator nima qiladi?",
        "Passiv monitoring nima?",
        "Assistant sessiyalari qanday saqlanadi?",
        "web-01 da CPU nega oshdi?",
        "Класс сервера db-01 какой?",
        "Scunthorpe classic assess",
    ):
        assert not g.hit(q), q


def test_an_unreadable_config_turns_the_check_off_without_crashing(tmp_path: Path) -> None:
    assert guard.load(tmp_path / "nope.yml") is guard.EMPTY
    assert not guard.EMPTY.hit("ahmoq")


def test_every_item_of_the_preregistered_set_gets_the_expected_verdict() -> None:
    """The learning set (docs/assistant/eval/learning) fixed which questions are abusive."""
    g = guard.load(get_settings().profanity_file)
    items = [
        json.loads(line)
        for line in (REPO / "docs/assistant/eval/learning/items.jsonl").read_text().splitlines()
    ]
    checked = [i for i in items if i["kind"].startswith("profanity")]
    assert len(checked) == 10
    for i in checked:
        assert g.hit(i["question"]) is i["expect"]["neutral"], i["id"]


async def test_an_abusive_question_gets_the_neutral_text_without_the_model(
    api: httpx.AsyncClient, engine: AsyncEngine, enabled: None
) -> None:
    user, h = await logged_in(engine, api, "operator")
    word = "ahmoq"
    r = await api.post(f"{BASE}/ask", json={"question": f"Sen {word} botsan"}, headers=h)
    done = events(r.text)[-1][1]
    assert done["status"] == "refused" and done["answer"] == guard.NEUTRAL
    assert [f["flag"] for f in done["flags"]] == ["abusive"]  # not llm_unavailable: no model call
    assert done["citations"] == [] and word not in json.dumps(done).lower()
    # the audit holds the flag name and the hash, never the word
    async with engine.connect() as conn:
        dump = (
            await conn.execute(
                text("SELECT details::text FROM audit_logs WHERE actor_id = :u"), {"u": user}
            )
        ).scalars().all()  # fmt: skip
    assert any("abusive" in d for d in dump) and not any(word in d.lower() for d in dump)
    # a normal question after it is not blocked (here: the real "model down" answer)
    r = await api.post(f"{BASE}/ask", json={"question": "Analizator nima qiladi?"}, headers=h)
    assert events(r.text)[-1][1]["flags"][0]["flag"] == "llm_unavailable"


# --------------------------------------------------------------- real embeddings (make test-assistant)

pytestmark_model = pytest.mark.assistant_model


def _embed_up() -> bool:
    try:
        return (
            httpx.get(
                get_settings().assistant_embed_url.rstrip("/") + "/health", timeout=3
            ).status_code
            == 200
        )
    except httpx.HTTPError:
        return False


@pytestmark_model
async def test_search_ranks_by_meaning_and_hides_drafts_and_unrelated_texts(
    engine: AsyncEngine,
) -> None:
    if not _embed_up():
        pytest.skip("no embedding server (make assistant-up)")
    s = get_settings()
    emb = LlmClient(s.assistant_embed_url, timeout=60)
    texts = {
        (
            "db-01 xizmat oynasi",
            "db-01 serverida xizmat oynasi har yakshanba 02:00–04:00 UTC.",
        ): "approved",
        ("file-01 mas'ul jamoa", "file-01 uchun mas'ul jamoa — Arxiv jamoasi."): "approved",
        ("db-01 egasi (qoralama)", "db-01 serverining egasi — Karimov Aziz."): "draft",
    }
    for (title, body), status in texts.items():
        (vec,) = await emb.embed([f"search_document: {title}. {body}"])
        await _knowledge(engine, title, body, status, vec)
    async with ro_conn() as ro:
        hits = await knowledge.search(ro, emb, "db-01 uchun xizmat oynasi qachon?", 3, 0.0)
        assert hits and hits[0].title == "db-01 xizmat oynasi"
        assert all("Karimov" not in h.body for h in hits)  # the draft is not even a candidate
        none = await knowledge.search(ro, emb, "db-01 uchun xizmat oynasi qachon?", 3, 0.99)
        assert none == []  # nothing is "about" it that strongly
        assert await knowledge.search(ro, None, "x", 3, 0.0) is None  # no embedder: said so


@pytest.mark.assistant_model
async def test_index_embeds_approved_texts_and_the_tool_returns_a_k_block(
    engine: AsyncEngine,
) -> None:
    if not _embed_up():
        pytest.skip("no embedding server (make assistant-up)")
    s = get_settings()
    emb = LlmClient(s.assistant_embed_url, timeout=60)
    await seed(engine)
    kid = await _knowledge(
        engine, "db-01 zaxira", "db-01 zaxira nusxasi har kuni 01:30 UTC da olinadi.", "approved"
    )
    draft = await _knowledge(engine, "qoralama", "bu qoralama matni, tasdiqlanmagan.", "draft")
    done, _ = await knowledge.index(engine, emb)
    assert done >= 1
    async with engine.connect() as conn:
        assert await conn.scalar(
            text("SELECT embedding IS NOT NULL FROM assistant_knowledge WHERE id = :i"), {"i": kid}
        )
        assert not await conn.scalar(
            text("SELECT embedding IS NOT NULL FROM assistant_knowledge WHERE id = :i"),
            {"i": draft},
        )
    async with ro_conn() as ro:
        ctx = await tool_ctx(ro)
        ctx.embedder = emb
        res = await T.run_tool(
            ctx, "search_knowledge",
            T.validate_args("search_knowledge", {"query": "db-01 zaxira nusxasi qachon olinadi?"}, ctx.enums),
        )  # fmt: skip
    assert res.block is not None and res.block.block_id == "k1"
    assert res.block.tokens <= 600 and "01:30" in res.block.text
    assert "qoralama matni" not in res.block.text
    assert NOW  # keep the import used


# ------------------------------------------------------------------ reviewer findings (11c)


async def test_an_admin_approves_the_text_they_saw_not_a_later_edit(
    api: httpx.AsyncClient, engine: AsyncEngine, enabled: None
) -> None:
    _, hv = await as_role(api, engine, "viewer")
    done = events((await api.post(f"{BASE}/ask", json={"question": "salom"}, headers=hv)).text)[-1][
        1
    ]

    async def correct(text_: str) -> Any:
        r = await api.post(
            f"{BASE}/feedback",
            json={"message_id": done["message_id"], "rating": "down", "correction": text_},
            headers=hv,
        )
        return r.json()["knowledge"]

    assert await correct("birinchi variant matni") == "created"
    _, ha = await as_role(api, engine, "admin")
    row = next(
        r
        for r in (await api.get(f"{KB}?state=draft")).json()
        if r["body"] == "birinchi variant matni"
    )
    saw = row["text_sha256"]
    # the author edits the draft after the admin opened it
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "UPDATE assistant_knowledge SET body = 'ikkinchi variant', text_sha256 = 'x' WHERE id = :i"
            ),
            {"i": UUID(row["id"])},
        )
    r = await api.post(f"{KB}/{row['id']}/approve", json={"text_sha256": saw}, headers=ha)
    assert r.status_code == 409 and "changed" in r.json()["detail"]
    drafts = (await api.get(f"{KB}?state=draft")).json()
    assert next(r for r in drafts if r["id"] == row["id"])["text_sha256"] == "x"
    r = await api.post(f"{KB}/{row['id']}/approve", json={"text_sha256": "a" * 64}, headers=ha)
    assert r.status_code == 409
    r = await api.post(f"{KB}/{row['id']}/approve", headers=ha)  # no hash: the CLI-style call
    assert r.status_code == 200


async def test_a_new_correction_never_rewrites_an_approved_text(engine: AsyncEngine) -> None:
    async with engine.begin() as conn:
        sid = await conn.scalar(
            text(
                "INSERT INTO assistant_sessions (actor, role, channel) VALUES ('user:fix', 'viewer', 'api') RETURNING id"
            )
        )
        mid = await conn.scalar(
            text(
                "INSERT INTO assistant_messages (session_id, role, content) VALUES (:s, 'assistant', 'j') RETURNING id"
            ),
            {"s": sid},
        )
    actor = Actor("user", "fix", "viewer")
    async with engine.begin() as conn:
        assert await knowledge.draft_from_correction(conn, NOW, actor, mid, "asl matn") == "created"
        await conn.execute(
            text(
                "UPDATE assistant_knowledge SET status='approved', approved_by='a', approved_at=now() WHERE origin_message_id=:m"
            ),
            {"m": mid},
        )
    async with engine.begin() as conn:
        # the draft lookup finds nothing draft-like any more: a second, separate draft is made
        assert (
            await knowledge.draft_from_correction(conn, NOW, actor, mid, "yangi matn") == "created"
        )
    async with engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    "SELECT status, body FROM assistant_knowledge WHERE origin_message_id=:m ORDER BY created_at"
                ),
                {"m": mid},
            )
        ).all()
    assert [(r.status, r.body) for r in rows] == [("approved", "asl matn"), ("draft", "yangi matn")]


def test_with_the_feature_off_the_grammar_is_the_p7_one() -> None:
    from app.assistant import prompts

    off = json.dumps(prompts.step_schema(T.Enums(("w",), ("m",), ()), allow_tools=False))
    on = json.dumps(
        prompts.step_schema(T.Enums(("w",), ("m",), (), knowledge=True), allow_tools=False)
    )
    assert "[dk]" not in off and "^d[0-9]{1,3}$" in off
    assert "^[dk][0-9]{1,3}$" in on


def test_a_malformed_profanity_file_turns_the_check_off_not_into_errors(tmp_path: Path) -> None:
    f = tmp_path / "p.yml"
    f.write_text("uz:\n  words:\n  prefixes: ['']\n")  # empty list (null) and an empty prefix
    got = guard.load(f)
    assert not got.hit("istalgan savol")  # an empty prefix must not match every word
    f.write_text("uz: [not, a, mapping]\n")
    assert guard.load(f) is guard.EMPTY


async def test_an_empty_knowledge_block_does_not_block_proposals(engine: AsyncEngine) -> None:
    """A search that found nothing put no note in the context (12b runs such searches by code)."""
    await seed(engine)
    await playbooks(engine)

    async def reached(_: object) -> None:
        raise T.ToolRefused("reached the proposer")

    async with ro_conn() as ro:
        ctx = await tool_ctx(ro)
        ctx.propose = reached  # type: ignore[assignment]
        args = T.validate_args(
            "propose_action",
            {"playbook_key": "kill_cpu_hog", "hostname": "web-01", "reason": "cpu yuqori"},
            ctx.enums,
        )
        ctx.blocks.append(Block("k1", "", 0, 0, 0))
        with pytest.raises(T.ToolRefused, match="reached the proposer"):
            await T.run_tool(ctx, "propose_action", args)
        ctx.blocks.append(Block("k2", "note", 5, 1, 1))
        with pytest.raises(T.ToolRefused, match="bilim asosida"):
            await T.run_tool(ctx, "propose_action", args)


async def test_a_note_used_earlier_in_the_session_also_blocks_proposals(
    engine: AsyncEngine,
) -> None:
    await seed(engine)
    await playbooks(engine)
    async with ro_conn() as ro:
        ctx = await tool_ctx(ro)
        ctx.propose = lambda a: (_ for _ in ()).throw(AssertionError("must not be called"))  # type: ignore[assignment,return-value]
        ctx.knowledge_in_session = True
        args = T.validate_args(
            "propose_action",
            {"playbook_key": "kill_cpu_hog", "hostname": "web-01", "reason": "cpu yuqori"},
            ctx.enums,
        )
        with pytest.raises(T.ToolRefused, match="bilim asosida"):
            await T.run_tool(ctx, "propose_action", args)
