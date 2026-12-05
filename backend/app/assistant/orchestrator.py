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
import json
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy.exc import DBAPIError

from app.assistant import postcheck
from app.assistant.format import Block, truncation_note
from app.assistant.llm import LlmClient, LlmUnavailable, StreamEnd
from app.assistant.prompts import FINAL_TOOLS, PROMPT_CANARY, step_schema, system_prompt
from app.assistant.tools import (
    STEP_LABELS,
    CannotDo,
    ToolContext,
    ToolRefused,
    canonical_call,
    run_tool,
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
    evidence: list[str] = Field(max_length=3)


class FinalExplain(FinalAnswer):
    hypotheses: list[Hypothesis] = Field(max_length=3)
    missing_data: list[str] = Field(max_length=3)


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
        out.steps = self.steps
        out.blocks = list(self.ctx.blocks)
        self._mark("total_s")
        self.metrics["tool_calls"] = sum(1 for s in self.steps if s.outcome != "final")
        self.metrics["model_steps"] = len(self.steps)
        self.metrics["tool_tokens"] = sum(b.tokens for b in self.ctx.blocks)
        out.metrics = self.metrics
        return out

    async def _loop(self, question: str, now: datetime) -> Outcome:
        enums = self.ctx.enums
        messages = [
            {"role": "system", "content": system_prompt(self.s, enums)},
            {"role": "user", "content": f"Hozir (UTC): {now:%Y-%m-%d %H:%M:%S}\nSavol: {question}"},
        ]
        seen: dict[str, str] = {}  # canonical tool call -> block id (or outcome)
        tool_calls = 0
        allow_tools = True
        while True:
            n = len(self.steps) + 1
            if tool_calls >= self.s.assistant_max_steps:
                allow_tools = False
            schema = step_schema(enums, allow_tools=allow_tools)
            stream, guard = AnswerStream(), CanaryGuard()
            end: StreamEnd | None = None
            max_tokens = max(self.s.assistant_answer_max_tokens, self.s.assistant_step_max_tokens)
            async for item in self.llm.chat_stream(messages, schema=schema, max_tokens=max_tokens):
                if isinstance(item, StreamEnd):
                    end = item
                    break
                piece = guard.feed(stream.feed(item), final=False)
                if piece:
                    self._mark("ttft_s")
                    self.emit(Event("token", {"text": piece}))
            assert end is not None
            if stream.closed and (tail := guard.feed("", final=True)):
                self.emit(Event("token", {"text": tail}))
            try:
                obj = json.loads(end.text, strict=False)  # raw newlines in the answer are fine
                tool, args = obj["tool"], obj["args"]
            except (ValueError, KeyError, TypeError):
                self.steps.append(
                    StepRecord(n, "?", {}, "invalid", llm=_timing(end), note=end.text[:200])
                )
                return Outcome(
                    "error",
                    "Javob bera olmadim: model noto'g'ri formatdagi javob qaytardi.",
                    flags=[{"flag": "invalid_step"}],
                )
            if tool in FINAL_TOOLS:
                self.steps.append(StepRecord(n, tool, {}, "final", llm=_timing(end)))
                return self._final(tool, args)
            messages.append({"role": "assistant", "content": end.text})
            rec = StepRecord(
                n, tool, args if isinstance(args, dict) else {}, "ok", llm=_timing(end)
            )
            self.steps.append(rec)
            try:
                parsed = validate_args(tool, args, enums)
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
            rec.args = parsed.model_dump(exclude_none=True)
            if isinstance(parsed, CannotDo):
                rec.outcome = "final"
                checked = postcheck.check(parsed.reason, [], set(), [])
                return Outcome("refused", checked.answer, flags=checked.flags)
            self._mark("first_step_s")
            # "Same tool + same arguments": compared after validation (defaults filled in) and with
            # ids resolved, so a short ref and the full uuid of one incident are the same call.
            canonical = await canonical_call(self.ctx, tool, parsed)
            duplicate = canonical in seen
            label = "takroriy chaqiruv (bajarilmadi)" if duplicate else STEP_LABELS[tool]
            self.emit(Event("step", {"n": n, "tool": tool, "label": label, "args": rec.args,
                                     "duplicate": duplicate}))  # fmt: skip
            tool_calls += 1
            if duplicate:
                rec.outcome = "duplicate"
                messages.append(
                    {
                        "role": "user",
                        "content": f"Bu chaqiruv allaqachon bajarilgan "
                        f"({seen[canonical]}). Endi javob bering.",
                    }
                )
                allow_tools = False
                continue
            try:
                result = await run_tool(self.ctx, tool, parsed)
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
            messages.append({"role": "user", "content": b.text})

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
        texts = [b.text for b in self.ctx.blocks]
        checked_text = fa.answer
        extra = ""
        if isinstance(fa, FinalExplain):
            extra = " ".join([*(e for h in fa.hypotheses for e in h.evidence), *fa.missing_data])
        checked = postcheck.check(
            checked_text + (" " + extra if extra else ""), fa.citations, own_blocks, texts
        )
        answer = checked.answer if checked.rejected else fa.answer
        out = Outcome(
            "error" if checked.rejected else "ok",
            answer,
            checked.citations,
            checked.flags,
            fa.insufficient_data,
        )
        if isinstance(fa, FinalExplain) and not checked.rejected:
            out.hypotheses = [h.model_dump() for h in fa.hypotheses]
            out.missing_data = fa.missing_data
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
        return out
