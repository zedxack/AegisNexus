import { describe, expect, it } from "vitest";
import type { AskEvent, Done, Message } from "../api/assistant";
import { applyEvent, askFailure, callText, checks, fromMessage, newTurn, type AnswerView } from "./assistant";
import { createSseParser } from "./sse";

describe("SSE parser", () => {
  const wire = 'id: 1\nevent: status\ndata: {"state":"queued"}\n\nid: 2\nevent: token\ndata: {"text":"a\\nb"}\n\n';
  it("parses whole events", () => {
    const out = createSseParser()(wire);
    expect(out.map((e) => [e.id, e.event])).toEqual([["1", "status"], ["2", "token"]]);
    expect(JSON.parse(out[1]?.data ?? "")).toEqual({ text: "a\nb" });
  });
  it("gives the same events however the bytes are split", () => {
    const whole = createSseParser()(wire);
    for (let size = 1; size <= 7; size++) {
      const parse = createSseParser();
      const out = [];
      for (let i = 0; i < wire.length; i += size) out.push(...parse(wire.slice(i, i + size)));
      expect(out).toEqual(whole);
    }
  });
  it("handles CRLF split between chunks, comments, multi-line data and an unfinished tail", () => {
    const parse = createSseParser();
    expect(parse(": ping\r\n\r\nevent: x\r\ndata: 1\r\ndata: 2\r\n\r")).toEqual([]);
    expect(parse("\ndata: tail")).toEqual([{ event: "x", id: null, data: "1\n2" }]);
    expect(parse("\n\n")).toEqual([{ event: "message", id: null, data: "tail" }]);
  });
});

const done = (over: Partial<Done> = {}): Done => ({
  message_id: "m1", session_id: "s1", status: "ok", answer: "Yakuniy javob.", citations: ["d1"], flags: [], insufficient_data: false,
  hypotheses: null, missing_data: null, metrics: { total_s: 38 }, proposals: [], blocks: { d1: "id|qoida\na1|cpu_high" },
  steps: [{ n: 1, tool: "list_alerts", args: { hostname: "db-01" }, outcome: "ok", block: "d1", rows: "1/1" }], ...over,
});
const step = (n: number, tool: string): AskEvent => ({ kind: "step", data: { n, tool, label: "oʻqilyapti", args: {}, duplicate: false } });
const run = (events: AskEvent[]) => events.reduce(applyEvent, newTurn("savol", null));

describe("live turn", () => {
  it("queued -> steps (one running) -> provisional text -> final text only from done", () => {
    expect(run([{ kind: "status", data: { state: "queued", label: "navbatda" } }]).phase).toBe("queued");
    const two = run([step(1, "get_server_status"), step(2, "list_alerts")]);
    expect(two.answer.steps.map((x) => x.running)).toEqual([false, true]);
    const writing = applyEvent(two, { kind: "token", data: { text: "Vaqtin" } });
    expect(writing.answer).toMatchObject({ text: "Vaqtin", provisional: true });
    expect(writing.answer.steps.every((x) => !x.running)).toBe(true);
    const end = applyEvent(writing, { kind: "done", data: done() });
    expect(end).toMatchObject({ phase: "done", sessionId: "s1" });
    expect(end.answer).toMatchObject({ text: "Yakuniy javob.", provisional: false, messageId: "m1", totalS: 38 });
  });
  it("drops streamed text when another tool call follows it", () => {
    expect(run([{ kind: "token", data: { text: "x" } }, step(1, "list_alerts")]).answer.text).toBe("");
  });
  it("keeps the step label from the stream on the final steps", () => {
    expect(run([step(1, "list_alerts"), { kind: "done", data: done() }]).answer.steps[0]?.label).toBe("oʻqilyapti");
  });
  it("a stored message gives the same view, block text included", () => {
    const m: Message = {
      id: "m1", role: "assistant", content: "Javob.", status: "ok", citations: ["d1"], flags: [], metrics: {}, created_at: "", feedback: null,
      steps: [{ n: 1, tool: "list_alerts", args: {}, outcome: "ok", block_id: "d1", rows: "1/1", text: "blok" }],
    };
    expect(fromMessage(m)).toMatchObject({ blocks: { d1: "blok" }, provisional: false });
  });
});

describe("post-check line", () => {
  const view = (over: Partial<Done>): AnswerView => run([{ kind: "done", data: done(over) }]).answer;
  it("claims 'checked' only for an ok answer with data and no doubt", () => {
    expect(checks(view({}))).toEqual([{ tone: "ok", text: "Javobdagi sonlar tool natijalarida bor. Maʼnosi tekshirilmaydi — manbani oching." }]);
    expect(checks(view({ blocks: {}, steps: [], citations: [] }))[0]).toMatchObject({ tone: "warn" });
  });
  it("names the unverified numbers and never claims 'checked' then", () => {
    const out = checks(view({ flags: [{ flag: "unverified_number", values: ["57", "3"] }] }));
    expect(out).toEqual([{ tone: "crit", text: "Tekshirilmagan son: 57, 3. Tool natijalarida bunday qiymat yoʻq." }]);
  });
  it("a threshold said as a value removes the green line", () => {
    const out = checks(view({ flags: [{ flag: "value_threshold_confusion", values: ["12 (mem_drift)"] }] }));
    expect(out).toHaveLength(1);
    expect(out[0]).toMatchObject({ tone: "crit" });
    expect(out[0]!.text).toContain("12 (mem_drift)");
  });
  it("an informational flag keeps the check and is explained", () => {
    expect(checks(view({ flags: [{ flag: "truncated" }] })).map((c) => c.tone)).toEqual(["ok", "warn"]);
  });
  it("refused or failed answers claim nothing", () => {
    expect(checks(view({ status: "refused", flags: [{ flag: "unknown_host", hosts: ["x-9"] }] }))).toEqual([{ tone: "warn", text: "Bunday server yoʻq: x-9." }]);
    expect(checks(view({ status: "error", flags: [{ flag: "llm_unavailable" }] }))).toHaveLength(1);
  });
  it("maps the HTTP refusals of /ask", () => {
    expect(askFailure(404, "assistant is disabled (ASSISTANT_ENABLED=false)").kind).toBe("off");
    expect(askFailure(404, "no such session").kind).toBe("failed");
    expect(askFailure(503, "experiment run in progress").kind).toBe("paused");
    expect(askFailure(429, "rate limit").kind).toBe("busy");
    expect(callText("list_alerts", { hostname: "db-01", since_hours: 1, state: null })).toBe("list_alerts(hostname=db-01, since_hours=1)");
  });
});
