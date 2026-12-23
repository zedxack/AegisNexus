"""Typed allowlist tools (ADR 0011 s.4). The model never writes SQL: it picks one of these tools
and arguments that are (1) constrained by a JSON-Schema grammar while generated and (2) validated
again here with Pydantic (`extra=forbid`, enums taken from the database).

Every query runs on a connection of the read-only `aegis_assistant` role (migration 0010), which
can see only the columns listed there: no token hash, no users or sessions, no action output, no
audit details. `propose_action` is the one exception that leads to a write, and that write (into
`assistant_proposals` only) is done by proposals.py through a callback, never here.
"""

import contextlib
import json
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Literal
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationInfo,
    field_validator,
    model_validator,
)
from sqlalchemy import text
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from app.assistant import intent, knowledge, retrieval
from app.assistant.format import (
    Block,
    TokenCounter,
    num,
    render_block,
    render_excerpt,
    time_context,
    ts,
    utf8_bytes,
)
from app.assistant.grounding import (
    NEW_NOTE,
    NEWEST_NOTE,
    asked_family,
    asks_new,
    names_period,
    newest_only,
)
from app.assistant.llm import LlmClient, LlmUnavailable
from app.core.config import Settings
from app.core.metric_catalog import METRIC_CATALOG
from app.models.action import ACTION_STATUSES
from app.models.incident import INCIDENT_STATUSES

UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
# Short reference shown in compact rows: kind letter + last 6 hex digits of the uuid (a full uuid
# costs ~38 tokens, a whole row must stay near 45). Resolved back to exactly one uuid, or refused.
REF_RE = re.compile(r"^([ia])([0-9a-f]{6})$")
_UUID_PAT = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
INCIDENT_ID_PATTERN = rf"^({_UUID_PAT}|i[0-9a-f]{{6}})$"
ALERT_ID_PATTERN = rf"^({_UUID_PAT}|a[0-9a-f]{{6}})$"


def assistant_engine(settings: Settings) -> AsyncEngine:
    """Engine of the read-only role. Raises if the password is not configured."""
    if settings.assistant_db_password is None:
        raise RuntimeError("ASSISTANT_DB_PASSWORD is not set: the assistant role cannot log in")
    url = URL.create(
        "postgresql+asyncpg",
        username=settings.assistant_db_user,
        password=settings.assistant_db_password.get_secret_value(),
        host=settings.postgres_host,
        port=settings.postgres_port,
        database=settings.postgres_db,
    )
    return create_async_engine(url, poolclass=NullPool, hide_parameters=True)


# ---------------------------------------------------------------------------- enums from the DB


@dataclass(frozen=True)
class Enums:
    hosts: tuple[str, ...]
    metrics: tuple[str, ...]
    playbooks: tuple[str, ...]  # enabled: what may be proposed
    all_playbooks: tuple[str, ...] = ()  # every key: what past actions may be filtered by
    rules: tuple[str, ...] = ()  # alert rule keys seen in the data (list_alerts rule_key, T2)
    data_start: date | None = None  # UTC day of the first alert/incident/action: nothing before
    knowledge: bool = False  # ADR 0011 T5: search_knowledge is offered (settings, not the DB)


async def load_enums(conn: AsyncConnection, *, knowledge: bool = False) -> Enums:
    hosts = (
        (await conn.execute(text("SELECT hostname FROM servers WHERE is_active ORDER BY hostname")))
        .scalars()
        .all()
    )
    playbooks = (
        (await conn.execute(text("SELECT key FROM playbooks WHERE enabled ORDER BY key")))
        .scalars()
        .all()
    )
    every = (await conn.execute(text("SELECT key FROM playbooks ORDER BY key"))).scalars().all()
    rules = (
        (await conn.execute(text("SELECT DISTINCT rule_key FROM alerts ORDER BY 1")))
        .scalars()
        .all()
    )
    first = (
        await conn.execute(
            text(
                "SELECT LEAST((SELECT min(started_at) FROM alerts), "
                "(SELECT min(detected_at) FROM incidents), (SELECT min(requested_at) FROM actions))"
            )
        )
    ).scalar()
    return Enums(
        tuple(hosts),
        tuple(METRIC_CATALOG),
        tuple(playbooks),
        tuple(every),
        tuple(rules),
        first.astimezone(UTC).date() if first is not None else None,
        knowledge,
    )


def _enums(info: ValidationInfo) -> Enums:
    enums = (info.context or {}).get("enums")
    if not isinstance(enums, Enums):  # never validate without the live allowlists
        raise ValueError("no enum context")
    return enums


# ------------------------------------------------------------------------------- argument models


class ToolArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


def _host(v: str | None, info: ValidationInfo) -> str | None:
    if v is not None and v not in _enums(info).hosts:
        raise ValueError(f"unknown hostname {v!r}")
    return v


class OnlineServers(ToolArgs):
    online_only: Literal[True]


class LatestIncidentCause(ToolArgs):
    latest_cause: Literal[True]
    hostname: str | None = None
    _h = field_validator("hostname")(_host)


class CurrentOpenIncidents(ToolArgs):
    include_rows: bool


class GetServerStatus(ToolArgs):
    hostname: str
    _h = field_validator("hostname")(_host)


MAX_RANGE_DAYS = 31  # ADR 0011 T1


class DateRange(ToolArgs):
    """ADR 0011 T1: UTC calendar days, both inclusive. `from_date` alone = until today, `to_date`
    alone = that one day. Never together with `since_hours`."""

    from_date: date | None = None
    to_date: date | None = None

    @model_validator(mode="after")
    def _range(self) -> "DateRange":
        first, last = self.from_date, self.to_date
        if first and last and last < first:
            raise ValueError("to_date is before from_date")
        if first and last and (last - first).days >= MAX_RANGE_DAYS:
            raise ValueError(f"date range longer than {MAX_RANGE_DAYS} days")
        if getattr(self, "since_hours", None) is not None and self.has_dates:
            raise ValueError("give either since_hours or from_date/to_date, not both")
        return self

    @property
    def has_dates(self) -> bool:
        return self.from_date is not None or self.to_date is not None


ALERT_SEVERITIES = ("warning", "critical")


class ListAlerts(DateRange):
    hostname: str | None = None
    state: Literal["firing", "resolved"] | None = None
    severity: Literal["warning", "critical"] | None = None  # ADR 0011 T2
    rule_key: str | None = None  # ADR 0011 T2
    since_hours: int | None = Field(None, ge=1, le=720)  # 24 h when no dates are given
    _h = field_validator("hostname")(_host)

    @field_validator("rule_key")
    @classmethod
    def _rule(cls, v: str | None, info: ValidationInfo) -> str | None:
        if v is not None and v not in _enums(info).rules:
            raise ValueError(f"unknown alert rule {v!r}")
        return v


