import { useState } from "react";
import { ApiError } from "../api/client";
import { useKillSwitch } from "../api/hooks";
import type { Autoremediation, Role } from "../api/types";
import { killSwitchControl } from "../lib/roles";
import { s } from "../strings";
import { Chip, ConfirmDialog } from "./ui";

/** Kill switch for auto-remediation. effective = env AND db; admin only, behind a confirmation
 *  dialog. Env=false is absolute: nothing is offered and the reason is shown.
 *  `compact` is the header button: it is rendered only when this user may actually use it. */
export function KillSwitch({ state, role, compact = false }: { state: Autoremediation; role: Role | undefined; compact?: boolean }) {
  const mut = useKillSwitch();
  const [asking, setAsking] = useState(false);
  const ctl = killSwitchControl(role, state);
  const on = state.effective;
  const err = mut.error instanceof ApiError
    ? (mut.error.status === 409 ? s.protections.refused : s.protections.toggleFailed)
    : mut.isError ? s.protections.toggleFailed : null;
  const reason = ctl.kind === "locked" ? (ctl.reason === "env" ? s.protections.envForcedOff : s.protections.adminOnly) : null;

  const dialog = asking && ctl.kind === "editable" && (
    <ConfirmDialog
      title={ctl.next ? s.killswitch.confirmOnTitle : s.killswitch.confirmOffTitle}
      text={ctl.next ? s.killswitch.confirmOn : s.killswitch.confirmOff}
      confirm={s.killswitch.confirm} cancel={s.killswitch.cancel} danger={!ctl.next} busy={mut.isPending}
      onCancel={() => setAsking(false)}
      onConfirm={() => mut.mutate(ctl.next, { onSettled: () => setAsking(false) })}
    />
  );

  if (compact) {
    if (ctl.kind !== "editable") return null;
    return (
      <>
        <button type="button" className={`btn ${ctl.next ? "" : "danger"}`} onClick={() => setAsking(true)}>{s.killswitch.button}</button>
        {err && <span className="note crit" role="alert">{err}</span>}
        {dialog}
      </>
    );
  }
  return (
    <section className="card" aria-label={s.protections.killSwitch}>
      <div className="cardhead"><h2>{s.protections.killSwitch}</h2><Chip tone={on ? "ok" : "crit"}>{on ? s.protections.on : s.protections.off}</Chip></div>
      <p className="small mute">{on ? s.killswitch.onHint : s.killswitch.offHint}</p>
      {ctl.kind === "editable" && (
        <button type="button" className={`btn ${ctl.next ? "primary" : "danger"}`} onClick={() => setAsking(true)}>{ctl.next ? s.killswitch.turnOn : s.killswitch.turnOff}</button>
      )}
      <p className="tiny dim">{reason ?? s.killswitch.adminNote}</p>
      {err && <div className="note crit" role="alert">{err}</div>}
      {dialog}
    </section>
  );
}
