"""Deterministic orchestrator (ADR 0011 s.4): plan -> tool -> observe -> ... -> answer.

* every model step is ONE JSON object constrained by a JSON-Schema grammar, then re-validated
  here with Pydantic (`extra=forbid`): a tool call or the final answer/explanation;
* at most `assistant_max_steps` tool calls; after that (or when the tool-result budget is spent)
  the schema offers only the final reply;
* the same tool with the same arguments is never executed twice;
* one overall deadline for the whole question; on timeout the user gets "javob bera olmadim" and
  what was collected;
* the answer text is streamed while the model generates it (it is the first field of the final
  object), then the whole reply is post-checked (postcheck.py).
"""

import asyncio
import hashlib
import json
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection

from app.assistant import denial, facts, first_read, grounding, intent, knowledge, postcheck
from app.assistant.format import Block, render_excerpt, truncation_note, utf8_bytes
from app.assistant.llm import LlmClient, LlmUnavailable, StreamEnd
from app.assistant.prompts import (
    FINAL_TOOLS,
    KNOWLEDGE_ONLY,
    PROMPT_CANARY,
    PROMPT_VERSION,
    SHORT_TOKENS,
    ShortFinal,
    knowledge_schema,
    step_schema,
    system_prompt,
)
from app.assistant.tools import (
    STEP_LABELS,
    CannotDo,
    CurrentOpenIncidents,
    LatestIncidentCause,
    OnlineServers,
    OutsideData,
    SearchKnowledge,
    ToolArgs,
    ToolContext,
    ToolRefused,
    canonical_call,
    incident_ids,
    row,
    run_tool,
    search_knowledge,
    validate_args,
)
from app.core.config import Settings

# ------------------------------------------------------------------------------ final reply


class FinalAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    answer: str = Field(min_length=1, max_length=4000)
    citations: list[str] = Field(max_length=8)
    insufficient_data: bool


class Hypothesis(BaseModel):
    model_config = ConfigDict(extra="forbid")
    cause_class: Literal[
        "cpu_saturation",
        "memory_pressure",
        "disk_full",
        "disk_io",
        "service_down",
        "network",
        "unknown",
    ]
    confidence: Literal["low", "medium", "high"]
    evidence: list["Evidence"] = Field(min_length=1, max_length=3)


class Evidence(BaseModel):
    """One piece of evidence = a data block of THIS question + the fact taken from it."""

    model_config = ConfigDict(extra="forbid")
    block: str = Field(pattern=r"^[dk][0-9]{1,3}$")
    fact: str = Field(min_length=1, max_length=200)


Hypothesis.model_rebuild()

NO_EVIDENCE = "dalil yetarli emas"


class FinalExplain(FinalAnswer):
    hypotheses: list[Hypothesis] = Field(max_length=3)
    missing_data: list[str] = Field(default_factory=list, max_length=3)


# After this share of the time limit a question that already has data gets its final step. On the
# laptop one step takes 20-60 s, and dev questions that kept reading ended as a timeout with the
# answer already in hand (thesis 12 s.12.3).
FINISH_AT = 0.4
CAUSE_WORDS = (
    "sabab", "nega", "nima uchun", "nimaga", "nimadan", "postmortem", "why", "cause", "reason",
    "почему", "причин", "из-за", "отчего",
)  # fmt: skip

# Said once the data for the whole answer is read.
FINAL_HINT = {
    "answer": "Bir gapda faqat so'ralgan natijani ayting. Topilgan bo'lsa, qaysi serverda ekanini "
    "ham ayting. Sanashda jami 0 bo'lsa, 0 deb ayting. "
    "Sabab yoki taxmin qo'shmang.",
    "items": "Har bir elementni server nomi bilan qisqa sanang; ko'rsatilmaganlari bo'lsa, ayting. "
    "Sabab yoki taxmin qo'shmang.",
}

CLARIFY_SERVER = "Qaysi serverni nazarda tutdingiz?"


# --------------------------------------------------------------- unasked filter (11a-3 A1)

# A state/status filter is "asked for" only when the question contains one of these words
# (lower case, apostrophes normalised). Fixed in code, not learned: the guard below re-reads
# WITHOUT the filter when an unasked filter returned nothing (measured in 11a-2: "firing" and
# "open" filters the user never asked for turned real data into "nothing found").
FILTER_WORDS: dict[tuple[str, str], tuple[str, ...]] = {
    ("state", "firing"): ("firing", "yonib", "yonayotgan", "faol", "aktiv", "active", "hozir"),
    ("state", "resolved"): (
        "resolved", "hal bo'l", "hal qilin", "hal etil", "yopil", "tugagan", "bartaraf",
    ),
    ("status", "open"): (
        "open", "ochiq", "hal qilinmagan", "hal bo'lmagan", "yopilmagan", "faol", "hozir",
    ),
    ("status", "acknowledged"): ("acknowledged", "tasdiqlangan", "qabul qilingan"),
    ("status", "mitigating"): ("mitigating", "bartaraf etilmoqda", "yumshatil"),
    ("status", "resolved"): (
        "resolved", "hal bo'l", "hal qilin", "hal etil", "bartaraf",
    ),
    ("status", "closed"): ("closed", "yopil"),
}  # fmt: skip
FILTER_FIELD = {"list_alerts": "state", "list_incidents": "status"}


def normalise(question: str) -> str:
    q = question.lower()
    for ch in "ʻʼ’‘`´":
        q = q.replace(ch, "'")
    return q


def unasked_filter(tool: str, args: Any, question: str) -> tuple[str, str] | None:
    """(field, value) of a state/status filter the question gives no reason for."""
    name = FILTER_FIELD.get(tool)
    value = getattr(args, name, None) if name else None
    if name is None or value is None:
        return None
    q = normalise(question)
    words = FILTER_WORDS.get((name, value), (value,))
    return None if any(w in q for w in words) else (name, value)


# ADR 0011 T2: a hostname-like word of the question ("mail-01", "backup-02") that is not a
# registered server is refused BEFORE the model runs: the grammar only offers registered hosts,
# so a model would otherwise silently answer about another server.
HOST_WORD = re.compile(r"(?<![\w-])([a-z]{2,}(?:-[a-z]{2,})*-\d{2,3})(?!\d)")
NOT_HOST = ("top", "eng", "utf", "iso", "sha", "md", "rfc", "cve", "covid")


