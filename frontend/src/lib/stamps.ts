// Rubber-stamp wording + ink for action and incident states (pure; text lives in strings.ts).
import type { ActionRow, IncidentRow } from "../api/types";
import type { Ink } from "../components/material";
import { s } from "../strings";

const ACTION_INK: Record<string, Ink> = {
  succeeded: "ok", running: "ok", queued: "blue", pending_approval: "crit", failed: "crit",
  rejected: "crit", expired: "mute", skipped: "mute", cancelled: "mute",
};

export function actionStamp(a: Pick<ActionRow, "status" | "reason">): { text: string; ink: Ink } {
  const text = a.status === "skipped" && a.reason ? `${s.stamps.skipped} · ${s.actions.reason[a.reason] ?? a.reason}` : (s.stamps.action[a.status] ?? a.status);
  return { text, ink: ACTION_INK[a.status] ?? "mute" };
}

export function incidentStamp(i: Pick<IncidentRow, "status" | "pending_approvals">): { text: string; ink: Ink } {
  if (i.pending_approvals > 0) return { text: s.stamps.pending, ink: "crit" };
  if (i.status === "resolved") return { text: s.stamps.resolved, ink: "ok" };
  return { text: s.incidents.status[i.status] ?? i.status, ink: "warn" };
}