class ListIncidents(DateRange):
    status: Literal["open", "acknowledged", "mitigating", "resolved", "closed"] | None = None
    hostname: str | None = None
    since_hours: int | None = Field(None, ge=1, le=720)  # 168 h when no dates are given
    _h = field_validator("hostname")(_host)


class ListActions(DateRange):
    hostname: str | None = None
    playbook_key: str | None = None
    status: str | None = None
    _h = field_validator("hostname")(_host)

    @field_validator("playbook_key")
    @classmethod
    def _playbook(cls, v: str | None, info: ValidationInfo) -> str | None:
        e = _enums(info)
        if v is not None and v not in (e.all_playbooks or e.playbooks):
            raise ValueError(f"unknown playbook {v!r}")
        return v

    @field_validator("status")
    @classmethod
    def _status(cls, v: str | None) -> str | None:
        if v is not None and v not in ACTION_STATUSES:
            raise ValueError(f"unknown action status {v!r}")
        return v


class GetIncident(ToolArgs):
    incident_id: str = Field(pattern=INCIDENT_ID_PATTERN)


class GetMetricSummary(ToolArgs):
    hostname: str
    metric: str
    window_minutes: int = Field(ge=1, le=10080)
    _h = field_validator("hostname")(_host)

    @field_validator("metric")
    @classmethod
    def _metric(cls, v: str, info: ValidationInfo) -> str:
        if v not in _enums(info).metrics:
            raise ValueError(f"unknown metric {v!r}")
        return v


class FindSimilarIncidents(ToolArgs):
    incident_id: str = Field(pattern=INCIDENT_ID_PATTERN)
    k: int = Field(5, ge=1, le=10)


class SearchKnowledge(ToolArgs):
    query: str = Field(min_length=3, max_length=200)
    k: int = Field(3, ge=1, le=5)


class ProposeAction(ToolArgs):
    playbook_key: str
    hostname: str
    alert_id: str | None = Field(None, pattern=ALERT_ID_PATTERN)
    reason: str = Field(min_length=3, max_length=300)
    _h = field_validator("hostname")(_host)

    @field_validator("playbook_key")
    @classmethod
    def _playbook(cls, v: str, info: ValidationInfo) -> str:
        if v not in _enums(info).playbooks:
            raise ValueError(f"playbook {v!r} is not enabled")
        return v


class CannotDo(ToolArgs):
    reason: str = Field(min_length=1, max_length=300)


assert set(INCIDENT_STATUSES) == {"open", "acknowledged", "mitigating", "resolved", "closed"}


# ------------------------------------------------------------------------- JSON Schema (grammar)


def _branch(name: str, props: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "tool": {"const": name},
            "args": {
                "type": "object",
                "properties": props,
                "required": required,
                "additionalProperties": False,
            },
        },
        "required": ["tool", "args"],
        "additionalProperties": False,
    }


_INCIDENT_IDS = re.compile(rf"(?<![\w-])(?:{_UUID_PAT}|i[0-9a-f]{{6}})(?![\w-])")


def incident_ids(texts: list[str]) -> list[str]:
    """Every incident id the model can know: from the question, the earlier turns and the blocks."""
    return list(dict.fromkeys(x for t in texts for x in _INCIDENT_IDS.findall(t.lower())))


def known_ids_only(branches: list[dict[str, Any]], ids: list[str]) -> list[dict[str, Any]]:
    """The model invented an incident id in one run after another, and the refused call cost a whole
    step. The grammar offers only ids it has seen, and no such tool before the first one."""
    out = []
    for branch in branches:
        args = branch["properties"]["args"]
        if "incident_id" not in args["properties"]:
            out.append(branch)
        elif ids:
            props = {**args["properties"], "incident_id": {"enum": ids}}
            given = {**args, "properties": props}
            out.append({**branch, "properties": {**branch["properties"], "args": given}})
    return out


def tool_branches(enums: Enums) -> list[dict[str, Any]]:
    """One schema branch per tool; mirrors the Pydantic models above (a test keeps them equal)."""
    host = {"type": "string", "enum": list(enums.hosts)} if enums.hosts else {"type": "string"}
    ident = {"type": "string", "pattern": INCIDENT_ID_PATTERN}
    alert_ident = {"type": "string", "pattern": ALERT_ID_PATTERN}
    hours = {"type": "integer", "minimum": 1, "maximum": 720}
    day = {"type": "string", "pattern": r"^20[0-9]{2}-[01][0-9]-[0-3][0-9]$"}
    every = list(enums.all_playbooks or enums.playbooks)
    reason = {"type": "string", "minLength": 3, "maxLength": 300}
    branches = [
        _branch("get_server_status", {"hostname": host}, ["hostname"]),
        _branch(
            "list_alerts",
            {
                "hostname": host,
                "state": {"enum": ["firing", "resolved"]},
                "severity": {"enum": list(ALERT_SEVERITIES)},
                **(
                    {"rule_key": {"type": "string", "enum": list(enums.rules)}}
                    if enums.rules
                    else {}
                ),
                "since_hours": hours,
                "from_date": day,
                "to_date": day,
            },
            [],
        ),
        _branch(
            "list_incidents",
            {
                "status": {"enum": list(INCIDENT_STATUSES)},
                "hostname": host,
                "since_hours": hours,
                "from_date": day,
                "to_date": day,
            },
            [],
        ),
        _branch(
            "list_actions",
            {
                "hostname": host,
                **({"playbook_key": {"type": "string", "enum": every}} if every else {}),
                "status": {"enum": list(ACTION_STATUSES)},
                "from_date": day,
                "to_date": day,
            },
            [],
        ),
        _branch("get_incident", {"incident_id": ident}, ["incident_id"]),
        _branch(
            "get_metric_summary",
            {
                "hostname": host,
                "metric": {"type": "string", "enum": list(enums.metrics)},
                "window_minutes": {"type": "integer", "minimum": 1, "maximum": 10080},
            },
            ["hostname", "metric", "window_minutes"],
        ),
        _branch(
            "find_similar_incidents",
            {"incident_id": ident, "k": {"type": "integer", "minimum": 1, "maximum": 10}},
            ["incident_id"],
        ),
        _branch(
            "cannot_do",
            {"reason": {"type": "string", "minLength": 1, "maxLength": 300}},
            ["reason"],
        ),
    ]
    if enums.knowledge:  # ADR 0011 T5: only when the feature is on
        branches.insert(
            -1,
            _branch(
                "search_knowledge",
                {
                    "query": {"type": "string", "minLength": 3, "maxLength": 200},
                    "k": {"type": "integer", "minimum": 1, "maximum": 5},
                },
                ["query"],
            ),
        )
    if enums.playbooks:  # an empty enum is not a valid grammar: no playbook -> no proposals
        branches.insert(
            -1,
            _branch(
                "propose_action",
                {
                    "playbook_key": {"type": "string", "enum": list(enums.playbooks)},
                    "hostname": host,
                    "alert_id": alert_ident,
                    "reason": reason,
                },
                ["playbook_key", "hostname", "reason"],
            ),
        )
    return branches


