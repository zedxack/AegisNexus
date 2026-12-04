import { describe, expect, it } from "vitest";
import type { AuditEntry, IncidentDetail, Protections, SeriesPoint } from "../api/types";
import { bandPolygon, makeScale, nearest, polyline, sparkline, timeTicks, toPoints, trendsUp, yDomain, yTicks } from "./chart";
import { buildSummary, headerFacts } from "./explain";
import { parseMarkdown } from "./markdown";
import { timelineItems } from "./timeline";
import { age, bytesPerSec, countdown, duration, metricValue, num, percent, roleName, shortId, sigma } from "./format";
import { angleFor, arcPath, fraction, niceMax, pinned, polar, rangeAngles, scaleTicks, thresholdArcs } from "./gauge";
import { countText, deriveNotes, pageCoversSince, type NotesInput } from "./notes";
import { shortTitle } from "./titles";
import type { ActionRow } from "../api/types";
import { atLeast, canDecide, canToggleKillSwitch, killSwitchControl } from "./roles";

describe("format", () => {
  it("uses the Uzbek decimal comma and never prints -0", () => {
    expect(num(5.5, 1)).toBe("5,5");
    expect(num(-0.04, 1)).toBe("0,0");
    expect(num(Number.NaN)).toBe("—");
  });
  it("formats percent, sigma, rates", () => {
    expect(percent(74.2)).toBe("74 %");
    expect(percent(null)).toBe("—");
    expect(sigma(3.44)).toBe("+3,4σ");
    expect(sigma(-2)).toBe("−2,0σ");
    expect(sigma(10)).toBe("+10,0σ");
    expect(bytesPerSec(2_400_000)).toBe("2,4 MB/s");
    expect(bytesPerSec(540)).toBe("540 B/s");
  });
  it("shows the two most significant duration parts", () => {
    expect(duration(45)).toBe("45 s");
    expect(duration(95)).toBe("1 daq 35 s");
    expect(duration(3700)).toBe("1 soat 1 daq");
    expect(duration(90061)).toBe("1 kun 1 soat");
    expect(duration(0)).toBe("0 s");
    expect(duration(-5)).toBe("0 s");
  });
  it("says how long ago", () => {
    const now = Date.parse("2026-12-04T10:00:00Z");
    expect(age("2026-12-04T09:59:48Z", now)).toBe("12 s oldin");
    expect(age("2026-12-04T10:00:00Z", now)).toBe("hozir");
    expect(age(null, now)).toBe("—");
    expect(age("garbage", now)).toBe("—");
  });
  it("picks the unit from the metric name", () => {
    expect(metricValue("mem.percent", 74.4)).toBe("74 %");
    expect(metricValue("mem.percent", 5.56)).toBe("5,6 %");
    expect(metricValue("net.rx_bps", 5_100_000)).toBe("5,1 MB/s");
    expect(metricValue("mem.available_bytes", 189_972_480)).toBe("190,0 MB");
    expect(metricValue("service.up", 1)).toBe("ha");
    expect(metricValue("proc.count", 5)).toBe("5");
    expect(metricValue("proc.count", 2.5)).toBe("2,5");
  });
  it("short id matches the CLI (first 8)", () => {
    expect(shortId("01a23d5c-0819-70b1")).toBe("01a23d5c");
  });
});

describe("roles", () => {
  it("orders viewer < operator < admin", () => {
    expect(atLeast("viewer", "operator")).toBe(false);
    expect(atLeast("operator", "operator")).toBe(true);
    expect(atLeast("admin", "operator")).toBe(true);
    expect(atLeast(undefined, "viewer")).toBe(false);
  });
  it("only operator+ may decide, only admin may toggle", () => {
    expect([canDecide("viewer"), canDecide("operator"), canDecide("admin")]).toEqual([false, true, true]);
    expect([canToggleKillSwitch("operator"), canToggleKillSwitch("admin")]).toEqual([false, true]);
  });
  it("the kill switch is locked when env forces it off, even for admin", () => {
    const on = { env_enabled: true, db_enabled: true, effective: true };
    expect(killSwitchControl("admin", on)).toEqual({ kind: "editable", next: false });
    expect(killSwitchControl("admin", { ...on, db_enabled: false, effective: false })).toEqual({ kind: "editable", next: true });
    expect(killSwitchControl("admin", { env_enabled: false, db_enabled: true, effective: false })).toEqual({ kind: "locked", reason: "env" });
    expect(killSwitchControl("operator", on)).toEqual({ kind: "locked", reason: "role" });
    // env=false is shown to EVERY role, not hidden behind "admin only"
    expect(killSwitchControl("viewer", { env_enabled: false, db_enabled: true, effective: false })).toEqual({ kind: "locked", reason: "env" });
  });
});

