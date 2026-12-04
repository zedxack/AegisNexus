import type { Role } from "../api/types";

const RANK: Record<Role, number> = { viewer: 1, operator: 2, admin: 3 };

/** The server enforces this too (403); the UI only decides what to offer. */
export function atLeast(role: Role | undefined, needed: Role): boolean {
  return role !== undefined && RANK[role] >= RANK[needed];
}
export const canDecide = (role: Role | undefined): boolean => atLeast(role, "operator");
export const canToggleKillSwitch = (role: Role | undefined): boolean => atLeast(role, "admin");

export type Toggle =
  | { kind: "editable"; next: boolean }
  | { kind: "locked"; reason: "role" | "env" };

/** What the kill-switch control may do. Env=false is absolute: switching ON is never offered, and
 *  every role is told WHY (the env lock wins over "admin only"). */
export function killSwitchControl(
  role: Role | undefined,
  state: { env_enabled: boolean; db_enabled: boolean; effective: boolean },
): Toggle {
  if (!state.env_enabled) return { kind: "locked", reason: "env" };
  if (!canToggleKillSwitch(role)) return { kind: "locked", reason: "role" };
  return { kind: "editable", next: !state.db_enabled };
}