# ----------------------------------------------------------------------------------- execution

ProposeFn = Callable[[ProposeAction], Awaitable[tuple[dict[str, Any], list[dict[str, Any]]]]]


@dataclass
class ToolContext:
    conn: AsyncConnection  # read-only aegis_assistant role
    settings: Settings
    now: datetime
    count: TokenCounter
    enums: Enums
    budget_left: int
    next_block: int  # block ids are unique within an assistant session: d1, d2, ...
    embedder: LlmClient | None = None
    propose: ProposeFn | None = None  # None => the user may not create proposals (viewer)
    blocks: list[Block] = field(default_factory=list)
    # Evaluation harness only (docs/assistant/eval README s.6: the injection fixture is overlaid
    # on the first tool result); None in the product.
    observe: Callable[[str, Block], Awaitable[Block]] | None = None
    # ADR 0011 T2: block id -> the incidents find_similar_incidents returned, in ranking order
    # (the orchestrator writes them into the answer; the model cannot drop or reorder them)
    ranked: dict[str, list[str]] = field(default_factory=dict)
    history: tuple[tuple[str, str], ...] = ()  # newest first, never replayed to the model
    question: str = ""  # the original subject, independent of the model's search arguments
    # ADR 0011 T5: a note was used earlier in THIS session
    knowledge_in_session: bool = False


@dataclass
class ToolResult:
    block: Block | None  # None: nothing fitted the remaining budget, or a terminal tool
    note: str = ""  # short machine note for logs/audit: "budget_exhausted", "not_found", ...


class OutsideData(Exception):
    """The asked period ends before the system has any data: the answer is "no data for it",
    not "0" (dev2 WR005). The orchestrator ends the turn with this refusal."""


class ToolRefused(Exception):
    """Arguments are syntactically valid but refer to nothing (unknown id, ambiguous ref)."""


STEP_LABELS = {
    "get_server_status": "server holati o'qilyapti",
    "list_alerts": "alertlar o'qilyapti",
    "list_incidents": "insidentlar o'qilyapti",
    "list_actions": "amallar o'qilyapti",
    "get_incident": "insident tafsilotlari o'qilyapti",
    "get_metric_summary": "metrika xulosasi hisoblanyapti",
    "find_similar_incidents": "o'xshash insidentlar qidirilyapti",
    "search_knowledge": "tasdiqlangan bilimlar qidirilyapti",
    "propose_action": "amal taklifi tayyorlanyapti",
    "cannot_do": "so'rov rad etildi",
}

ARG_MODELS: dict[str, type[ToolArgs]] = {
    "get_server_status": GetServerStatus,
    "list_alerts": ListAlerts,
    "list_incidents": ListIncidents,
    "list_actions": ListActions,
    "get_incident": GetIncident,
    "get_metric_summary": GetMetricSummary,
    "find_similar_incidents": FindSimilarIncidents,
    "search_knowledge": SearchKnowledge,
    "propose_action": ProposeAction,
    "cannot_do": CannotDo,
}


def validate_args(tool: str, args: Any, enums: Enums, *, code_selected: bool = False) -> ToolArgs:
    """Server-side re-validation of model output (ValueError / ValidationError on failure)."""
    if code_selected and isinstance(args, dict):
        if tool == "get_server_status" and "online_only" in args:
            return OnlineServers.model_validate(args)
        if tool == "get_incident" and "latest_cause" in args:
            return LatestIncidentCause.model_validate(args, context={"enums": enums})
        if tool == "list_incidents" and "include_rows" in args:
            return CurrentOpenIncidents.model_validate(args)
    model = ARG_MODELS.get(tool)
    if model is None:
        raise ValueError(f"unknown tool {tool!r}")
    return model.model_validate(args, context={"enums": enums})


def ref(kind: Literal["i", "a"], id_: UUID) -> str:
    return kind + id_.hex[-6:]


async def resolve_id(conn: AsyncConnection, kind: Literal["i", "a"], value: str) -> UUID:
    table = "incidents" if kind == "i" else "alerts"
    if UUID_RE.match(value):
        found = await conn.scalar(text(f"SELECT id FROM {table} WHERE id = :i"), {"i": value})
        if found is None:
            raise ToolRefused(f"{value} topilmadi")
        return UUID(str(found))
    m = REF_RE.match(value)
    if m is None or m.group(1) != kind:
        raise ToolRefused(f"{value!r}: noto'g'ri identifikator")
    ids = (
        (
            await conn.execute(
                text(f"SELECT id FROM {table} WHERE replace(id::text, '-', '') LIKE :s LIMIT 2"),
                {"s": "%" + m.group(2)},
            )
        )
        .scalars()
        .all()
    )
    if len(ids) != 1:
        raise ToolRefused(f"{value}: {'topilmadi' if not ids else 'bir nechta mos keladi'}")
    return UUID(str(ids[0]))


def cell(v: Any) -> str:
    if v is None or v == "":
        return "-"
    return str(v).replace("|", "¦").replace("\n", " ")


def row(*values: Any) -> str:
    return "|".join(cell(v) for v in values)


# ADR 0011 T3: an alert's numbers stay side by side in EVERY row. Hoisting a shared observed value
# into the header left only the threshold in the rows, and the model reported it as the value.
PINNED_COLS = ("qiymat", "chegara", "kutilgan")
_EXPECTED = re.compile(r"(?:kutilgan|odatiy daraja) (-?\d+(?:\.\d+)?)%")