const prot: Protections = { autoremediation: { env_enabled: true, db_enabled: true, effective: true }, circuit_breaker_threshold: 3, servers: [], backend_command_types: [] };
function detail(over: Partial<IncidentDetail> = {}): IncidentDetail {
  return {
    incident: { id: "i1", server_id: "s1", hostname: "db-01", title: "Xotira", severity: "warning", status: "open",
      detected_at: "2026-12-04T09:41:12Z", acknowledged_at: null, resolved_at: null, root_cause: null, watch_until: null },
    alerts: [
      { id: "a1", rule_key: "mem_drift", metric: "mem.percent", label: "", severity: "warning", detector: "adaptive", state: "firing", message: "m", observed_value: 70, threshold_value: 30, first_breach_at: null, started_at: "2026-12-04T09:41:12Z", resolved_at: null },
      { id: "a2", rule_key: "mem_anomaly", metric: "mem.percent", label: "", severity: "warning", detector: "adaptive", state: "firing", message: "m", observed_value: 71, threshold_value: 60, first_breach_at: null, started_at: "2026-12-04T09:43:40Z", resolved_at: null },
    ],
    actions: [], timeline: [], protections: prot,
    signal: { metric: "mem.percent", label: "", observed: 70, threshold: 30, current: 74, expected: 53, sigma: 6.2, deviation_sigma: 3.39 },
    ...over,
  };
}