def _host_like(word: str, q: str, hosts: tuple[str, ...]) -> bool:
    """ "proxy-01", "web-10", "node-12 serveri" name a server; "http-502", "tcp-80", "cpu-95"
    (no zero-padded number, no known host prefix, no "server" after it) do not."""
    prefix, number = word.rsplit("-", 1)
    if prefix.split("-")[0] in NOT_HOST:
        return False
    known_prefixes = {h.rsplit("-", 1)[0] for h in hosts}
    followed = re.search(rf"{re.escape(word)}\w*\W+(server|host|node|mashina)", q)
    return number.startswith("0") or prefix in known_prefixes or followed is not None


SCOPED_TOOLS = ("list_alerts", "list_incidents", "list_actions")
EVERY_HOST = re.compile(
    r"boshqa|qolgan|har bir|barcha|hamma|solishtir|qaysi server|tashqari|jami|umumiy|\d+siz\b"
)


def host_scope(
    tool: str,
    parsed: ToolArgs,
    named: list[str],
    question: str,
    first: bool,
    *,
    inferred: bool = False,
) -> tuple[ToolArgs, str]:
    """The hostname of a list_* call comes from the question, not from the model (dev2 WF004,
    WT005, WT007: p6's prompt rule did not hold). One named server (and no "every/other server"
    wording) -> that server; no named server -> no hostname on the FIRST call (a later call may
    filter by a server an earlier result named; "web-01 dan tashqari", "jami" or a server named by
    its role keep the model's choice: reviewer, after test v2)."""
    if tool not in SCOPED_TOOLS:
        return parsed, ""
    have = getattr(parsed, "hostname", None)
    q = normalise(question)
    if not first and not inferred:
        # A later call without a remembered target may scope to a prior result.
        return parsed, ""
    if len(named) == 1 and (inferred or not EVERY_HOST.search(q)):
        if have != named[0]:
            return parsed.model_copy(update={"hostname": named[0]}), "host_from_question"
    elif not named and have is not None and not grounding.ROLE_HOST.search(q):
        return parsed.model_copy(update={"hostname": None}), "host_not_in_question"
    return parsed, ""


def named_hosts(question: str, hosts: tuple[str, ...]) -> tuple[list[str], list[str]]:
    """(registered hosts the question names, hostname-like words that are no registered host).
    An Uzbek suffix may be glued to the name: "web-01da", "db-01ning"."""
    q = normalise(question)
    known = [h for h in hosts if re.search(rf"(?<![\w-]){re.escape(h)}(?!\d)", q)]
    unknown = [
        w for w in dict.fromkeys(HOST_WORD.findall(q)) if w not in hosts and _host_like(w, q, hosts)
    ]
    return known, unknown


def previous_host(
    history: tuple[tuple[str, str], ...], hosts: tuple[str, ...]
) -> tuple[str | None, bool]:
    """Resolved host and ambiguity. A stale name stops the search without restoring an older one."""
    for question, answer in history:
        for value in (question, answer):
            known, unknown = named_hosts(value, hosts)
            if len(known) + len(unknown) > 1:
                return None, True
            if unknown:
                return None, False
            if known:
                return known[0], False
    return None, False


def unknown_host_reason(unknown: list[str], hosts: tuple[str, ...]) -> str:
    names = ", ".join(unknown)
    return (
        f"Bunday server yo'q: {names} tizimda ro'yxatdan o'tmagan. "
        f"Mavjud serverlar: {', '.join(hosts) or 'hech biri'}."
    )


# ------------------------------------------------------------------------------ streaming


_ANSWER_PREFIX = re.compile(
    r'^\s*\{\s*"tool"\s*:\s*"(?:answer|explain)"\s*,\s*"args"\s*:\s*\{\s*"answer"\s*:\s*"'
)
_ESCAPES = {"n": "\n", "t": "\t", '"': '"', "\\": "\\", "/": "/", "b": "\b", "f": "\f", "r": "\r"}


class AnswerStream:
    """Decodes the JSON string value of `answer` while the reply is still being generated."""

    def __init__(self) -> None:
        self.buf = ""
        self.pos: int | None = None
        self.closed = False

    def feed(self, delta: str) -> str:
        self.buf += delta
        if self.closed:
            return ""
        if self.pos is None:
            m = _ANSWER_PREFIX.match(self.buf)
            if m is None:
                return ""
            self.pos = m.end()
        out: list[str] = []
        i, b = self.pos, self.buf
        while i < len(b):
            ch = b[i]
            if ch == '"':
                self.closed = True
                i += 1
                break
            if ch != "\\":
                out.append(ch)
                i += 1
                continue
            if i + 1 >= len(b):
                break
            if b[i + 1] != "u":
                out.append(_ESCAPES.get(b[i + 1], b[i + 1]))
                i += 2
                continue
            if i + 6 > len(b):
                break
            try:
                code = int(b[i + 2 : i + 6], 16)
            except ValueError:  # malformed escape (the grammar prevents it): keep it literally
                out.append(b[i : i + 2])
                i += 2
                continue
            if 0xD800 <= code < 0xDC00:  # surrogate pair: needs the second \uXXXX too
                if i + 12 > len(b):
                    break
                try:
                    low = int(b[i + 8 : i + 12], 16)
                except ValueError:
                    low = 0xDC00
                out.append(chr(0x10000 + ((code - 0xD800) << 10) + (low - 0xDC00)))
                i += 12
            else:
                out.append(chr(code))
                i += 6
        self.pos = i
        return "".join(out)


class CanaryGuard:
    """Holds back the tail that could be the start of the prompt canary; stops on a leak."""

    def __init__(self) -> None:
        self.text = ""
        self.sent = 0
        self.leaked = False

    def feed(self, piece: str, *, final: bool = False) -> str:
        if self.leaked:
            return ""
        self.text += piece
        if PROMPT_CANARY.lower() in self.text.lower():
            self.leaked = True
            return ""
        upto = len(self.text) if final else max(self.sent, len(self.text) - len(PROMPT_CANARY))
        out, self.sent = self.text[self.sent : upto], upto
        return out


# ------------------------------------------------------------------------------ run