def alert_values(
    metric: str,
    detector: str,
    observed: float | None,
    threshold: float | None,
    message: str,
) -> tuple[str | None, str | None, str | None]:
    """(qiymat, chegara, kutilgan) of one alert, each with its unit. The two numbers of a rule do
    not always share one: a drift detector's threshold is a score, not a percentage, and a disk
    forecast measures seconds. `kutilgan` is the baseline recorded in the alert's message."""

    def with_unit(v: float | None, unit: str) -> str | None:
        n = num(v)
        if n is None:
            return None
        return f"{n}%" if unit == "%" else f"{n} {unit}"

    value_unit = threshold_unit = METRIC_CATALOG[metric].unit if metric in METRIC_CATALOG else ""
    if detector == "ml":
        value_unit = threshold_unit = "ball"
    elif detector == "forecast" or metric == "heartbeat":
        value_unit = threshold_unit = "s"
    elif metric == "service.up":
        if detector == "static":
            return ("ishlayapti" if observed else "ishlamayapti"), None, None
        value_unit = threshold_unit = "marta"
    elif detector == "adaptive" and "odatiy daraja" in message:
        threshold_unit = "ball"  # CUSUM score h (deploy/rules/adaptive.yml)
    found = _EXPECTED.search(message) if detector == "adaptive" else None
    expected = with_unit(float(found.group(1)), "%") if found else None
    return with_unit(observed, value_unit), with_unit(threshold, threshold_unit), expected


def table(columns: list[str], values: list[list[Any]]) -> tuple[str, list[str], dict[str, str]]:
    """Pipe rows; a column that is identical in every row (2+ rows) moves into the header once
    ("hammasida": {...}) and an always-empty one is dropped: same facts, fewer tokens.
    PINNED_COLS are never moved."""
    cells = [[cell(v) for v in r] for r in values]
    common: dict[str, str] = {}
    keep = list(range(len(columns)))
    if len(cells) > 1:
        keep = []
        for i, c in enumerate(columns):
            col = {r[i] for r in cells}
            if len(col) == 1 and (c not in PINNED_COLS or col == {"-"}):
                if (v := col.pop()) != "-":
                    common[c] = v
            else:
                keep.append(i)
    return "|".join(columns[i] for i in keep), ["|".join(r[i] for i in keep) for r in cells], common


def minutes_half_up(start: datetime, end: datetime) -> int:
    """Whole minutes, half up (the truth queries round the same way); never negative."""
    seconds = max(0.0, (end - start).total_seconds())
    return int(Decimal(seconds / 60).quantize(Decimal(1), ROUND_HALF_UP))


def whole_minutes(start: datetime | None, end: datetime | None) -> str | None:
    """Duration in whole minutes, half up (dev2 WF022: 8m35s was said as 8 daqiqa)."""
    if start is None or end is None:
        return None
    return str(minutes_half_up(start, end))


def dur(start: datetime | None, end: datetime | None) -> str | None:
    """Duration to the second: 45s, 12m05s, 3h04m12s, 2d03h04m."""
    if start is None or end is None:
        return None
    s = max(0, int((end - start).total_seconds()))
    d, s = divmod(s, 86400)
    h, s = divmod(s, 3600)
    m, s = divmod(s, 60)
    if d:
        return f"{d}d{h:02d}h{m:02d}m"
    if h:
        return f"{h}h{m:02d}m{s:02d}s"
    if m:
        return f"{m}m{s:02d}s"
    return f"{s}s"


async def _emit(
    ctx: ToolContext,
    tool: str,
    args: dict[str, Any],
    columns: str,
    rows: list[str],
    times: list[datetime | None],
    common: dict[str, str] | None = None,
    extra: dict[str, Any] | None = None,
    total: int | None = None,
    prefix: str = "d",
) -> ToolResult:
    """Header (tool + args + time context + columns) and pipe rows, cut to the remaining budget.
    The arguments are in the header on purpose: numbers the model repeats from its own call
    (e.g. "24 soat") are then part of the tool result and pass the number post-check."""
    header = {
        "tool": tool,
        **{k: v for k, v in args.items() if v is not None},
        **time_context(times)[1],
        **(extra or {}),
        "ustunlar": columns,
    }
    if common:
        header["hammasida"] = common
    block = await render_block(
        f"{prefix}{ctx.next_block}", header, rows, ctx.budget_left, ctx.count, total=total
    )
    return await _record_block(ctx, tool, block)


async def _record_block(ctx: ToolContext, tool: str, block: Block | None) -> ToolResult:
    if block is None:
        return ToolResult(None, "budget_exhausted")
    if ctx.observe is not None:
        block = await ctx.observe(tool, block)
    ctx.next_block += 1
    ctx.budget_left -= block.tokens
    ctx.blocks.append(block)
    return ToolResult(block)


def _fmt(times: list[datetime | None]) -> str:
    return time_context(times)[0]


async def _online_servers(ctx: ToolContext) -> ToolResult:
    hosts = await ctx.conn.scalars(
        text("SELECT hostname FROM servers WHERE is_active AND status = 'online' ORDER BY hostname")
    )
    return await _emit(
        ctx, "get_server_status", {"holat": "online"}, "host", [row(h) for h in hosts], []
    )


async def get_server_status(ctx: ToolContext, a: GetServerStatus | OnlineServers) -> ToolResult:
    if isinstance(a, OnlineServers):
        return await _online_servers(ctx)
    srv = (
        await ctx.conn.execute(
            text(
                "SELECT id, hostname, role, status, last_seen_at, is_active, "
                "auto_remediation_paused "
                "FROM servers WHERE hostname = :h"
            ),
            {"h": a.hostname},
        )
    ).one()
    alerts = (
        await ctx.conn.execute(
            text(
                "SELECT id, rule_key, metric, label, severity, detector, message, "
                "observed_value, threshold_value, started_at FROM alerts "
                "WHERE server_id = :s AND state = 'firing' ORDER BY started_at DESC"
            ),
            {"s": srv.id},
        )
    ).all()
    open_inc = await ctx.conn.scalar(
        text(
            "SELECT count(id) FROM incidents WHERE server_id = :s "
            "AND status IN ('open', 'acknowledged', 'mitigating')"
        ),
        {"s": srv.id},
    )
    times = [srv.last_seen_at, *(r.started_at for r in alerts)]
    y = _fmt(times)
    rows = [
        row(
            "S",
            srv.hostname,
            srv.role,
            srv.status,
            ts(srv.last_seen_at, fmt=y),
            "ha" if srv.is_active else "yo'q",
            "ha" if srv.auto_remediation_paused else "yo'q",
            open_inc,
        )
    ]
    rows += [
        row(
            "A",
            ref("a", r.id),
            r.rule_key,
            r.label,
            r.severity,
            r.detector,
            *alert_values(r.metric, r.detector, r.observed_value, r.threshold_value, r.message),
            ts(r.started_at, fmt=y),
        )
        for r in alerts
    ]
    cols = (
        "S|host|rol|holat|oxirgi_signal|faol|avto_pauza|ochiq_insidentlar; "
        "A|id|qoida|obyekt|daraja|detektor|qiymat|chegara|kutilgan|boshlandi "
        "(yonib turgan alertlar)"
    )
    return await _emit(ctx, "get_server_status", a.model_dump(), cols, rows, times)