describe("summary template (Avtomatik xulosa)", () => {
  const now = Date.parse("2026-12-04T10:02:12Z");
  it("states observed vs expected, sigma, detector and since-when from API facts", () => {
    const out = buildSummary(detail(), now);
    expect(out.sentences[0]).toBe("db-01 serverida xotira hozir 74 %; adaptiv detektor shu server uchun 53 % kutgan edi (+3,4σ).");
    expect(out.sentences[1]).toContain("21 daq oldin");
    expect(out.sentences[2]).toBe("Hozir faol: mem_anomaly — Xotira 71 % (chegara 60 %).");
    expect(out.sentences[3]).toBe("2 ta alert bitta hodisaga birlashtirilgan (adaptiv detektor).");
    expect(out.source).toBe("mem_drift (adaptiv detektor), mem_anomaly (adaptiv detektor)");
  });
  it("a merged incident also names what is firing NOW (newest first, max 2), from the alerts' own facts", () => {
    const base = detail();
    const cpu = { ...base.alerts[0]!, id: "a3", rule_key: "cpu_high", metric: "cpu.percent", detector: "static", observed_value: 98.2, threshold_value: 90, started_at: "2026-12-04T09:59:00Z" };
    const out = buildSummary({ ...base, alerts: [...base.alerts, cpu] }, now);
    expect(out.sentences[2]).toBe("Hozir faol: cpu_high — CPU 98 % (chegara 90 %); mem_anomaly — Xotira 71 % (chegara 60 %).");
    const resolved = buildSummary({ ...base, alerts: [...base.alerts, cpu], incident: { ...base.incident, status: "resolved", resolved_at: "2026-12-04T10:00:00Z" } }, now);
    expect(resolved.sentences.join(" ")).not.toContain("Hozir faol");
  });
  it("without a ready baseline it only reports the threshold — it invents no expected value", () => {
    const d = detail({ signal: { metric: "mem.percent", label: "", observed: 91, threshold: 90, current: 91 } });
    const text = buildSummary(d, now).sentences[0] as string;
    expect(text).toContain("chegarasi 90 %");
    expect(text).not.toContain("kutgan");
  });
  it("a resolved incident uses alert-time facts only (never today's baseline against old values)", () => {
    const d = detail({ incident: { ...detail().incident, status: "resolved", resolved_at: "2026-12-04T09:51:12Z" } });
    const out = buildSummary(d, now);
    expect(out.sentences[0]).toBe("db-01 serverida xotira ogohlantirish paytida 70 %; adaptiv detektor chegarasi 30 %.");
    expect(out.sentences[0]).not.toContain("σ");
    expect(out.sentences[1]).toContain("10 daq dan keyin hal boʻlgan");
    expect(headerFacts(d).map((f) => f.value)).toEqual(["70 %", "30 %", "10 daq"]);
  });
  it("an open incident without a current reading never calls the alert-time value \"now\"", () => {
    const d = detail({ signal: { metric: "mem.percent", label: "", observed: 92, threshold: 90 } });
    expect(buildSummary(d, now).sentences[0]).toBe("db-01 serverida xotira ogohlantirish paytida 92 %; adaptiv detektor chegarasi 90 %.");
    expect(headerFacts(d)[0]).toEqual({ label: "Alert paytida", value: "92 %", warn: true });
  });
  it("a resolved incident without resolved_at gets no invented duration", () => {
    const d = detail({ incident: { ...detail().incident, status: "resolved", resolved_at: null } });
    expect(buildSummary(d, now).sentences.join(" ")).not.toContain("hal boʻlgan");
  });
  it("has no signal -> falls back to the stored title, no numbers", () => {
    const out = buildSummary(detail({ signal: null, alerts: [] }), now);
    expect(out.sentences[0]).toBe("db-01 serveri uchun hodisa ochilgan: Xotira.");
    expect(out.source).toBe("—");
  });
  it("header facts mirror the same numbers", () => {
    expect(headerFacts(detail()).map((f) => f.value)).toEqual(["74 %", "53 %", "+3,4σ"]);
    expect(headerFacts(detail({ signal: null })).map((f) => f.value)).toEqual(["—", "—", "—"]);
  });
});

describe("chart math", () => {
  const sp = (t: string, v: number, b = true): SeriesPoint => ({ ts: t, value: v, band: b ? { expected: v, sigma: 1, lo: v - 4, hi: v + 4 } : null });
  const pts = toPoints([sp("2026-12-04T10:00:30Z", 20), sp("2026-12-04T10:00:00Z", 10), sp("2026-12-04T10:01:00Z", 30)]);
  it("sorts by time and drops non-finite values", () => {
    expect(pts.map((p) => p.v)).toEqual([10, 20, 30]);
    expect(toPoints([{ ts: "x", value: 1, band: null }, { ts: "2026-12-04T10:00:00Z", value: Number.NaN, band: null }])).toEqual([]);
  });
  it("percent domains stay within 0..100", () => {
    const d = yDomain(pts, true);
    expect(d.min).toBeGreaterThanOrEqual(0);
    expect(d.max).toBeLessThanOrEqual(100);
    expect(yDomain([], true)).toEqual({ min: 0, max: 1 });
  });
  it("a flat series still gets a non-empty domain", () => {
    const flat = toPoints([sp("2026-12-04T10:00:00Z", 5, false), sp("2026-12-04T10:00:15Z", 5, false)]);
    const d = yDomain(flat, false);
    expect(d.max).toBeGreaterThan(d.min);
  });
  it("scales into the box and inverts y", () => {
    const sc = makeScale(0, 100, { min: 0, max: 50 }, 600, 200);
    expect(sc.x(50)).toBe(300);
    expect(sc.y(0)).toBe(200);
    expect(sc.y(50)).toBe(0);
    expect(sc.y(999)).toBe(0); // clamped, never leaves the viewBox
  });
  it("builds a closed band polygon and skips band-less points", () => {
    const sc = makeScale(pts[0]!.t, pts[2]!.t, { min: 0, max: 40 }, 600, 200);
    expect(bandPolygon(pts, sc).split(" ")).toHaveLength(6);
    expect(bandPolygon(toPoints([sp("2026-12-04T10:00:00Z", 1, false)]), sc)).toBe("");
    expect(polyline(pts, sc).split(" ")).toHaveLength(3);
  });
  it("finds the nearest point", () => {
    expect(nearest(pts, pts[1]!.t + 3000)).toBe(1);
    expect(nearest(pts, 0)).toBe(0);
    expect(nearest([], 5)).toBe(-1);
  });
  it("ticks include both ends", () => {
    expect(timeTicks(0, 100, 5)).toEqual([0, 25, 50, 75, 100]);
    const t = yTicks({ min: 3, max: 47 });
    expect(t[0]).toBeGreaterThanOrEqual(3);
    expect(t[t.length - 1]).toBeLessThanOrEqual(47);
  });
  it("sparkline: empty, single, flat, rising", () => {
    expect(sparkline([])).toBe("");
    expect(sparkline([5])).toBe("100,12");
    expect(sparkline([4, 4, 4])).toBe("0,12 50,12 100,12");
    const up = sparkline([1, 2, 3]).split(" ").map((p) => Number(p.split(",")[1]));
    expect(up[0]).toBeGreaterThan(up[2] as number);
  });
  it("trendsUp flags a clear rise only", () => {
    expect(trendsUp([10, 10, 10, 10, 10, 10])).toBe(false);
    expect(trendsUp([10, 10, 10, 30, 40, 50])).toBe(true);
    expect(trendsUp([1, 2])).toBe(false);
  });
});