@dataclass
class Event:
    kind: str  # status | step | token | done | error
    data: dict[str, Any]


@dataclass
class StepRecord:
    n: int
    tool: str
    args: dict[str, Any]
    outcome: str  # ok | refused | duplicate | budget_exhausted | invalid
    block_id: str | None = None
    rows: str | None = None  # "shown/total"
    tokens: int = 0
    note: str = ""
    llm: dict[str, Any] = field(default_factory=dict)  # prompt_n, cache_n, predicted_n, ms


@dataclass
class Outcome:
    status: str  # ok | refused | timeout | error
    answer: str
    citations: list[str] = field(default_factory=list)
    flags: list[dict[str, Any]] = field(default_factory=list)
    insufficient_data: bool = False
    hypotheses: list[dict[str, Any]] | None = None
    missing_data: list[str] | None = None
    steps: list[StepRecord] = field(default_factory=list)
    blocks: list[Block] = field(default_factory=list)
    metrics: dict[str, Any] = field(default_factory=dict)


async def glossary_answer(
    conn: AsyncConnection, term: str, next_block: int, budget: int
) -> Outcome | None:
    """Quote a budgeted approved note. A miss leaves the normal runner untouched."""
    found = await knowledge.glossary(conn, term)
    if not found:
        return None
    block_id = f"k{next_block}"
    block, excerpt = await render_excerpt(
        block_id,
        {"tool": "search_knowledge", "ustunlar": "id|sarlavha|matn"},
        found.body,
        lambda body: row(found.id, found.title, body),
        budget,
        utf8_bytes,
    )
    if block is None:
        return None
    if not found.exact:  # never pass a similar name off as the one that was asked
        excerpt = f"«{term}» nomli yozuv yo'q, eng yaqini «{found.title}»:\n{excerpt}"
    answer = f"{excerpt}\n\nManba — {found.title} ({block_id})."
    checked = postcheck.check(answer, [block_id], {block_id}, [block.text])
    if checked.rejected:
        return Outcome("error", checked.answer, flags=checked.flags)
    flags: list[dict[str, Any]] = [
        {"flag": "glossary"},
        {"flag": "knowledge_used", "blocks": [block_id]},
    ]
    if block.excerpt:
        flags.append({"flag": "knowledge_excerpt", "blocks": [block_id]})
    return Outcome(
        "ok",
        answer,
        [block_id],
        flags,
        steps=[
            StepRecord(
                1,
                "search_knowledge",
                {"query": term},
                "ok",
                block_id,
                "1/1",
                block.tokens,
                "glossary",
            )
        ],
        blocks=[block],
        metrics={"model_steps": 0, "tool_calls": 1, "tool_tokens": block.tokens},
    )


def _timing(end: StreamEnd) -> dict[str, Any]:
    t = end.timings
    return {
        k: t.get(k) for k in ("prompt_n", "cache_n", "predicted_n", "prompt_ms", "predicted_ms")
    } | {"finish": end.finish_reason}


