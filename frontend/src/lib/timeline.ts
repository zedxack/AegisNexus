import type { AuditEntry } from "../api/types";
import { s } from "../strings";
import { clockHM, duration } from "./format";

export type Tone = "ok" | "amber" | "mute" | "red";
export interface TimelineItem { key: number; ts: string; title: string; sub: string; tone: Tone; action: string; count: number; tsEnd: string | null }

const str = (v: unknown): string => (typeof v === "string" ? v : "");

/** Audit rows -> readable steps. Unknown actions are shown with their raw name (never hidden). */
export function timelineItems(entries: AuditEntry[]): TimelineItem[] {
  const out: TimelineItem[] = [];
  for (const e of entries) {
    if (e.action === "api.action_decision") continue; // duplicate of action.approved / rejected
    const d = e.details ?? {};
    let sub = "";
    let tone: Tone = "ok";
    switch (e.action) {
      case "alert.firing": sub = s.timelineSub.firing(str(d.rule), s.explain.detector[str(d.detector)] ?? str(d.detector)); break;
      case "alert.resolved": tone = "mute"; sub = str(d.rule); break;
      case "incident.opened": sub = str(d.title); break;
      case "incident.resolved": tone = "mute"; sub = typeof d.duration_seconds === "number" ? s.timelineSub.duration(duration(d.duration_seconds)) : ""; break;
      case "incident.escalated": tone = "amber"; sub = s.timelineSub.escalated(s.severity[str(d.from)] ?? str(d.from), s.severity[str(d.to)] ?? str(d.to)); break;
      case "incident.watch_only": tone = "mute"; sub = d.watch_until ? s.timelineSub.watchUntil(clockHM(str(d.watch_until))) : ""; break;
      case "action.created": sub = s.timelineSub.created(str(d.playbook), str(d.risk)); break;
      case "action.awaiting_approval": tone = "amber"; sub = Array.isArray(d.plan) ? d.plan.map(String).join("; ") : typeof d.timeout_seconds === "number" ? s.timelineSub.timeout(d.timeout_seconds) : ""; break;
      case "action.approved": sub = str(d.decided_by) || e.actor_id || ""; break;
      case "action.rejected": tone = "mute"; sub = str(d.decided_by) || e.actor_id || ""; break;
      case "action.skipped": tone = "mute"; sub = s.actions.reason[str(d.reason)] ?? str(d.reason); break;
      case "action.succeeded": sub = d.post_check_passed === true ? s.timelineSub.postOk : ""; break;
      case "action.failed": tone = "red"; sub = str(d.error); break;
      case "action.expired": tone = "mute"; break;
      default: break;
    }
    out.push({ key: e.id, ts: e.ts, title: s.timelineTitle[e.action] ?? e.action, sub, tone, action: e.action, count: 1, tsEnd: null });
  }
  return collapseSkips(out);
}

/** Repeated "skipped (same reason)" rows say nothing new: they become ONE line at the first
 *  occurrence, with the count and the real first-last time range. */
export function collapseSkips(items: TimelineItem[]): TimelineItem[] {
  const first = new Map<string, TimelineItem>();
  const out: TimelineItem[] = [];
  for (const it of items) {
    if (it.action !== "action.skipped") { out.push(it); continue; }
    const seen = first.get(it.sub);
    if (!seen) { const copy = { ...it }; first.set(it.sub, copy); out.push(copy); continue; }
    seen.count += 1;
    seen.tsEnd = it.ts;
  }
  return out;
}
