// Pure logic of the assistant UI: the live turn built from SSE events, one view model for live and
// stored answers, and what the post-check line is allowed to claim.
import type { AskEvent, Done, Flag, Hypothesis, Message } from "../api/assistant";
import { s } from "../strings";

export interface StepView { n: number; tool: string; label: string | null; args: Record<string, unknown>; running: boolean; duplicate: boolean; auto: boolean; rows: string | null; blockId: string | null; failed: boolean }
export interface AnswerView {
  messageId: string | null; status: string | null; text: string; provisional: boolean; steps: StepView[];
  citations: string[]; flags: Flag[]; blocks: Record<string, string>; hypotheses: Hypothesis[]; missing: string[];
  insufficient: boolean; totalS: number | null;
}

export type AskFailure = { kind: "off" | "paused" | "busy" | "failed" | "disconnected"; detail: string };
export interface LiveTurn {
  sessionId: string | null; question: string; phase: "queued" | "started" | "done" | "failed";
  answer: AnswerView; failure: AskFailure | null;
}

const emptyAnswer = (): AnswerView => ({
  messageId: null, status: null, text: "", provisional: true, steps: [], citations: [], flags: [], blocks: {},
  hypotheses: [], missing: [], insufficient: false, totalS: null,
});

export const newTurn = (question: string, sessionId: string | null): LiveTurn =>
  ({ question, sessionId, phase: "queued", answer: emptyAnswer(), failure: null });

const settle = (steps: StepView[]): StepView[] => steps.map((x) => (x.running ? { ...x, running: false } : x));

export function applyEvent(turn: LiveTurn, e: AskEvent): LiveTurn {
  const a = turn.answer;
  if (e.kind === "status") return { ...turn, phase: e.data.state };
  if (e.kind === "step") {
    const step: StepView = {
      n: e.data.n, tool: e.data.tool, label: e.data.label, args: e.data.args, running: !e.data.duplicate,
      duplicate: e.data.duplicate, auto: e.data.auto === true, rows: null, blockId: null, failed: false,
    };
    // a tool call after streamed text means that text was not the final answer
    return { ...turn, phase: "started", answer: { ...a, text: "", steps: [...settle(a.steps), step] } };
  }
  if (e.kind === "token") return { ...turn, answer: { ...a, text: a.text + e.data.text, steps: settle(a.steps) } };
  if (e.kind === "done") return { ...turn, sessionId: e.data.session_id, phase: "done", answer: fromDone(e.data, a.steps) };
  return turn;
}

/** The final answer comes ONLY from `done` (the provisional text may have been rejected). */
export function fromDone(d: Done, live: StepView[] = []): AnswerView {
  return {
    messageId: d.message_id, status: d.status, text: d.answer, provisional: false,
    // "final" records are the answer itself, not a tool call
    steps: d.steps.filter((x) => x.outcome !== "final").map((x) => ({
      n: x.n, tool: x.tool, args: x.args, label: live.find((l) => l.n === x.n && l.tool === x.tool)?.label ?? null,
      running: false, duplicate: x.outcome === "duplicate", auto: false, rows: x.rows, blockId: x.block,
      failed: x.outcome !== "ok" && x.outcome !== "duplicate",
    })),
    citations: d.citations, flags: d.flags, blocks: d.blocks, hypotheses: d.hypotheses ?? [], missing: d.missing_data ?? [],
    insufficient: d.insufficient_data, totalS: d.metrics.total_s ?? null,
  };
}

export function fromMessage(m: Message): AnswerView {
  return {
    messageId: m.id, status: m.status, text: m.content, provisional: false,
    steps: m.steps.filter((x) => x.outcome !== "final").map((x) => ({
      n: x.n, tool: x.tool, args: x.args, label: null, running: false, duplicate: x.outcome === "duplicate", auto: false,
      rows: x.rows, blockId: x.block_id, failed: x.outcome !== "ok" && x.outcome !== "duplicate",
    })),
    citations: m.citations ?? [], flags: m.flags ?? [],
    blocks: Object.fromEntries(m.steps.flatMap((x) => (x.block_id && x.text ? [[x.block_id, x.text]] : []))),
    hypotheses: m.metrics.hypotheses ?? [], missing: m.metrics.missing_data ?? [],
    insufficient: m.metrics.insufficient_data === true, totalS: m.metrics.total_s ?? null,
  };
}

export function askFailure(status: number | null, detail: string): AskFailure {
  const kind = status === 404 && /disabled/.test(detail) ? "off" : status === 503 ? "paused" : status === 429 ? "busy" : "failed";
  return { kind, detail };
}

export interface Check { tone: "ok" | "warn" | "crit"; text: string }

const NUMBER_FLAGS = new Set(["unverified_number", "count_mismatch", "unknown_citation", "value_threshold_confusion"]);
const FAILURE_FLAGS = new Set(["prompt_leak", "llm_unavailable", "queue_timeout", "aborted", "invalid_step", "invalid_final", "degenerate_answer", "internal_error"]);

function flagText(f: Flag): string {
  const t = s.assistant.flags as Record<string, string | ((v: string) => string)>;
  const entry = t[f.flag];
  if (entry === undefined) return f.flag;
  if (typeof entry === "string") return entry;
  const list = f.values ?? f.ids ?? f.hosts ?? f.blocks ?? (f.value !== undefined ? [f.value] : []);
  return entry(list.map(String).join(", "));
}

/** The line(s) under an answer. "Checked" is claimed only for an `ok` answer that has data blocks
 *  and none of the number/citation flags; everything else says what is wrong or unchecked. */
export function checks(a: AnswerView): Check[] {
  const out: Check[] = a.flags.map((f) => ({
    tone: FAILURE_FLAGS.has(f.flag) || (NUMBER_FLAGS.has(f.flag) && f.flag !== "unknown_citation") ? "crit" : "warn",
    text: flagText(f),
  }));
  const doubted = a.flags.some((f) => NUMBER_FLAGS.has(f.flag) || FAILURE_FLAGS.has(f.flag));
  if (a.status === "ok" && !doubted) {
    const hasData = Object.keys(a.blocks).length > 0 || a.steps.some((x) => x.blockId);
    out.unshift(hasData ? { tone: "ok", text: s.assistant.verified } : { tone: "warn", text: s.assistant.noData });
  }
  return out;
}

/** "list_alerts(hostname=db-01, since_hours=1)" */
export function callText(tool: string, args: Record<string, unknown>): string {
  const p = argText(args);
  return p ? `${tool}(${p})` : tool;
}
export const argText = (args: Record<string, unknown>): string =>
  Object.entries(args ?? {}).filter(([, v]) => v !== null && v !== undefined && v !== "").map(([k, v]) => `${k}=${typeof v === "object" ? JSON.stringify(v) : String(v)}`).join(", ");