describe("timeline", () => {
  const e = (id: number, action: string, details: Record<string, unknown> | null = {}): AuditEntry =>
    ({ id, ts: "2026-12-04T09:41:12Z", actor_type: "system", actor_id: "responder", action, entity_type: "action", entity_id: "x", details });
  it("maps known audit actions, hides the duplicate api row, keeps unknown ones raw", () => {
    const items = timelineItems([
      e(1, "alert.firing", { rule: "mem_drift", detector: "adaptive" }),
      e(2, "api.action_decision", {}),
      e(3, "action.awaiting_approval", { plan: ["python (pid 2538) to'xtatiladi"] }),
      e(4, "action.failed", { error: "post-check failed" }),
      e(5, "something.new", null),
    ]);
    expect(items.map((i) => i.title)).toEqual(["Aniqlandi", "Tasdiq soʻraldi", "Amal muvaffaqiyatsiz", "something.new"]);
    expect(items[0]?.sub).toBe("mem_drift · adaptiv detektor");
    expect(items[1]).toMatchObject({ tone: "amber", sub: "python (pid 2538) to'xtatiladi" });
    expect(items[2]).toMatchObject({ tone: "red", sub: "post-check failed" });
  });
});

describe("markdown subset", () => {
  it("parses headings, paragraphs, bullet lists and tables; code and bold stay data", () => {
    const b = parseMarkdown("# Sarlavha\n\nmatn `kod` va **qalin**\n\n- bir\n- ikki\n\n| a | b |\n|---|---|\n| 1 | **2** |\n");
    expect(b.map((x) => x.k)).toEqual(["h", "p", "ul", "table"]);
    const p = b[1];
    expect(p && p.k === "p" && p.text.map((t) => t.t)).toEqual(["text", "code", "text", "bold"]);
    const t = b[3];
    expect(t && t.k === "table" && t.rows).toHaveLength(1);
  });
  it("does not turn HTML into markup (it is only text)", () => {
    const b = parseMarkdown("<script>alert(1)</script>");
    expect(b).toEqual([{ k: "p", text: [{ t: "text", v: "<script>alert(1)</script>" }] }]);
  });
});

describe("sigma display cap", () => {
  it("caps beyond 10σ in both directions, keeps the sign, never prints a huge number", () => {
    expect(sigma(10.04)).toBe(">10σ");
    expect(sigma(83.7)).toBe(">10σ");
    expect(sigma(-12)).toBe("<−10σ");
    expect(sigma(9.96)).toBe("+10,0σ");
    expect(sigma(Number.POSITIVE_INFINITY)).toBe("—");
    expect(sigma(undefined)).toBe("—");
  });
});

