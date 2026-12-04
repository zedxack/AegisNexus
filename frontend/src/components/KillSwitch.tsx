import { ApiError } from "../api/client";
import { useKillSwitch } from "../api/hooks";
import type { Autoremediation, Role } from "../api/types";
import { killSwitchControl } from "../lib/roles";
import { s } from "../strings";

/** Kill switch for auto-remediation. effective = env AND db. Env=false is absolute: the control is
 *  locked and says why (the server would answer 409 anyway). */
export function KillSwitch({ state, role, variant = "side" }: { state: Autoremediation; role: Role | undefined; variant?: "side" | "full" }) {
  const mut = useKillSwitch();
  const ctl = killSwitchControl(role, state);
  const label = state.effective ? s.protections.on : s.protections.off;
  const track = <span className={`track ${state.effective ? "on" : ""}`} aria-hidden="true"><span className="knob" /></span>;
  const err = mut.error instanceof ApiError
    ? (mut.error.status === 409 ? s.protections.refused : s.protections.toggleFailed)
    : mut.isError ? s.protections.toggleFailed : null;

  return (
    <div className="ks">
      <span className="small muted" id={`ks-${variant}`} aria-hidden={ctl.kind === "editable"}>{s.protections.killSwitch}</span>
      {ctl.kind === "editable" ? (
        <button type="button" className="ks-btn" aria-pressed={state.effective} aria-describedby={`ks-${variant}-hint`}
          disabled={mut.isPending} onClick={() => mut.mutate(ctl.next)}>
          <span><span className="sr-only">{s.protections.killSwitch}: </span>{label}</span>{track}
        </button>
      ) : (
        <div className="ks-btn" role="group" aria-labelledby={`ks-${variant}`} aria-describedby={`ks-${variant}-hint`} style={{ cursor: "default" }}>
          <span>{label}</span>{track}
        </div>
      )}
      <span className="small muted" id={`ks-${variant}-hint`} style={{ lineHeight: 1.4 }}>
        {ctl.kind === "locked" && ctl.reason === "env" ? s.protections.envForcedOff
          : ctl.kind === "locked" ? s.protections.adminOnly
          : s.protections.offHint}
      </span>
      {err && <div className="alertbox" role="alert">{err}</div>}
    </div>
  );
}