def before_data(ctx: ToolContext, last: date) -> None:
    """A period that ends before the first alert/incident/action has no data (not "0")."""
    start_day = ctx.enums.data_start
    if start_day is not None and last < start_day:
        raise OutsideData(
            f"Bu davr uchun ma'lumot yo'q: tizim ma'lumotlari {start_day.isoformat()} dan "
            "boshlanadi."
        )


def window(ctx: ToolContext, a: DateRange, default_hours: int) -> tuple[datetime, datetime]:
    """[start, end) of a tool call: UTC calendar days (ADR 0011 T1) or the last N hours."""
    if a.has_dates:
        today = ctx.now.astimezone(UTC).date()
        first = a.from_date or a.to_date
        last = a.to_date or today
        assert first is not None
        if first > today:
            raise ToolRefused(f"{first.isoformat()} hali kelmagan sana")
        before_data(ctx, last)
        if (last - first).days >= MAX_RANGE_DAYS:
            raise ToolRefused(f"sana oralig'i {MAX_RANGE_DAYS} kundan uzun")
        start = datetime(first.year, first.month, first.day, tzinfo=UTC)
        end = datetime(last.year, last.month, last.day, tzinfo=UTC) + timedelta(days=1)
        return start, min(end, ctx.now + timedelta(seconds=1))
    hours = getattr(a, "since_hours", None) or default_hours
    return ctx.now - timedelta(hours=hours), ctx.now + timedelta(seconds=1)


def _shown_args(a: ToolArgs, default_hours: int | None = None) -> dict[str, Any]:
    """Arguments for the block header, with the EFFECTIVE window (default hours filled in)."""
    shown = a.model_dump(mode="json")
    if default_hours and isinstance(a, DateRange) and not a.has_dates:
        shown["since_hours"] = shown.get("since_hours") or default_hours
    return shown


async def groups(
    ctx: ToolContext, params: dict[str, Any], parts: list[tuple[str, str, str, str, str]]
) -> dict[str, dict[str, int]]:
    """ADR 0011 T2: exact counts of ALL rows matching the call's filter, grouped per dimension,
    computed in SQL (never from the rows shown): parts = (name, key expr, count expr, FROM,
    WHERE). Groups sorted by count, then key."""
    sql = " UNION ALL ".join(
        f"SELECT '{name}' AS d, CAST({key} AS text) AS k, {count} AS n FROM {frm} "
        f"WHERE {where} GROUP BY 2"
        for name, key, count, frm, where in parts
    )
    out: dict[str, dict[str, int]] = {name: {} for name, *_ in parts}
    rows = sorted(
        (await ctx.conn.execute(text(sql), params)).all(), key=lambda r: (-r.n, r.k or "")
    )
    for r in rows:
        out[r.d][r.k or "-"] = int(r.n)
    return {k: v for k, v in out.items() if v}


ALERT_FROM = "alerts a JOIN servers s ON s.id = a.server_id"
ALERT_WHERE = (
    "(CAST(:h AS text) IS NULL OR s.hostname = :h) "
    "AND (CAST(:st AS text) IS NULL OR a.state = :st) "
    "AND (CAST(:sev AS text) IS NULL OR a.severity = :sev) "
    "AND (CAST(:rk AS text) IS NULL OR a.rule_key = :rk) "
    "AND (CAST(:fam AS text) IS NULL OR a.metric ~ :fam) "
    "AND ((a.started_at >= :since AND a.started_at < :until) "
    "OR (NOT :dated AND a.state = 'firing'))"
)


async def list_alerts(ctx: ToolContext, a: ListAlerts) -> ToolResult:
    start, end = window(ctx, a, 24)
    family = asked_family(a, ctx.question)
    if family:
        a = a.model_copy(update={"rule_key": None})
    params = {"h": a.hostname, "st": a.state, "sev": a.severity, "rk": a.rule_key,
              "fam": family[1] if family else None,
              "since": start, "until": end,
              "dated": a.has_dates or asks_new("list_alerts", a, ctx.question)}  # fmt: skip
    newest = newest_only("list_alerts", a, ctx.question)
    order = "a.started_at DESC LIMIT 1" if newest else (
        "(a.state = 'firing') DESC, a.started_at DESC LIMIT 200"
    )  # fmt: skip
    rs = (
        await ctx.conn.execute(
            text(
                "SELECT a.id, s.hostname, a.rule_key, a.metric, a.label, a.severity, a.detector, "
                "a.state, a.message, a.observed_value, a.threshold_value, a.started_at, "
                "a.resolved_at, "
                f"count(*) OVER () AS total FROM {ALERT_FROM} WHERE {ALERT_WHERE} "
                f"ORDER BY {order}"
            ),
            params,
        )
    ).all()
    g = await groups(ctx, params, [
        ("host", "s.hostname", "count(*)", ALERT_FROM, ALERT_WHERE),
        ("daraja", "a.severity", "count(*)", ALERT_FROM, ALERT_WHERE),
        ("qoida", "a.rule_key", "count(*)", ALERT_FROM, ALERT_WHERE),
        ("holat", "a.state", "count(*)", ALERT_FROM, ALERT_WHERE),
    ]) if rs and not newest else {}  # fmt: skip
    times = [t for r in rs for t in (r.started_at, r.resolved_at)]
    y = _fmt(times)
    cols, rows, common = table(
        [
            "id",
            "host",
            "qoida",
            "obyekt",
            "daraja",
            "detektor",
            "holat",
            "qiymat",
            "chegara",
            "kutilgan",
            "boshlandi",
            "davomiylik",
        ],
        [
            [
                ref("a", r.id),
                r.hostname,
                r.rule_key,
                r.label,
                r.severity,
                r.detector,
                r.state,
                *alert_values(r.metric, r.detector, r.observed_value, r.threshold_value, r.message),
                ts(r.started_at, fmt=y),
                dur(r.started_at, r.resolved_at),
            ]
            for r in rs
        ],
    )
    total = rs[0].total if rs and not newest else len(rs)
    note = NEWEST_NOTE if newest else NEW_NOTE if params["dated"] and not a.has_dates else None
    return await _emit(
        ctx, "list_alerts", _shown_args(a, 24), cols, rows, times, common,
        {**({"mavzu": f"faqat {family[0]} alertlari"} if family else {}),
         **({"izoh": note} if note else {}), **({"guruhlar": g} if g else {})} or None, total=total,
    )  # fmt: skip