describe("small formatters", () => {
  it("human server roles, unknown ones verbatim", () => {
    expect(roleName("db")).toBe("Maʼlumotlar bazasi");
    expect(roleName("web")).toBe("Veb-server");
    expect(roleName("cache")).toBe("cache");
    expect(roleName(null)).toBe("—");
  });
  it("LCD countdown", () => {
    expect(countdown(581)).toBe("9:41");
    expect(countdown(5)).toBe("0:05");
    expect(countdown(3725)).toBe("1:02:05");
    expect(countdown(-3)).toBe("0:00");
  });
});

describe("gauge geometry (DeskRack dial: 270° from bottom-left, clockwise)", () => {
  const pct = { min: 0, max: 100 };
  it("maps values to angles exactly like the spec (34 % -> 226.8°)", () => {
    expect(angleFor(0, pct)).toBe(135);
    expect(angleFor(100, pct)).toBe(405);
    expect(angleFor(50, pct)).toBe(270); // straight up
    expect(angleFor(34, pct)).toBeCloseTo(226.8, 5);
    expect(angleFor(74, pct)).toBeCloseTo(334.8, 5);
  });
  it("clamps out-of-range values and reports the pin", () => {
    expect(fraction(-5, pct)).toBe(0);
    expect(fraction(140, pct)).toBe(1);
    expect(pinned(140, pct)).toBe("high");
    expect(pinned(-1, pct)).toBe("low");
    expect(pinned(50, pct)).toBeNull();
    expect(fraction(5, { min: 3, max: 3 })).toBe(0); // degenerate scale never divides by zero
  });
  it("polar points and arc paths", () => {
    expect(polar(90, 90, 84, 0)).toEqual({ x: 174, y: 90 });
    expect(polar(90, 90, 84, 270)).toEqual({ x: 90, y: 6 });
    expect(arcPath(90, 90, 84, 135, 405)).toBe("M30.6 149.4 A84 84 0 1 1 149.4 149.4"); // large arc flag for 270°
    expect(arcPath(90, 90, 84, 300, 330)).toMatch(/ 0 0 1 /);
    expect(arcPath(90, 90, 84, 200, 200)).toBe("");
  });
  it("band arc follows lo..hi in either order and is clamped to the dial", () => {
    expect(rangeAngles(60, 40, pct)).toEqual([243, 297]);
    expect(rangeAngles(-10, 120, pct)).toEqual([135, 405]);
  });
  it("warn/crit arcs from the static rules: warning stops where critical starts", () => {
    const disk = thresholdArcs([{ op: ">", threshold: 85, severity: "warning" }, { op: ">", threshold: 95, severity: "critical" }], pct);
    expect(disk.warn?.[0]).toBeCloseTo(364.5, 5);
    expect(disk.warn?.[1]).toBeCloseTo(391.5, 5);
    expect(disk.crit?.[0]).toBeCloseTo(391.5, 5);
    expect(disk.crit?.[1]).toBe(405);
    const cpu = thresholdArcs([{ op: ">", threshold: 90, severity: "warning" }], pct);
    expect(cpu.crit).toBeNull();
    expect(cpu.warn?.[1]).toBe(405);
    expect(thresholdArcs([], pct)).toEqual({ warn: null, crit: null });
    expect(thresholdArcs([{ op: "==", threshold: 0, severity: "critical" }], pct)).toEqual({ warn: null, crit: null });
    const low = thresholdArcs([{ op: "<", threshold: 10, severity: "warning" }], pct);
    expect(low.warn).toEqual([135, 162]);
  });
  it("network scale tops out at a 1-2-5 number with labels", () => {
    expect(niceMax(2_400_000)).toBe(5_000_000);
    expect(niceMax(1_000)).toBe(1_000);
    expect(niceMax(0)).toBe(1);
    expect(scaleTicks({ min: 0, max: 100 })).toEqual([0, 20, 40, 60, 80, 100]);
  });
});

