import { useState } from "react";
import { ApiError } from "../api/client";
import { useAction, useDecision, usePlaybooks, type Verb } from "../api/hooks";
import type { ActionRow, DecisionResult, IncidentDetail } from "../api/types";
import { useAuth } from "../auth/auth";
import { age, clockHM, countdown, duration } from "../lib/format";
import { canDecide } from "../lib/roles";
import { s } from "../strings";
import { GuardedButton } from "./GuardedButton";
import { Lcd, Led, type LedState } from "./material";
import { useMedia, useNow } from "./ui";

const stepText = (st: { type: string; params: Record<string, unknown> }): string => {
  const p = Object.entries(st.params ?? {}).filter(([k]) => !k.startsWith("expect_")).map(([k, v]) => `${k}=${String(v)}`).join(", ");
  return p ? `${st.type} (${p})` : st.type;
};

/** The recommended action on a steel plate + approve (guarded) / watch / reject. The buttons call
 *  the SAME server path as Telegram (decide()); the role check only decides what to offer. */
export function ApprovalPanel({ detail }: { detail: IncidentDetail }) {
  const { me } = useAuth();
  const now = useNow();
  const phone = useMedia("(max-width: 900px)");
  const mut = useDecision();
  const playbooks = usePlaybooks();
  const [last, setLast] = useState<{ id: string; verb: Verb; res: DecisionResult } | null>(null);

  const actions = detail.actions;
  const pending: ActionRow | undefined = actions.find((a) => a.status === "pending_approval");
  const shown: ActionRow | undefined = pending ?? actions.find((a) => last && a.id === last.id) ?? actions.find((a) => a.risk_level === "L3") ?? actions[0];
  const full = useAction(shown?.id);

  if (!shown) {
    return <section className="steel" aria-label={s.approval.recommended}><h2 className="plate">{s.approval.recommended}</h2><span className="small">{s.approval.none}</span></section>;
  }

  const pb = playbooks.data?.find((p) => p.key === shown.playbook_key);
  const decisionOpen = pending !== undefined && pending.phase === "approval" && canDecide(me?.role);
  const left = pending?.approval_expires_at ? (Date.parse(pending.approval_expires_at) - now) / 1000 : null;
  const expired = left != null && left <= 0;
  // An empty plan is "unknown", never "failed": the panel states only what the API returned.
  const planOk = full.data && full.data.plan.length > 0 ? full.data.plan.every((e) => e.status === "succeeded" || e.exit_code === 0) : null;
  const dry = pending ? (pending.phase === "dry_run" ? s.approval.dryNone : planOk === null ? s.none : planOk ? s.approval.dryOk : s.approval.dryFail) : null;
  const dryLed: LedState = planOk ? "on" : planOk === false ? "red" : "off";

  const decidedHere = pending !== undefined && last?.id === pending.id;
  const busy = mut.isPending || decidedHere;
  const go = (verb: Verb): void => {
    if (!pending || busy) return;
    mut.mutate({ id: pending.id, verb }, { onSuccess: (res) => setLast({ id: pending.id, verb, res }) });
  };
  const ownError = mut.variables?.id === pending?.id;
  const errText = !ownError ? null : mut.error instanceof ApiError
    ? mut.error.status === 403 ? s.approval.forbidden : mut.error.status === 409 ? s.approval.conflict(mut.error.message) : s.approval.failed
    : mut.isError ? s.approval.failed : null;

  const decided = (): { text: string; sub: string; led: LedState } => {
    if (last && last.id === shown.id) {
      const d = s.approval.decided;
      if (last.verb === "approve") return { text: d.approved, sub: d.approvedSub, led: "on" };
      if (last.verb === "watch") return { text: d.watch, sub: d.watchSub(last.res.watch_until ? clockHM(last.res.watch_until) : s.none), led: "amber" };
      return { text: d.rejected, sub: d.rejectedSub, led: "red" };
    }
    const label = s.actions.status[shown.status] ?? shown.status;
    const why = shown.reason ? (s.actions.reason[shown.reason] ?? shown.reason) : shown.decided_by ?? "";
    const led: LedState = shown.status === "succeeded" || shown.status === "running" ? "on" : shown.status === "failed" || shown.status === "rejected" ? "red" : "amber";
    return { text: label, sub: `${why}${shown.finished_at ? `${why ? " · " : ""}${age(shown.finished_at, now)}` : ""}`, led };
  };
  const dd = pending ? null : decided();

  return (
    <section className="steel" aria-label={s.approval.recommended}>
      <h2 className="plate desk-only" style={{ fontSize: 12, letterSpacing: "0.2em" }}>{s.approval.plate(shown.playbook_key)}</h2>
      {phone && (
        <div className="spread" style={{ alignItems: "center" }}>
          <span className="small">{s.approval.phoneMeta(shown.risk_level, dry)}</span>
          {left != null && pending && <Lcd amber>{expired ? s.approval.expiredShort : countdown(left)}</Lcd>}
        </div>
      )}
      <h3 className="serif" style={{ fontSize: phone ? 19 : 24, fontWeight: 700, color: "#1f2328", textAlign: phone ? "left" : "center" }}>{shown.playbook_name}</h3>
      <div className="wells desk-only">
        <div className="well"><span>{s.approval.risk}</span><span>{s.approval.riskText(shown.risk_level)}</span></div>
        {dry && <div className="well"><span>{s.approval.dryRun}</span><span style={{ display: "flex", alignItems: "center", gap: 6 }}><Led state={dryLed} />{dry}</span></div>}
        <div className="well"><span>{s.approval.steps}</span><span className="type" style={{ fontSize: 13 }}>{(shown.steps ?? []).map(stepText).join("; ") || s.none}</span></div>
        <div className="well"><span>{s.approval.postCheck}</span><span>{pb?.definition.post_check?.within_seconds ? s.approval.postCheckText(duration(pb.definition.post_check.within_seconds)) : s.none}</span></div>
      </div>
      {!phone && left != null && pending && (
        <div className="spread" style={{ alignItems: "center" }}>
          <span className="small">{s.approval.timeLeft}</span>
          <Lcd amber xl>{expired ? s.approval.expiredShort : countdown(left)}</Lcd>
        </div>
      )}

      {pending ? (
        decisionOpen && !expired ? (
          <>
            <GuardedButton label={phone ? s.approval.approveShort : s.approval.approve} busyLabel={s.approval.working} busy={busy} small={phone} onPress={() => go("approve")} />
            <div className="btnrow2">
              <button type="button" className="key" disabled={busy} onClick={() => go("watch")}>{phone ? s.approval.watchShort : s.approval.watch}</button>
              <button type="button" className="key red" disabled={busy} onClick={() => go("reject")}>{s.approval.reject}</button>
            </div>
          </>
        ) : (
          <div className="infobox">{pending.phase !== "approval" ? s.approval.dryNone : expired ? s.approval.expired : s.approval.viewerOnly}</div>
        )
      ) : dd && (
        <div className="decided" role="status">
          <Led state={dd.led} lg />
          <span className="stack" style={{ gap: 2 }}><span className="what">{dd.text}</span>{dd.sub && <span className="sub">{dd.sub}</span>}</span>
        </div>
      )}
      {errText && <div className="alertbox" role="alert">{errText}</div>}
      {pending && <span className="tiny desk-only" style={{ lineHeight: 1.45 }}>{s.approval.audit}</span>}
    </section>
  );
}