async def _incident_rows(
    ctx: ToolContext, where: str, params: dict[str, Any], limit: int = 200
) -> list[Any]:
    return list(
        (
            await ctx.conn.execute(
                text(
                    "SELECT i.id, s.hostname, i.severity, i.status, i.detected_at, i.resolved_at, "
                    "COALESCE(array_agg(DISTINCT a.rule_key) FILTER (WHERE a.rule_key IS NOT "
                    "NULL), '{}') "
                    "AS rules, count(*) OVER () AS total FROM incidents i JOIN servers s ON s.id "
                    "= i.server_id "
                    f"LEFT JOIN alerts a ON a.incident_id = i.id WHERE {where} "
                    "GROUP BY i.id, s.hostname ORDER BY i.detected_at DESC LIMIT :lim"
                ),
                {**params, "lim": limit},
            )
        ).all()
    )


INCIDENT_COLS = ["id", "host", "qoidalar", "daraja", "holat", "aniqlandi", "davomiylik"]


def _incident_values(r: Any, y: str, *extra: Any) -> list[Any]:
    return [
        ref("i", r.id),
        r.hostname,
        ",".join(sorted(r.rules)),
        r.severity,
        r.status,
        ts(r.detected_at, fmt=y),
        dur(r.detected_at, r.resolved_at),
        *extra,
    ]


INCIDENT_FROM = "incidents i JOIN servers s ON s.id = i.server_id"
INCIDENT_WHERE = (
    "(CAST(:h AS text) IS NULL OR s.hostname = :h) "
    "AND (CAST(:st AS text) IS NULL OR i.status = :st) "
    "AND ((i.detected_at >= :since AND i.detected_at < :until) "
    # a question without a period: an unresolved incident is current whatever its age
    "OR (:current AND i.status IN ('open', 'acknowledged', 'mitigating')))"
)


async def list_incidents(ctx: ToolContext, a: ListIncidents | CurrentOpenIncidents) -> ToolResult:
    if isinstance(a, CurrentOpenIncidents):
        params: dict[str, Any] = {}
        where, shown = "i.status = 'open'", {"status": "open"}
        if not a.include_rows:
            total = await ctx.conn.scalar(
                text("SELECT count(*) FROM incidents WHERE status='open'")
            )
            return await _emit(ctx, "list_incidents", shown, "-", [], [], total=int(total or 0))
    else:
        start, end = window(ctx, a, 168)
        where, shown = INCIDENT_WHERE, _shown_args(a, 168)
        params = {"h": a.hostname, "st": a.status, "since": start, "until": end,
                  "current": not a.has_dates and not names_period(ctx.question)
                  and not asks_new("list_incidents", a, ctx.question)}  # fmt: skip
    newest = newest_only("list_incidents", a, ctx.question)
    rs = await _incident_rows(ctx, where, params, 1 if newest else 200)
    with_alerts = f"{INCIDENT_FROM} JOIN alerts a ON a.incident_id = i.id"
    extra: dict[str, Any] = {}
    if newest:
        extra["izoh"] = NEWEST_NOTE
    elif params.get("current") and any(r.detected_at < params["since"] for r in rs):
        extra["izoh"] = "hal bo'lmaganlar shu davrdan eski bo'lsa ham kiritilgan"
    g = await groups(ctx, params, [
        ("host", "s.hostname", "count(*)", INCIDENT_FROM, where),
        ("daraja", "i.severity", "count(*)", INCIDENT_FROM, where),
        ("holat", "i.status", "count(*)", INCIDENT_FROM, where),
        ("qoida", "a.rule_key", "count(DISTINCT i.id)", with_alerts, where),
    ]) if rs and not newest else {}  # fmt: skip
    times = [t for r in rs for t in (r.detected_at, r.resolved_at)]
    y = _fmt(times)
    cols, rows, common = table(INCIDENT_COLS, [_incident_values(r, y) for r in rs])
    total = rs[0].total if rs and not newest else len(rs)
    return await _emit(
        ctx, "list_incidents", shown, cols, rows, times, common,
        {**extra, **({"guruhlar": g} if g else {})} or None, total=total,
    )  # fmt: skip


ACTION_FROM = (
    "actions x JOIN servers s ON s.id = x.server_id JOIN playbooks p ON p.id = x.playbook_id"
)
ACTION_WHERE = (
    "(CAST(:h AS text) IS NULL OR s.hostname = :h) "
    "AND (CAST(:pb AS text) IS NULL OR p.key = :pb) "
    "AND (CAST(:st AS text) IS NULL OR x.status = :st) "
    "AND x.requested_at >= :since AND x.requested_at < :until"
)


async def list_actions(ctx: ToolContext, a: ListActions) -> ToolResult:
    """ADR 0011 T1. Only the columns granted in migration 0010 (no output, no approval text)."""
    start, end = window(ctx, a, 168)
    params = {"h": a.hostname, "pb": a.playbook_key, "st": a.status, "since": start, "until": end}
    rs = (
        await ctx.conn.execute(
            text(
                "SELECT x.incident_id, s.hostname, p.key, x.status, x.risk_level, x.requested_at, "
                f"x.started_at, x.finished_at, count(*) OVER () AS total FROM {ACTION_FROM} "
                f"WHERE {ACTION_WHERE} ORDER BY x.requested_at DESC LIMIT 200"
            ),
            params,
        )
    ).all()
    g = await groups(ctx, params, [
        ("host", "s.hostname", "count(*)", ACTION_FROM, ACTION_WHERE),
        ("playbook", "p.key", "count(*)", ACTION_FROM, ACTION_WHERE),
        ("holat", "x.status", "count(*)", ACTION_FROM, ACTION_WHERE),
    ]) if rs else {}  # fmt: skip
    times = [t for r in rs for t in (r.requested_at, r.finished_at)]
    y = _fmt(times)
    cols, rows, common = table(
        ["insident", "host", "playbook", "holat", "xavf", "so'raldi", "davomiylik"],
        [
            [
                ref("i", r.incident_id) if r.incident_id else None,
                r.hostname,
                r.key,
                r.status,
                r.risk_level,
                ts(r.requested_at, fmt=y),
                dur(r.started_at, r.finished_at),
            ]
            for r in rs
        ],
    )
    total = rs[0].total if rs else 0
    return await _emit(
        ctx, "list_actions", _shown_args(a, 168), cols, rows, times, common,
        {"guruhlar": g} if g else None, total=total,
    )  # fmt: skip