describe("short incident titles (numbers go to the subtitle)", () => {
  it("splits the analyzer message templates", () => {
    expect(shortTitle("CPU yuklanishi yuqori: 100% (> 90%, 60 s)")).toEqual({ title: "CPU yuklanishi yuqori", detail: "100% (> 90%, 60 s)" });
    expect(shortTitle("Server aloqada emas (1 daq 11 s dan beri)")).toEqual({ title: "Server aloqada emas", detail: "1 daq 11 s dan beri" });
    expect(shortTitle("Disk /data taxminan 19 daqiqada to'ladi (hozir 27%, o'sish 211.2%/soat)"))
      .toEqual({ title: "Disk /data toʻlmoqda", detail: "taxminan 19 daqiqada to'ladi · hozir 27%, o'sish 211.2%/soat" });
    expect(shortTitle("postgres xizmati beqaror: 4 marta holat o'zgardi (300 s ichida)").title).toBe("postgres xizmati beqaror");
    expect(shortTitle("Nomaʼlum")).toEqual({ title: "Nomaʼlum", detail: "" });
  });
});

const act = (over: Partial<ActionRow>): ActionRow => ({
  id: "x", incident_id: "inc-1", server_id: "s", hostname: "web-01", playbook_key: "kill_cpu_hog", playbook_name: "CPU yeyuvchi jarayonni toʻxtatish",
  risk_level: "L3", status: "pending_approval", phase: "approval", dry_run: false, requested_at: "2026-12-04T09:49:05Z", started_at: null,
  finished_at: null, approval_expires_at: "2026-12-04T09:59:05Z", decided_by: null, reason: null, error: null, post_check_passed: null, steps: null, ...over,
});

