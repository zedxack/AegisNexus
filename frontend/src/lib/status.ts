// Label + colour of action and incident states (pure; text lives in strings.ts). Colour never
// carries meaning alone: every tone comes with its label.
import type { ActionRow, Health, IncidentRow, Severity } from "../api/types";
import { s } from "../strings";

export type Tone = "ok" | "warn" | "crit" | "";

const ACTION_TONE: Record<string, Tone> = {
  succeeded: "ok", running: "ok", approved: "ok", pending_approval: "warn", failed: "crit", rejected: "crit",
};

export function actionState(a: Pick<ActionRow, "status" | "reason">): { text: string; tone: Tone } {
  const label = s.actions.status[a.status] ?? a.status;
  const text = a.status === "skipped" && a.reason ? `${label} · ${s.actions.reason[a.reason] ?? a.reason}` : label;
  return { text, tone: ACTION_TONE[a.status] ?? "" };
}

export function incidentState(i: Pick<IncidentRow, "status" | "pending_approvals">): { text: string; tone: Tone } {
  if (i.pending_approvals > 0) return { text: s.incidents.pending, tone: "warn" };
  if (i.status === "resolved") return { text: s.incidents.status.resolved as string, tone: "ok" };
  return { text: s.incidents.status[i.status] ?? i.status, tone: "crit" };
}

export function healthTone(h: Health | Severity | string): Tone {
  if (h === "healthy") return "ok";
  if (h === "warning" || h === "info" || h === "maintenance") return "warn";
  if (h === "critical" || h === "offline") return "crit";
  return "";
}

/** Server-card and meter thresholds of DESIGN.md s.5: >= 80 % warning, >= 90 % critical. */
export function loadTone(percent: number | null): Tone {
  if (percent == null) return "";
  return percent >= 90 ? "crit" : percent >= 80 ? "warn" : "";
}