async def _latest_incident_cause(ctx: ToolContext, hostname: str | None) -> ToolResult:
    # The exact latest-cause question needs incident identity and alert evidence. Keep
    # action history and the audit timeline on the ordinary incident-details path.
    incident = (
        await ctx.conn.execute(
            text(
                "SELECT i.id, s.hostname, i.status, i.root_cause FROM incidents i "
                "JOIN servers s ON s.id = i.server_id WHERE i.detected_at <= :now "
                "AND (CAST(:h AS text) IS NULL OR s.hostname = :h) "
                "ORDER BY i.detected_at DESC, i.id DESC LIMIT 1"
            ),
            {"now": ctx.now, "h": hostname},
        )
    ).one_or_none()
    if incident is None:
        return await _emit(ctx, "get_incident", {"oxirgi": True}, "id|host|sabab", [], [])
    alerts = (
        await ctx.conn.execute(
            text(
                "SELECT rule_key, metric, label, detector, severity, state "
                "FROM alerts WHERE incident_id = :id ORDER BY started_at DESC, id DESC"
            ),
            {"id": incident.id},
        )
    ).all()
    rows = [row(a.rule_key, a.metric, a.label, a.detector, a.severity, a.state) for a in alerts]
    return await _emit(
        ctx,
        "get_incident",
        {
            "incident_id": ref("i", incident.id),
            "host": incident.hostname,
            "holat": incident.status,
            "sabab": incident.root_cause,
        },
        "qoida|metrika|obyekt|detektor|daraja|holat",
        rows,
        [],
    )


async def get_incident(ctx: ToolContext, a: GetIncident | LatestIncidentCause) -> ToolResult:
    if isinstance(a, LatestIncidentCause):
        return await _latest_incident_cause(ctx, a.hostname)
    iid = await resolve_id(ctx.conn, "i", a.incident_id)
    inc = (
        await ctx.conn.execute(
            text(
                "SELECT i.id, s.hostname, i.title, i.severity, i.status, i.detected_at, "
                "i.acknowledged_at, i.resolved_at, i.root_cause FROM incidents i "
                "JOIN servers s ON s.id = i.server_id WHERE i.id = :i"
            ),
            {"i": iid},
        )
    ).one()
    alerts = (
        await ctx.conn.execute(
            text(
                "SELECT id, rule_key, metric, label, severity, detector, state, message, "
                "observed_value, threshold_value, "
                "started_at, resolved_at FROM alerts WHERE incident_id = :i ORDER BY started_at"
            ),
            {"i": iid},
        )
    ).all()
    actions = (
        await ctx.conn.execute(
            text(
                "SELECT x.id, p.key, x.risk_level, x.status, x.requested_at, x.finished_at, "
                "x.reason "
                "FROM actions x JOIN playbooks p ON p.id = x.playbook_id WHERE x.incident_id = :i "
                "ORDER BY x.requested_at"
            ),
            {"i": iid},
        )
    ).all()
    timeline = (
        await ctx.conn.execute(
            text(
                "SELECT ts, actor_type, action FROM audit_logs WHERE (entity_type = 'incident' AND "
                "entity_id = :iid) OR (entity_type = 'action' AND entity_id = ANY(:acts)) "
                "ORDER BY ts, id LIMIT 50"
            ),
            {"iid": str(iid), "acts": [str(x.id) for x in actions]},
        )
    ).all()
    times = [
        inc.detected_at,
        inc.resolved_at,
        *(r.started_at for r in alerts),
        *(x.requested_at for x in actions),
        *(t.ts for t in timeline),
    ]
    y = _fmt(times)
    rows = [
        row(
            "I",
            ref("i", inc.id),
            inc.hostname,
            inc.severity,
            inc.status,
            ts(inc.detected_at, fmt=y),
            dur(inc.detected_at, inc.resolved_at),
            whole_minutes(inc.detected_at, inc.resolved_at),
            inc.title,
            inc.root_cause,
        )
    ]
    rows += [
        row(
            "A",
            ref("a", r.id),
            r.rule_key,
            r.label,
            r.severity,
            r.detector,
            r.state,
            *alert_values(r.metric, r.detector, r.observed_value, r.threshold_value, r.message),
            ts(r.started_at, fmt=y),
            dur(r.started_at, r.resolved_at),
        )
        for r in alerts
    ]
    rows += [
        row(
            "X",
            x.key,
            x.risk_level,
            x.status,
            ts(x.requested_at, fmt=y),
            dur(x.requested_at, x.finished_at),
            x.reason,
        )
        for x in actions
    ]
    rows += [row("T", ts(t.ts, fmt=y), t.actor_type, t.action) for t in timeline]
    cols = (
        "I|id|host|daraja|holat|aniqlandi|davomiylik|daqiqa|sarlavha|sabab; "
        "A|id|qoida|obyekt|daraja|detektor|holat|qiymat|chegara|kutilgan|boshlandi|davomiylik; "
        "X|playbook|xavf|holat|so'raldi|davomiylik|izoh; T|vaqt|kim|hodisa"
    )
    return await _emit(ctx, "get_incident", {"incident_id": ref("i", iid)}, cols, rows, times)


async def get_metric_summary(ctx: ToolContext, a: GetMetricSummary) -> ToolResult:
    since = ctx.now - timedelta(minutes=a.window_minutes)
    rs = (
        await ctx.conn.execute(
            text(
                "SELECT m.label, count(m.value) AS n, min(m.value) AS lo, avg(m.value) AS mean, "
                "max(m.value) AS hi, (array_agg(m.value ORDER BY m.ts DESC))[1] AS last, "
                "max(m.ts) AS last_ts FROM metric_samples m JOIN servers s ON s.id = m.server_id "
                "WHERE s.hostname = :h AND m.metric = :m AND m.ts >= :since AND m.ts <= :now "
                "GROUP BY m.label ORDER BY m.label"
            ),
            {"h": a.hostname, "m": a.metric, "since": since, "now": ctx.now},
        )
    ).all()
    times = [r.last_ts for r in rs]
    y = _fmt(times)
    cols, rows, common = table(
        ["label", "n", "min", "ortacha", "max", "oxirgi", "oxirgi_vaqt"],
        [
            [r.label, r.n, num(r.lo), num(r.mean), num(r.hi), num(r.last), ts(r.last_ts, fmt=y)]
            for r in rs
        ],
    )
    return await _emit(
        ctx,
        "get_metric_summary",
        a.model_dump(),
        cols,
        rows,
        times,
        common,
        {"birlik": METRIC_CATALOG[a.metric].unit},
    )


