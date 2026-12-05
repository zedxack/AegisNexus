// Sticky notes on the overview, derived ONLY from real API state (pure, tested). Order of urgency:
// pending approvals (with time left) -> disk forecasts -> the strongest live anomaly -> today's
// auto-remediation. Nothing to say => one calm note.

import type { ActionRow, Forecast } from "../api/types";
import { s } from "../strings";
import { clockHM, duration, metricTitle, metricValue, percent, sigma } from "./format";

export type NoteTone = "yellow" | "blue" | "pink" | "green";
export interface Note { key: string; tone: NoteTone; tag: string; title: string; body: string; href?: string }

export interface ForecastInput { host: string; label: string; forecast: Forecast }
export interface AnomalyInput { host: string; metric: string; label: string; deviation: number; current: number | undefined; detector: string; since: string; incidentId: string }

export interface NotesInput {
  now: number;
  /** start of the operator's local day (ms): "bugun" */
  dayStart: number;
  pending: ActionRow[];
  forecasts: ForecastInput[];
  anomalies: AnomalyInput[];
  actions: ActionRow[];
  /** false when `actions` is a full page (limit reached) that still starts inside today: counts are lower bounds */
  actionsComplete: boolean;
}

/** "12" or, when the list was cut by the API limit, "12+" (a lower bound, never a guessed total). */
export const countText = (n: number, complete: boolean): string => (complete ? String(n) : `${n}+`);

/** True when a newest-first page of `limit` rows may have cut off rows from `since` onward. */
export function pageCoversSince(rows: { ts: string }[], limit: number, since: number): boolean {
  if (rows.length < limit) return true;
  const oldest = rows[rows.length - 1];
  return oldest !== undefined && Date.parse(oldest.ts) < since;
}

// Only actions that actually RAN count as "amal": skipped (cooldown/limit), rejected, expired and
// cancelled ones did nothing on the server.
const RAN = new Set(["succeeded", "failed"]);

export function deriveNotes(i: NotesInput): Note[] {
  const out: Note[] = [];

  const waiting = i.pending
    .filter((a) => a.status === "pending_approval" && a.phase === "approval" && a.incident_id)
    .sort((a, b) => Date.parse(a.approval_expires_at ?? "") - Date.parse(b.approval_expires_at ?? ""));
  for (const a of waiting.slice(0, 2)) {
    const left = a.approval_expires_at ? (Date.parse(a.approval_expires_at) - i.now) / 1000 : null;
    out.push({
      key: `p-${a.id}`, tone: "yellow", tag: s.notes.pendingTag,
      title: s.notes.pendingTitle(a.hostname, a.playbook_name),
      body: left == null ? s.notes.pendingNoDeadline : left > 0 ? s.notes.pendingLeft(duration(left)) : s.notes.pendingExpired,
      href: `/incidents/${a.incident_id as string}`,
    });
  }

  const soon = i.forecasts
    .filter((f) => f.forecast.qualifies && f.forecast.eta_seconds != null)
    .sort((a, b) => (a.forecast.eta_seconds as number) - (b.forecast.eta_seconds as number))[0];
  if (soon) {
    const f = soon.forecast;
    out.push({
      key: `f-${soon.host}-${soon.label}`, tone: "blue", tag: s.notes.forecastTag,
      title: s.notes.forecastTitle(soon.host, soon.label, duration(f.eta_seconds as number)),
      body: s.notes.forecastBody(percent(f.level), f.limit_percent, f.eta_at ? clockHM(f.eta_at) : s.none),
      href: `/servers/${encodeURIComponent(soon.host)}?metric=disk.used_percent&label=${encodeURIComponent(soon.label)}`,
    });
  }

  const top = [...i.anomalies].filter((a) => Number.isFinite(a.deviation)).sort((a, b) => Math.abs(b.deviation) - Math.abs(a.deviation))[0];
  if (top) {
    const what = `${metricTitle(top.metric)}${top.label ? ` ${top.label}` : ""}`.toLowerCase();
    out.push({
      key: `a-${top.incidentId}`, tone: "pink", tag: s.notes.anomalyTag,
      title: s.notes.anomalyTitle(top.host, what, sigma(top.deviation)),
      body: s.notes.anomalyBody(top.current != null ? metricValue(top.metric, top.current) : null, s.explain.detector[top.detector] ?? top.detector, clockHM(top.since)),
      href: `/incidents/${top.incidentId}`,
    });
  }

  const today = i.actions.filter((a) => RAN.has(a.status) && Date.parse(a.finished_at ?? a.requested_at) >= i.dayStart);
  if (today.length) {
    const ok = today.filter((a) => a.status === "succeeded");
    const last = [...ok].sort((a, b) => Date.parse(b.finished_at ?? "") - Date.parse(a.finished_at ?? ""))[0];
    out.push({
      key: "auto", tone: "green", tag: s.notes.autoTag,
      title: s.notes.autoTitle(countText(today.length, i.actionsComplete), countText(ok.length, i.actionsComplete)),
      body: last ? s.notes.autoLast(last.hostname, last.playbook_name) : s.notes.autoNoneOk,
      href: "/actions",
    });
  }

  if (!out.length) out.push({ key: "calm", tone: "green", tag: s.notes.calmTag, title: s.notes.calmTitle, body: s.notes.calmBody });
  return out;
}

/** Local midnight of the day that contains `now`. */
export function startOfDay(now: number): number {
  const d = new Date(now);
  d.setHours(0, 0, 0, 0);
  return d.getTime();
}