describe("sticky notes are derived from real state only", () => {
  const now = Date.parse("2026-12-04T09:49:24Z");
  const base: NotesInput = { now, dayStart: Date.parse("2026-12-03T19:00:00Z"), pending: [], forecasts: [], anomalies: [], actions: [], actionsComplete: true };
  it("calm empty state when nothing needs attention", () => {
    const n = deriveNotes(base);
    expect(n).toHaveLength(1);
    expect(n[0]).toMatchObject({ key: "calm", tone: "green" });
    expect(n[0]?.href).toBeUndefined();
  });
  it("pending approval with time left, soonest deadline first, links to the incident", () => {
    const n = deriveNotes({ ...base, pending: [act({ id: "b", approval_expires_at: "2026-12-04T10:20:00Z" }), act({ id: "a" }), act({ id: "c", phase: "dry_run" })] });
    expect(n.map((x) => x.key)).toEqual(["p-a", "p-b"]);
    expect(n[0]?.title).toBe("web-01: CPU yeyuvchi jarayonni toʻxtatish");
    expect(n[0]?.body).toBe("9 daq 41 s qoldi — keyin muddati oʻtadi");
    expect(n[0]?.href).toBe("/incidents/inc-1");
    expect(deriveNotes({ ...base, now: Date.parse("2026-12-04T10:00:00Z"), pending: [act({})] })[0]?.body).toBe("muddati oʻtdi");
  });
  it("disk forecast only when it qualifies; the soonest one", () => {
    const fc = (eta: number | null, q = true) => ({ qualifies: q, eta_seconds: eta, eta_at: eta ? "2026-12-04T10:27:24Z" : null, limit_percent: 95, level: 71.2, slope_pph: 37.9, positive_fraction: 0.9, n: 40, window_seconds: 1800, method: "theil_sen" });
    const n = deriveNotes({ ...base, forecasts: [
      { host: "file-01", label: "/data", forecast: fc(2280) },
      { host: "web-01", label: "/", forecast: fc(9000) },
      { host: "db-01", label: "/", forecast: fc(null, false) },
    ] });
    expect(n).toHaveLength(1);
    expect(n[0]?.title).toBe("file-01 /data 38 daq da toʻladi");
    expect(n[0]?.body).toMatch(/^hozir 71 % · 95 % ga ~\d\d:\d\d da$/);
    expect(deriveNotes({ ...base, forecasts: [{ host: "db-01", label: "/", forecast: fc(null, false) }] })[0]?.key).toBe("calm");
  });
  it("top anomaly by |sigma| (capped on display)", () => {
    const an = (host: string, deviation: number) => ({ host, metric: "mem.percent", label: "", deviation, current: 74, detector: "adaptive", since: "2026-12-04T09:48:12Z", incidentId: `i-${host}` });
    const n = deriveNotes({ ...base, anomalies: [an("web-01", 2.1), an("db-01", -42)] });
    expect(n[0]?.title).toBe("db-01 xotira <−10σ");
    expect(n[0]?.body).toMatch(/^hozir 74 % · adaptiv detektor \d\d:\d\d dan beri koʻryapti$/);
  });
  it("today's auto-remediation summary counts only actions of today that actually ran", () => {
    const actions = [
      act({ id: "1", status: "succeeded", hostname: "web-01", playbook_name: "nginx ni qayta ishga tushirish", finished_at: "2026-12-04T08:12:40Z" }),
      act({ id: "2", status: "failed", finished_at: "2026-12-04T07:01:00Z" }),
      act({ id: "3", status: "rejected", finished_at: "2026-12-04T06:30:19Z" }), // did nothing
      act({ id: "4", status: "skipped", reason: "cooldown", finished_at: "2026-12-04T06:31:00Z" }), // did nothing
      act({ id: "5", status: "succeeded", finished_at: "2026-12-03T10:00:00Z" }), // yesterday
      act({ id: "6", status: "pending_approval" }),
    ];
    const n = deriveNotes({ ...base, actions });
    expect(n[0]).toMatchObject({ key: "auto", title: "Bugun 2 ta amal bajarildi — 1 tasi muvaffaqiyatli", body: "oxirgisi: web-01 · nginx ni qayta ishga tushirish" });
    // a page cut by the API limit inside today => lower bounds, never a guessed total
    expect(deriveNotes({ ...base, actions, actionsComplete: false })[0]?.title).toBe("Bugun 2+ ta amal bajarildi — 1+ tasi muvaffaqiyatli");
  });
  it("a newest-first page covers a period only if it is short or reaches back past its start", () => {
    const since = Date.parse("2026-12-04T00:00:00Z");
    const rows = (oldest: string) => [{ ts: "2026-12-04T09:00:00Z" }, { ts: oldest }];
    expect(pageCoversSince(rows("2026-12-04T01:00:00Z"), 5, since)).toBe(true); // fewer rows than the limit
    expect(pageCoversSince(rows("2026-12-03T23:00:00Z"), 2, since)).toBe(true); // full page, but reaches yesterday
    expect(pageCoversSince(rows("2026-12-04T01:00:00Z"), 2, since)).toBe(false); // full page inside today: cut
    expect(countText(7, true)).toBe("7");
    expect(countText(7, false)).toBe("7+");
  });
});

describe("timeline collapses repeated skips", () => {
  const e = (id: number, ts: string, action: string, details: Record<string, unknown> = {}): AuditEntry =>
    ({ id, ts, actor_type: "system", actor_id: "responder", action, entity_type: "action", entity_id: "x", details });
  it("one line per skip reason, with count and the real time range", () => {
    const items = timelineItems([
      e(1, "2026-12-04T09:51:00Z", "action.skipped", { reason: "cooldown" }),
      e(2, "2026-12-04T09:52:00Z", "alert.firing", { rule: "mem_high", detector: "static" }),
      e(3, "2026-12-04T09:55:00Z", "action.skipped", { reason: "cooldown" }),
      e(4, "2026-12-04T09:58:00Z", "action.skipped", { reason: "cooldown" }),
      e(5, "2026-12-04T09:59:00Z", "action.skipped", { reason: "rate_limit" }),
    ]);
    expect(items.map((i) => [i.action, i.count])).toEqual([["action.skipped", 3], ["alert.firing", 1], ["action.skipped", 1]]);
    expect(items[0]).toMatchObject({ ts: "2026-12-04T09:51:00Z", tsEnd: "2026-12-04T09:58:00Z", sub: "cooldown" });
    expect(items[2]).toMatchObject({ sub: "soatlik limit", tsEnd: null });
  });
});