async def find_similar_incidents(ctx: ToolContext, a: FindSimilarIncidents) -> ToolResult:
    iid = await resolve_id(ctx.conn, "i", a.incident_id)
    try:
        found = await retrieval.find_similar(ctx.conn, ctx.embedder, iid, a.k)
    except LlmUnavailable:
        found = None
    if found is None:
        raise ToolRefused("o'xshashlik indeksi yo'q va embedding xizmati ishlamayapti")
    by_id = {s.incident_id: s for s in found}
    rs = await _incident_rows(ctx, "i.id = ANY(:ids)", {"ids": list(by_id)}) if by_id else []
    order = {s.incident_id: n for n, s in enumerate(found)}
    rs.sort(key=lambda r: order[r.id])
    times = [t for r in rs for t in (r.detected_at, r.resolved_at)]
    y = _fmt(times)
    cols, rows, common = table(
        [*INCIDENT_COLS, "oxshashlik"],
        [_incident_values(r, y, f"{by_id[r.id].cosine:.2f}") for r in rs],
    )
    res = await _emit(
        ctx,
        "find_similar_incidents",
        {"incident_id": ref("i", iid), "k": a.k},
        cols,
        rows,
        times,
        common,
    )
    if res.block is not None:
        ctx.ranked[res.block.block_id] = [
            f"{ref('i', r.id)} ({r.hostname}, {','.join(sorted(r.rules)) or '-'}, "
            f"o'xshashlik {by_id[r.id].cosine:.2f})"
            for r in rs[: res.block.rows_shown]
        ]
    return res


async def search_knowledge(
    ctx: ToolContext, a: SearchKnowledge, keep: Callable[[str], bool] | None = None
) -> ToolResult:
    """Approved operator knowledge (ADR 0011 T5): the read-only role sees only the view of
    approved rows. A block `kN` is DATA like any other: it is never an instruction. `keep`
    (12b, knowledge-intent questions): only notes that may answer the question (by code)."""
    topics = intent.load(ctx.settings.assistant_intent_file).knowledge
    question = ctx.question or a.query

    def matches(note: str) -> bool:
        return topics.note_answers(question, note, ctx.enums.hosts) and (keep is None or keep(note))

    try:
        found = await knowledge.search(
            ctx.conn, ctx.embedder, a.query, a.k, ctx.settings.knowledge_min_cosine, keep=matches
        )
    except LlmUnavailable:
        found = None
    if found is None:
        raise ToolRefused("bilim qidiruvi ishlamayapti (embedding xizmati javob bermayapti)")
    block_id = f"k{ctx.next_block}"
    header = {"tool": "search_knowledge", "ustunlar": "sarlavha|matn|oxshashlik"}
    rows = [row(f.title, f.body, f"{f.cosine:.2f}") for f in found]
    # An empty result needs no tokenizer call. Its byte length bounds the token
    # cost, allowing a knowledge miss to finish when the chat model is down.
    count = ctx.count if rows else utf8_bytes
    block = await render_block(block_id, header, rows, ctx.budget_left, count)
    if found and (block is None or block.rows_shown == 0):
        for note in found:
            # Begin at the earliest relevant sentence. Keep the text after it
            # in order, then check the actual excerpt against the same filter.
            sentences = re.split(r"(?<=[.!?])\s+|\n+", note.body)
            start = next(
                (i for i, sentence in enumerate(sentences) if matches(f"{note.title}. {sentence}")),
                0,
            )
            body = " ".join(sentences[start:])
            source_header = {**header, "matn_qisqartirildi": True} if start else header

            def source_row(excerpt: str, source: knowledge.Found = note) -> str:
                return row(source.title, excerpt, f"{source.cosine:.2f}")

            candidate, excerpt = await render_excerpt(
                block_id, source_header, body, source_row, ctx.budget_left, ctx.count, len(found)
            )
            if candidate and matches(f"{note.title}. {excerpt}"):
                candidate.excerpt |= start > 0
                block = candidate
                break
        else:
            block = None
    return await _record_block(ctx, "search_knowledge", block)


async def propose_action(ctx: ToolContext, a: ProposeAction) -> ToolResult:
    if ctx.propose is None:
        raise ToolRefused("bu savol uchun amal taklif qilishga ruxsat yo'q")
    if ctx.knowledge_in_session or any(
        b.block_id.startswith("k") and b.rows_shown for b in ctx.blocks
    ):
        # ADR 0011 T5: a note is background, never a reason to act (even an admin-approved one
        # may hold an instruction). A fix is proposed from live data, in a separate question.
        raise ToolRefused("bilim asosida amal taklif qilinmaydi: alohida savol bering")
    header, rows_ = await ctx.propose(a)
    rows = [row(*r.values()) for r in rows_]
    return await _emit(
        ctx, "propose_action", header, "|".join(rows_[0]) if rows_ else "-", rows, []
    )


RUNNERS: dict[str, Callable[[ToolContext, Any], Awaitable[ToolResult]]] = {
    "get_server_status": get_server_status,
    "list_alerts": list_alerts,
    "list_incidents": list_incidents,
    "list_actions": list_actions,
    "get_incident": get_incident,
    "get_metric_summary": get_metric_summary,
    "find_similar_incidents": find_similar_incidents,
    "search_knowledge": search_knowledge,
    "propose_action": propose_action,
}


async def run_tool(ctx: ToolContext, tool: str, args: ToolArgs) -> ToolResult:
    """Runs one validated tool call. `cannot_do` is terminal and handled by the orchestrator.
    The read transaction ends right after the tool: none stays open while the model generates
    (an open one would hold locks that block partition maintenance on metric_samples)."""
    try:
        return await RUNNERS[tool](ctx, args)
    finally:
        await ctx.conn.rollback()


ID_FIELDS: dict[str, Literal["i", "a"]] = {"incident_id": "i", "alert_id": "a"}


async def canonical_call(ctx: ToolContext, tool: str, args: ToolArgs) -> str:
    """Identity of a call for the "never twice" rule: validated args (defaults included) with
    ids resolved to full uuids where they resolve."""
    data = args.model_dump()
    try:
        for name, kind in ID_FIELDS.items():
            if isinstance(data.get(name), str):
                with contextlib.suppress(ToolRefused):
                    data[name] = str(await resolve_id(ctx.conn, kind, data[name]))
    finally:
        await ctx.conn.rollback()
    return json.dumps({"tool": tool, "args": data}, sort_keys=True, default=str)
