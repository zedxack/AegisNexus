import { useRef, useState, type KeyboardEvent } from "react";
import { ApiError } from "../api/client";
import { useKillSwitch } from "../api/hooks";
import type { Autoremediation, Role } from "../api/types";
import { killSwitchControl } from "../lib/roles";
import { s } from "../strings";
import { Led } from "./material";

/** Kill switch for auto-remediation on a steel panel: a lever under a red safety cover (admin only).
 *  effective = env AND db. Env=false is absolute: the switch is locked and says why. */
export function KillSwitch({ state, role }: { state: Autoremediation; role: Role | undefined }) {
  const mut = useKillSwitch();
  const [cover, setCover] = useState(false);
  const coverRef = useRef<HTMLButtonElement>(null);
  const shut = (): void => { setCover(false); coverRef.current?.focus(); }; // focus never falls to <body>
  const onEsc = (e: KeyboardEvent): void => { if (e.key === "Escape" && cover) { e.stopPropagation(); shut(); } };
  const ctl = killSwitchControl(role, state);
  const on = state.effective;
  const err = mut.error instanceof ApiError
    ? (mut.error.status === 409 ? s.protections.refused : s.protections.toggleFailed)
    : mut.isError ? s.protections.toggleFailed : null;
  const reason = ctl.kind === "locked" ? (ctl.reason === "env" ? s.protections.envForcedOff : s.protections.adminOnly) : null;

  return (
    <section className="steel" aria-label={s.protections.killSwitch}>
      <h2 className="plate">{s.protections.killSwitch}</h2>
      <div className="ks">
        <div className="stack" style={{ gap: 10 }}>
          <div className="state"><Led state={on ? "on" : "red"} lg /><span>{on ? s.protections.on : s.protections.off}</span></div>
          <span className="small" style={{ maxWidth: 230, lineHeight: 1.45 }}>{on ? s.killswitch.onHint : s.killswitch.offHint}</span>
        </div>
        {ctl.kind === "editable" ? (
          <div className="lever-box on-dark">
            <button ref={coverRef} type="button" className="redcover" onKeyDown={onEsc} aria-expanded={cover} aria-label={cover ? s.guard.close(s.protections.killSwitch) : s.killswitch.coverOpen(s.protections.killSwitch.toLowerCase())} onClick={() => setCover((v) => !v)}>
              <span aria-hidden="true">{cover ? "" : s.killswitch.coverText}</span>
            </button>
            <button type="button" className="lever" onKeyDown={onEsc} aria-pressed={state.db_enabled} disabled={!cover || mut.isPending}
              aria-label={s.protections.killSwitch}
              onClick={() => mut.mutate(ctl.next, { onSettled: shut })}>
              <span className="knob" aria-hidden="true" />
            </button>
          </div>
        ) : (
          <div className="lock-plate" role="img" aria-label={s.killswitch.locked}><span aria-hidden="true">{s.killswitch.lockedText}</span></div>
        )}
      </div>
      <span className="tiny">{reason ?? s.killswitch.adminNote}</span>
      {err && <div className="alertbox" role="alert">{err}</div>}
    </section>
  );
}