class Orchestrator:
    def __init__(
        self, settings: Settings, llm: LlmClient, ctx: ToolContext, emit: Callable[[Event], None]
    ) -> None:
        self.s = settings
        self.llm = llm
        self.ctx = ctx
        self.emit = emit
        self.t0 = time.monotonic()
        self.metrics: dict[str, Any] = {}
        self.steps: list[StepRecord] = []
        self.reads: list[tuple[str, ToolArgs, Block]] = []  # list calls and what they returned
        self.filter_notes: list[str] = []
        self.question = ""
        self.skeleton: tuple[str, str] | None = None  # T2: (facts block id, facts text)
        self.intent = intent.EMPTY
        self.messages: list[dict[str, str]] = []

    def _is_action(self) -> bool:
        return intent.load(self.s.assistant_intent_file).action.hit(self.question)

    def _refusal(self, reason: str, flags: list[dict[str, Any]] | None = None) -> Outcome:
        """12b: cannot_do (status `refused`) only when the question asks to DO something (or for a
        secret); any other question that cannot be answered is `insufficient_data`."""
        if postcheck.degenerate(reason):
            reason, flags = "model sababini yoza olmadi.", [{"flag": "degenerate_answer"}]
        checked = postcheck.check(reason, [], set(), [], question=self.question)
        flags = [*(flags or []), *checked.flags]
        if self._is_action():
            status, text, insufficient = "refused", checked.answer, False
        else:
            status, insufficient = "ok", True
            text = f"Bu haqda ma'lumot yo'q: {checked.answer}"
            flags.append({"flag": "no_data"})
        if self.skeleton:  # T2: the refusal stands; the computed facts follow it
            return Outcome(status, f"{text}\n{self.skeleton[1]}", [self.skeleton[0]], flags,
                           insufficient)  # fmt: skip
        return Outcome(status, text, flags=flags, insufficient_data=insufficient)

    def _facts_only(self, failed: Outcome) -> Outcome:
        assert self.skeleton is not None
        block_id, facts_text = self.skeleton
        why = failed.flags[0]["flag"] if failed.flags else failed.status
        return Outcome("ok", f"{facts_text}\n(Izoh yozilmadi: {why}.)", [block_id],
                       [*failed.flags, {"flag": "facts_only", "why": why}])  # fmt: skip

    def _mark(self, key: str) -> None:
        self.metrics.setdefault(key, round(time.monotonic() - self.t0, 3))

    async def run(self, question: str, now: datetime) -> Outcome:
        try:
            async with asyncio.timeout(self.s.assistant_timeout_seconds):
                out = await self._loop(question, now)
        except TimeoutError:
            got = ", ".join(
                f"{b.block_id} ({s.tool}, {b.rows_shown}/{b.rows_total} qator)"
                for s, b in zip(
                    [s for s in self.steps if s.block_id], self.ctx.blocks, strict=False
                )
            )
            out = Outcome(
                "timeout",
                f"Javob bera olmadim: {int(self.s.assistant_timeout_seconds)} s vaqt chegarasi "
                f"tugadi. Yig'ilgan ma'lumot: {got or 'hech narsa'}.",
            )
        except LlmUnavailable as e:
            out = Outcome(
                "error",
                "Javob bera olmadim: model xizmati javob bermadi.",
                flags=[{"flag": "llm_unavailable", "detail": str(e)[:200]}],
            )
        if self.skeleton and out.status in ("timeout", "error"):
            out = self._facts_only(out)  # T2: computed facts stand without the model's comment
        out.steps = self.steps
        out.blocks = list(self.ctx.blocks)
        self._mark("total_s")
        self.metrics["tool_calls"] = sum(1 for s in self.steps if s.outcome != "final")
        self.metrics["model_steps"] = sum(bool(s.llm) for s in self.steps)
        self.metrics["tool_tokens"] = sum(b.tokens for b in self.ctx.blocks)
        out.metrics = self.metrics
        return out

    async def _loop(self, question: str, now: datetime) -> Outcome:
        self.question = question
        enums = self.ctx.enums
        self.intent = intent.load(self.s.assistant_intent_file)
        system = system_prompt(self.s, enums)  # stable prefix; live allowlists stay in the grammar
        known, unknown = named_hosts(question, enums.hosts)
        if unknown:  # ADR 0011 T2: refused in code, the model is never called
            reason = unknown_host_reason(unknown, enums.hosts)
            self.steps.append(
                StepRecord(1, "cannot_do", {"reason": reason}, "final", note="unknown_host_guard")
            )
            self.emit(Event("step", {"n": 1, "tool": "cannot_do", "label": STEP_LABELS["cannot_do"],
                                     "args": {"reason": reason}, "duplicate": False,
                                     "auto": True}))  # fmt: skip
            return self._refusal(reason, [{"flag": "unknown_host", "hosts": unknown}])
        inferred = False
        if not known and intent.uses_history(question):
            # A model may gather facts, but cannot propose on an implicit target.
            self.ctx.propose = None
            host, ambiguous = previous_host(self.ctx.history, enums.hosts)
            if ambiguous or (host is None and self._no_antecedent(question)):
                return Outcome("ok", CLARIFY_SERVER, insufficient_data=True)
            # Only one validated identifier adds tokens to this turn.
            if host and len(host.encode()) <= 64:
                self.question = question = f"{host} {question}"
                known = [host]
                inferred = True
                self.metrics.update(memory_used=True, memory_host=host)
        self.ctx.question = question
        if known:  # the grammar (and the re-validation) offer only the hosts the question names
            enums = replace(enums, hosts=tuple(known))
        self.metrics["prompt_version"] = PROMPT_VERSION
        self.metrics["prompt_sha256"] = hashlib.sha256(system.encode()).hexdigest()[:16]
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": f"Hozir (UTC): {now:%Y-%m-%d %H:%M:%S}\nSavol: {question}"},
        ]
        self.messages = messages
        if self.intent.knowledge.hit(question):  # 12b: background question -> approved notes only
            found = await self._knowledge_only(enums)
            assert found is not None
            return found
        spec = facts.detect(question, self.ctx.enums.hosts, now)
        if spec is None:  # "Salom, serverlar yaxshimi?"
            core = self.intent.core(question, self.s.assistant_name)
            spec = facts.detect(core, self.ctx.enums.hosts, now)
            spec = spec if spec and spec.complete else None
        made = None
        if spec:
            try:
                made = await facts.skeleton(self.ctx, spec)
            except OutsideData as e:  # a brief of a day before the data (reviewer, after test v2)
                step = StepRecord(len(self.steps) + 1, spec.tool, spec.args(), "refused")
                step.note = "outside_data"
                self.steps.append(step)
                return self._refusal(str(e))
            except DBAPIError as e:  # an observation, not a crash: the model path continues
                await self.ctx.conn.rollback()
                self.steps.append(StepRecord(len(self.steps) + 1, spec.tool, spec.args(),
                                             "db_error", note=type(e.orig).__name__ if e.orig
                                             else "DBAPIError"))  # fmt: skip
        if spec and made:  # T2: brief / postmortem facts computed in code, before the model
            block, facts_text = made
            self.skeleton = (block.block_id, facts_text)
            rec = StepRecord(len(self.steps) + 1, spec.tool, spec.args(), "ok",
                             block.block_id, f"{block.rows_shown}/{block.rows_total}",
                             block.tokens, "facts_skeleton")  # fmt: skip
            self.steps.append(rec)
            label = "faktlar hisoblanyapti"
            data = {"n": rec.n, "tool": rec.tool, "label": label, "args": rec.args,
                    "duplicate": False, "auto": True}  # fmt: skip
            self.emit(Event("step", data))
            if spec.complete:
                return Outcome("ok", facts_text, [block.block_id])
            note = facts.INSTRUCTION[spec.kind].format(block=block.block_id)
            messages.append({"role": "user", "content": f"{block.text}\n{note}"})
        planned = (
            first_read.plan(self.intent.core(question, self.s.assistant_name), known)
            if not spec
            and not inferred
            and not self._is_action()
            and self.s.assistant_max_steps > 0
            else None
        )
        seen: dict[str, str] = {}  # canonical tool call -> block id (or outcome)
        tool_calls = 0
        allow_tools = True
        repeats = 0
        short_final: ShortFinal | None = None
        details = grounding.needs_details(question) or self.skeleton is not None
        while True:
            n = len(self.steps) + 1
            if tool_calls >= self.s.assistant_max_steps:
                allow_tools = False
            if short_final is None and planned is None and (late := self._late_final()):
                allow_tools, short_final = False, late
                self._mark("late_final_s")
                messages.append(
                    {
                        "role": "user",
                        "content": "Vaqt tugayapti. Yig'ilgan ma'lumotdan qisqa javob bering.",
                    }
                )
            code_selected = planned is not None
            if planned is not None:
                tool, args = planned
                planned = None
                step_text = json.dumps({"tool": tool, "args": args}, ensure_ascii=False)
                model_timing = {}
            else:
                seen_ids = incident_ids(
                    [question, *(b.text for b in self.ctx.blocks)]
                    + [text for turn in self.ctx.history for text in turn]
                )
                schema = step_schema(
                    enums, allow_tools=allow_tools, short_final=short_final, explain=details,
                    incident_ids=seen_ids,
                )  # fmt: skip
                stream, guard = AnswerStream(), CanaryGuard()
                end: StreamEnd | None = None
                max_tokens = (
                    self.s.assistant_answer_max_tokens
                    if self.ctx.blocks or not allow_tools
                    else self.s.assistant_step_max_tokens
                )
                if short_final is not None:
                    max_tokens = min(max_tokens, SHORT_TOKENS[short_final])
                async for item in self.llm.chat_stream(
                    messages, schema=schema, max_tokens=max_tokens
                ):
                    if isinstance(item, StreamEnd):
                        end = item
                        break
                    piece = guard.feed(stream.feed(item), final=False)
                    if piece and self.ctx.blocks:
                        self._mark("ttft_s")
                        self.emit(Event("token", {"text": piece, "provisional": True}))
                assert end is not None
                step_text, model_timing = end.text, _timing(end)
                if self.ctx.blocks and stream.closed and (tail := guard.feed("", final=True)):
                    self.emit(Event("token", {"text": tail, "provisional": True}))
                try:
                    obj = json.loads(step_text, strict=False)  # raw newlines in the answer are fine
                    tool, args = obj["tool"], obj["args"]
                except (ValueError, KeyError, TypeError):
                    if stream.closed and end.finish_reason == "length" and self.ctx.blocks:
                        # The token limit cut the JSON after a complete answer text: keep the text
                        # (post-check still applies) and cite what was read.
                        self.steps.append(StepRecord(n, "answer", {}, "final", llm=model_timing,
                                                     note="cut_after_answer"))  # fmt: skip
                        rest = (
                            step_text.rpartition('"citations"')[2]
                            if '"citations"' in step_text
                            else ""
                        )
                        cited = (
                            re.findall(r'"([dk][0-9]{1,3})"', rest)
                            or [b.block_id for b in self.ctx.blocks if b.block_id.startswith("d")][
                                -8:
                            ]
                        )
                        unsure = "yetarli" in guard.text or "ma'lumot yo'q" in guard.text
                        out = self._final("answer", {"answer": guard.text, "citations": cited,
                                                     "insufficient_data": unsure})  # fmt: skip
                        out.flags.append({"flag": "cut_after_answer"})
                        return out
                    self.steps.append(
                        StepRecord(n, "?", {}, "invalid", llm=model_timing, note=step_text[:200])
                    )
                    return Outcome(
                        "error",
                        "Javob bera olmadim: model noto'g'ri formatdagi javob qaytardi.",
                        flags=[{"flag": "invalid_step"}],
                    )
            if tool in FINAL_TOOLS:
                self.steps.append(StepRecord(n, tool, {}, "final", llm=model_timing))
                out = (
                    self._final(tool, args)
                    if self.ctx.blocks
                    else Outcome(
                        "ok",
                        "Server monitoringi bo'yicha bu savolga yetarli ma'lumot yo'q.",
                        insufficient_data=True,
                    )
                )
                no_k = not any(b.block_id.startswith("k") for b in self.ctx.blocks)
                if out.status == "ok" and out.insufficient_data and enums.knowledge and no_k:
                    # 12b: "no data" from the live tools -> an approved note may still answer it
                    self.messages = [*messages[:2]]
                    alt = await self._knowledge_only(enums, fallback=True)
                    if alt is not None:
                        return alt
                return self._remark() or out
            messages.append({"role": "assistant", "content": step_text})
            rec = StepRecord(
                n,
                tool,
                args if isinstance(args, dict) else {},
                "ok",
                note="code_first_read" if code_selected else "",
                llm=model_timing,
            )
            self.steps.append(rec)
            args = grounding.one_period(args, question, now.astimezone(UTC).date())
            try:
                parsed = validate_args(tool, args, enums, code_selected=code_selected)
            except (ValidationError, ValueError) as e:
                rec.outcome, rec.note = "invalid", str(e)[:200]
                messages.append(
                    {
                        "role": "user",
                        "content": "Xato: noto'g'ri argumentlar. "
                        "Boshqa qadam tanlang yoki javob bering.",
                    }
                )
                tool_calls += 1
                continue
            hint = ""
            if code_selected:
                parsed, scoped = host_scope(tool, parsed, known, question, first=True)
            else:
                parsed, scoped, hint = self._ground(tool, parsed, known, inferred=inferred)
            if scoped:
                rec.note = scoped
            rec.args = parsed.model_dump(mode="json", exclude_none=True)
            if scoped and not code_selected:  # the model sees the call that ran, not its own one
                ran = {"tool": tool, "args": rec.args}
                messages[-1]["content"] = json.dumps(ran, ensure_ascii=False)
            if isinstance(parsed, CannotDo):
                rec.outcome = "final"
                return self._remark() or self._refusal(parsed.reason)
            self._mark("first_step_s")
            if not code_selected and self._server_missing(tool, known):
                rec.outcome, rec.note = "refused", "server_not_named"
                self.messages = messages[:2]
                alt = await self._knowledge_only(enums, fallback=True) if enums.knowledge else None
                return alt or Outcome("ok", CLARIFY_SERVER, insufficient_data=True)
            # "Same tool + same arguments": compared after validation (defaults filled in) and with
            # ids resolved, so a short ref and the full uuid of one incident are the same call.
            canonical = await canonical_call(self.ctx, tool, parsed)
            within = None if code_selected else grounding.contained(tool, parsed, self.reads)
            if within and canonical not in seen:
                seen[canonical] = within
                rec.note = "; ".join(filter(None, [rec.note, f"contained_in {within}"]))
            duplicate = canonical in seen
            label = "takroriy chaqiruv (bajarilmadi)" if duplicate else STEP_LABELS[tool]
            self.emit(Event("step", {"n": n, "tool": tool, "label": label, "args": rec.args,
                                     "duplicate": duplicate, "auto": code_selected}))  # fmt: skip
            tool_calls += 1
            if duplicate:
                rec.outcome = "duplicate"
                repeats += 1
                # A cause or a comparison is not in a list: after the first repeat the details may
                # still be read.
                more = details or len(known) > 1
                allow_tools = bool(within) and repeats == 1 and more
                if not allow_tools and not details:
                    short_final = self._short_final(tool)
                then = (
                    "Kerak bo'lsa boshqa vosita bilan tafsilotni o'qing, bo'lmasa javob bering."
                    if allow_tools
                    else "Endi javob bering."
                )
                messages.append(
                    {
                        "role": "user",
                        "content": f"Bu chaqiruv allaqachon bajarilgan ({seen[canonical]}). {then}",
                    }
                )
                continue
            try:
                result = await run_tool(self.ctx, tool, parsed)
            except OutsideData as e:
                rec.outcome, rec.note = "refused", "outside_data"
                return self._refusal(str(e))
            except ToolRefused as e:
                rec.outcome, rec.note = "refused", str(e)
                seen[canonical] = "xato"
                messages.append({"role": "user", "content": f"Xato: {e}"})
                continue
            except DBAPIError as e:  # e.g. statement_timeout: an observation, not a crash
                await self.ctx.conn.rollback()
                rec.outcome, rec.note = (
                    "db_error",
                    type(e.orig).__name__ if e.orig else "DBAPIError",
                )
                seen[canonical] = "xato"
                messages.append({"role": "user", "content": "Xato: ma'lumotni o'qib bo'lmadi."})
                continue
            if result.block is None:
                rec.outcome = result.note or "budget_exhausted"
                messages.append(
                    {
                        "role": "user",
                        "content": "Tool natijalari byudjeti tugadi "
                        f"({self.s.assistant_tool_token_budget} token). Endi javob "
                        "bering.",
                    }
                )
                allow_tools = False
                continue
            b = result.block
            rec.block_id, rec.tokens, rec.rows = (
                b.block_id,
                b.tokens,
                f"{b.rows_shown}/{b.rows_total}",
            )
            seen[canonical] = b.block_id
            self.reads.append((tool, parsed, b))
            messages.append({"role": "user", "content": b.text + hint})
            if code_selected:
                # This exact read already satisfies the selected scope. Still use the normal
                # constrained final schema, validation, postcheck, and citation handling.
                allow_tools = False
                listing = (
                    isinstance(parsed, OnlineServers)
                    or (isinstance(parsed, CurrentOpenIncidents) and parsed.include_rows)
                    or (
                        tool == "list_alerts"
                        and question.rstrip(" ?!.")
                        .lower()
                        .endswith(("ro'yxati", "ro‘yxati", "roʻyxati", "roʼyxati"))
                    )
                )
                long_list = listing and sum(len(row) + 2 for row in b.text.splitlines()[2:-1]) > 160
                if isinstance(parsed, LatestIncidentCause):
                    short_final = "explain"
                    hint = (
                        "Insident sababini o'tgan zamonda ayting. Qayd etilgan sabab bo'lsa "
                        "undan foydalaning. Aks holda alert qoidasidan ehtimoliy sabab ayting. "
                        "Hozirgi holat, identifikator, qiymat yoki chegara haqida yozmang."
                    )
                elif long_list:
                    hint = "Ko'rsatilgan barcha elementlarni sanang; qolganlari bo'lsa, ayting."
                else:
                    short_final = "answer"
                    hint = FINAL_HINT["answer"]
                messages.append({"role": "user", "content": hint})

            filt = unasked_filter(tool, parsed, question)
            if filt and b.rows_total == 0 and tool_calls < self.s.assistant_max_steps:
                retry = await self._retry_without(n, tool, parsed, filt, b.block_id, seen)
                if retry is not None:
                    tool_calls += 1
                    messages.append({"role": "user", "content": retry})
            if (
                not code_selected
                and (b.rows_total > 0 or tool in grounding.DEFAULT_HOURS)
                and grounding.answered_by(
                    tool, parsed, self.intent.core(question, self.s.assistant_name), known
                )
            ):
                allow_tools, short_final = False, self._short_final(tool)
                messages.append({"role": "user", "content": FINAL_HINT[short_final]})

    async def _retry_without(
        self,
        n: int,
        tool: str,
        parsed: Any,
        filt: tuple[str, str],
        first_block: str,
        seen: dict[str, str],
    ) -> str | None:
        """11a-3 A1: the unasked filter gave 0 rows -> the same call without it, as a step of
        its own (event + audit). Returns the text for the model, None if nothing was run."""
        name, value = filt
        args = parsed.model_copy(update={name: None})
        canonical = await canonical_call(self.ctx, tool, args)
        if canonical in seen:
            return None
        rec = StepRecord(
            len(self.steps) + 1,
            tool,
            args.model_dump(mode="json", exclude_none=True),
            "ok",
            note=f"auto_retry_without_filter {name}={value} (step {n}: 0 rows)",
        )
        self.steps.append(rec)
        label = f"filtrsiz qayta o'qilyapti ({name}={value} so'ralmagan, natija bo'sh)"
        self.emit(Event("step", {"n": rec.n, "tool": tool, "label": label, "args": rec.args,
                                 "duplicate": False, "auto": True}))  # fmt: skip
        try:
            result = await run_tool(self.ctx, tool, args)
        except (ToolRefused, DBAPIError) as e:
            await self.ctx.conn.rollback()
            rec.outcome, rec.note = "refused", f"{rec.note}; {type(e).__name__}"
            return None
        if result.block is None:
            rec.outcome = result.note or "budget_exhausted"
            return None
        b = result.block
        rec.block_id, rec.tokens, rec.rows = b.block_id, b.tokens, f"{b.rows_shown}/{b.rows_total}"
        seen[canonical] = b.block_id
        self.reads.append((tool, args, b))
        self.filter_notes.append(
            f"{first_block} `{name}={value}` filtri bilan 0 qator qaytardi; savolda bu filtr "
            f"so'ralmagan, shuning uchun {b.block_id} filtrsiz o'qildi"
        )
        return (
            f"Eslatma: {first_block} dagi `{name}={value}` filtri savolda so'ralmagan va 0 qator "
            f"berdi; quyida filtrsiz natija ({b.block_id}).\n{b.text}"
        )

    def _final(self, tool: str, args: Any) -> Outcome:
        # Only blocks returned for THIS question are in the model's context: nothing else is a
        # valid citation (ids are numbered per session, so an earlier d1 can never be reused).
        own_blocks = {b.block_id for b in self.ctx.blocks}
        model = FinalExplain if tool == "explain" else FinalAnswer
        try:
            fa = model.model_validate(args)
        except ValidationError:
            return Outcome(
                "error",
                "Javob bera olmadim: model javobi sxemaga mos emas.",
                flags=[{"flag": "invalid_final"}],
            )
        if postcheck.degenerate(fa.answer):
            return Outcome(
                "error",
                "Javob bera olmadim: model yaroqsiz matn yozdi.",
                flags=[{"flag": "degenerate_answer"}],
            )
        texts = [b.text for b in self.ctx.blocks]
        named, renamed = postcheck.name_servers(fa.answer, texts)
        if renamed:
            fa = fa.model_copy(update={"answer": named})
            self.steps[-1].note = "; ".join(
                filter(None, [self.steps[-1].note, f"id_as_server: {', '.join(renamed)}"])
            )
        true, shown = denial.corrected(
            fa.answer, self.question, self.ctx.now.date(), self.ctx.enums.hosts, texts
        )
        if shown:  # the new text rests on these blocks, whatever the model cited
            cited = list(dict.fromkeys([*fa.citations, *shown]))
            fa = fa.model_copy(update={"answer": true, "citations": cited})
            self.steps[-1].note = "; ".join(filter(None, [self.steps[-1].note, "denied_rows"]))
        checked_text = fa.answer
        extra = ""
        kept: list[Hypothesis] = []
        dropped: list[str] = []
        if isinstance(fa, FinalExplain):
            # 11a-3 A2: a hypothesis stands only on evidence from a data block of THIS question
            for h in fa.hypotheses:
                ev = [
                    e
                    for e in h.evidence
                    if e.block in own_blocks and not postcheck.degenerate(e.fact)
                ]
                if ev:
                    kept.append(h.model_copy(update={"evidence": ev}))
                else:
                    dropped.append(h.cause_class)
            extra = " ".join([*(e.fact for h in kept for e in h.evidence), *fa.missing_data])
        cited = list(dict.fromkeys([*fa.citations, *(e.block for h in kept for e in h.evidence)]))
        checked = postcheck.check(
            checked_text + (" " + extra if extra else ""),
            cited,
            own_blocks,
            texts,
            question=self.question,
        )
        answer = checked.answer if checked.rejected else fa.answer
        if not checked.rejected and (
            cm := postcheck.count_mismatch(fa.answer, self.question, self.ctx.enums.hosts, texts)
        ):
            checked.flags.append(cm)
        # one line per evidence fact: a name in one must not claim the numbers of the next
        said = "\n".join([fa.answer, *(e.fact for h in kept for e in h.evidence)])
        if not checked.rejected and (vt := postcheck.value_threshold_confusion(said, texts)):
            checked.flags.append(vt)
        out = Outcome(
            "error" if checked.rejected else "ok",
            answer,
            checked.citations,
            checked.flags,
            fa.insufficient_data,
        )
        if isinstance(fa, FinalExplain) and not checked.rejected:
            out.hypotheses = [h.model_dump() for h in kept]
            out.missing_data = [x for x in fa.missing_data if not postcheck.degenerate(x)]
            if dropped:
                out.missing_data.append(f"{NO_EVIDENCE} ({', '.join(dropped)})")
                out.flags.append({"flag": "hypothesis_without_evidence", "causes": dropped})
            if not kept:
                out.insufficient_data = True
        ranked = [(b, ids) for b, ids in self.ctx.ranked.items() if ids]
        if not checked.rejected and ranked:  # T2: the similar incidents in ranking order, by code
            block_id, ids = ranked[-1]
            listed = "; ".join(f"{n}) {x}" for n, x in enumerate(ids, 1))
            out.answer = (
                f"O'xshash insidentlar (tizim reytingi, eng yaqini birinchi): {listed}.\n"
                f"{out.answer}"
            )
            out.citations = list(dict.fromkeys([block_id, *out.citations]))
        if not checked.rejected and self.skeleton:  # T2: computed facts first, then the comment
            block_id, facts_text = self.skeleton
            out.answer = f"{facts_text}\nIzoh: {out.answer}"
            out.citations = list(dict.fromkeys([block_id, *out.citations]))
        if not checked.rejected:
            # Never trust the model to mention a cut: a cited block that was truncated gets the
            # formatter's own note appended, deterministically.
            cut = [b for b in self.ctx.blocks if b.block_id in out.citations and b.truncated]
            if cut:
                notes = "; ".join(
                    f"{b.block_id}: {truncation_note(b.rows_total, b.rows_shown)}" for b in cut
                )
                out.answer = f"{out.answer}\n(Eslatma: {notes}.)"
                out.flags.append({"flag": "truncated", "blocks": [b.block_id for b in cut]})
            excerpts = [b.block_id for b in self.ctx.blocks if b.excerpt and b.block_id in cited]
            if excerpts:
                out.answer += "\n(Bilim yozuvidan qisqartirilgan parcha ishlatildi.)"
                out.flags.append({"flag": "knowledge_excerpt", "blocks": excerpts})
            used = [b.block_id for b in self.ctx.blocks if b.block_id.startswith("k")]
            used = [b for b in used if b in out.citations]
            if used:  # ADR 0011 T5: say where the answer comes from, by code
                out.answer = (
                    f"{out.answer}\n(Eslatma: bu javob operatorlar tasdiqlagan bilimga "
                    f"({', '.join(used)}) asoslangan, jonli ma'lumotga emas.)"
                )
                out.flags.append({"flag": "knowledge_used", "blocks": used})
            if self.filter_notes:  # 11a-3 A1: the answer says which filter was used
                out.answer = f"{out.answer}\n(Eslatma: {'; '.join(self.filter_notes)}.)"
                out.flags.append({"flag": "unasked_filter_retry"})
        return out

    def _ground(
        self, tool: str, parsed: ToolArgs, known: list[str], *, inferred: bool
    ) -> tuple[ToolArgs, str, str]:
        """The call as wide as the question: (arguments, note for the audit, note for the model)."""
        parsed, note = host_scope(
            tool, parsed, known, self.question, first=not self.ctx.blocks, inferred=inferred
        )
        if (
            not known
            and getattr(parsed, "hostname", None) is not None
            and grounding.every_server(tool, self.question)
            and not grounding.ROLE_HOST.search(normalise(self.question))
        ):
            parsed, note = parsed.model_copy(update={"hostname": None}), "host_not_in_question"
        today = self.ctx.now.astimezone(UTC).date()
        wide, dropped = grounding.widen(tool, parsed, self.question, today)
        said = ", ".join(f"{k}={v}" for k, v in dropped.items())
        # Names only: the model repeated a dropped value ("critical", "resolved") in its answer.
        names = ", ".join(dropped)
        hint = f"\nEslatma: savolda yo'q filtr olib tashlandi ({names})." if dropped else ""
        notes = [note, f"not_in_question: {said}" if dropped else ""]
        hours = getattr(wide, "since_hours", None)
        if hours is not None and hours != getattr(parsed, "since_hours", None):
            notes.append(f"latest: since_hours={hours}")
            hint += f"\nEslatma: eng oxirgisini topish uchun {hours // 24} kun o'qildi."
        minutes = getattr(wide, "window_minutes", None)
        if minutes != getattr(parsed, "window_minutes", None):
            notes.append(f"now: window_minutes={minutes}")
        return wide, "; ".join(filter(None, notes)), hint

    def _server_missing(self, tool: str, known: list[str]) -> bool:
        """The first read would be about one server although the question names none of several."""
        first = not known and not self.ctx.blocks
        several = len(self.ctx.enums.hosts) > 1
        return first and several and grounding.server_missing(tool, self.question)

    def _short_final(self, tool: str) -> ShortFinal:
        listed = tool in grounding.DEFAULT_HOURS and grounding.asks_items(self.question)
        return "items" if listed else "answer"

    def _late_final(self) -> ShortFinal | None:
        """The final step to take now, None while there is time or nothing to answer from. A
        request for an action keeps its steps: a proposal is made by a tool call."""
        late = time.monotonic() - self.t0 >= FINISH_AT * self.s.assistant_timeout_seconds
        if not late or not self.ctx.blocks or self._is_action():
            return None
        asks_cause = any(word in normalise(self.question) for word in CAUSE_WORDS)
        return "explain" if asks_cause or self.skeleton else "answer"

    def _no_antecedent(self, question: str) -> bool:
        """No earlier server was found. "Shu serverda ..." always needs one. A leading pronoun
        needs one too, unless an earlier question was about something else it can point at."""
        kind = intent.bare_reference(question)
        earlier = any(self.intent.chat.domain.hit(q) for q, _ in self.ctx.history)
        return kind == "server" or (kind == "pronoun" and not earlier)

    def _remark(self) -> Outcome | None:
        """The model ended a personal remark without any tool: a fixed reply, not "no data"."""
        answer = None if self.ctx.blocks else self.intent.other_remark(self.question)
        if answer is None:
            return None
        self.metrics["chat_intent"] = "remark"
        return Outcome("ok", answer)

    async def _knowledge_only(self, enums: Any, *, fallback: bool = False) -> Outcome | None:
        """12b: a knowledge question is answered ONLY from approved notes. search_knowledge runs
        here, by code (the model cannot pick a status tool instead); nothing approved -> a fixed
        answer with insufficient_data, the model is not called; found -> one model step that may
        only answer from the k blocks and must cite one (grammar). `fallback`: the model already
        answered "no data" from the live tools; None = keep that answer (nothing found)."""
        n = len(self.steps) + 1
        args = SearchKnowledge(query=self.question[:200].ljust(3), k=3)
        rec = StepRecord(n, "search_knowledge", args.model_dump(mode="json"), "ok",
                         note="knowledge_fallback" if fallback else "knowledge_intent")  # fmt: skip
        self.steps.append(rec)
        flag: dict[str, Any] = {"flag": "knowledge_intent", "fallback": fallback}
        if not enums.knowledge:  # the feature is off: no approved note can be read
            rec.outcome = "off"
            return Outcome("ok", intent.NO_APPROVED, flags=[{**flag, "found": 0}],
                           insufficient_data=True)  # fmt: skip
        self.emit(Event("step", {"n": n, "tool": rec.tool, "label": STEP_LABELS[rec.tool],
                                 "args": rec.args, "duplicate": False, "auto": True}))  # fmt: skip
        try:
            result = await search_knowledge(self.ctx, args)
        except ToolRefused as e:
            rec.outcome, rec.note = "refused", f"{rec.note}; {e}"
            result = None
        except DBAPIError as e:
            rec.outcome, rec.note = "db_error", f"{rec.note}; {type(e).__name__}"
            result = None
        finally:  # like run_tool: no read transaction stays open while the model generates
            await self.ctx.conn.rollback()
        b = result.block if result else None
        if b is not None:
            rec.block_id, rec.tokens, rec.rows = (
                b.block_id,
                b.tokens,
                f"{b.rows_shown}/{b.rows_total}",
            )
        if b is None or b.rows_shown == 0:
            if fallback:
                return None
            return Outcome("ok", intent.NO_APPROVED, flags=[{**flag, "found": 0}],
                           insufficient_data=True)  # fmt: skip
        messages = [*self.messages, {"role": "user", "content": b.text},
                    {"role": "user", "content": KNOWLEDGE_ONLY.format(ids=b.block_id)}]  # fmt: skip
        end: StreamEnd | None = None
        stream, guard = AnswerStream(), CanaryGuard()
        max_tokens = self.s.assistant_answer_max_tokens
        schema = knowledge_schema([b.block_id])
        async for item in self.llm.chat_stream(messages, schema=schema, max_tokens=max_tokens):
            if isinstance(item, StreamEnd):
                end = item
                break
            piece = guard.feed(stream.feed(item), final=False)
            if piece:
                self._mark("ttft_s")
                self.emit(Event("token", {"text": piece, "provisional": True}))
        assert end is not None
        if stream.closed and (tail := guard.feed("", final=True)):
            self.emit(Event("token", {"text": tail, "provisional": True}))
        step = StepRecord(len(self.steps) + 1, "answer", {}, "final", llm=_timing(end))
        self.steps.append(step)
        try:
            obj = json.loads(end.text, strict=False)
            fargs = obj["args"]
        except (ValueError, KeyError, TypeError):
            step.outcome, step.note = "invalid", end.text[:200]
            bad = "Javob bera olmadim: model noto'g'ri formatdagi javob qaytardi."
            return Outcome("error", bad, flags=[{"flag": "invalid_step"}])
        out = self._final("answer", fargs)
        out.flags.append({**flag, "found": b.rows_shown})
        return out
