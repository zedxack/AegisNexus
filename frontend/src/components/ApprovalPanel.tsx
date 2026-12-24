import { useState } from "react";
import { ApiError } from "../api/client";
import { useAction, useDecision, usePlaybooks, type Verb } from "../api/hooks";
import type { ActionRow, DecisionResult, IncidentDetail } from "../api/types";
import { useAuth } from "../auth/auth";
import { age, clockHM, countdown, duration } from "../lib/format";
import { canDecide } from "../lib/roles";
import { actionState, type Tone } from "../lib/status";
import { s } from "../strings";
import { Chip, Dot, useNow } from "./ui";

const stepText = (st: { type: string; params: Record<string, unknown> }): string => {
  const p = Object.entries(st.params ?? {}).filter(([k]) => !k.startsWith("expect_")).map(([k, v]) => `${k}=${String(v)}`).join(", ");
  return p ? `${st.type} (${p})` : st.type;
};

/** The recommended action + approve (two steps: tick, then press) / watch / reject. The buttons
 *  call the SAME server path as Telegram (decide()); the role check only decides what to offer. */
export function ApprovalPanel({ detail }: { detail: IncidentDetail }) {
  const { me } = useAuth();
  const now = useNow();
  const mut = useDecision();
  const playbooks = usePlaybooks();
  const [last, setLast] = useState<{ id: string; verb: Verb; res: DecisionResult } | null>(null);
  const [checked, setChecked] = useState<string | null>(null); // the action id the tick belongs to

  const actions = detail.actions;
  const pending: ActionRow | undefined = actions.find((a) => a.status === "pending_approval");
  const shown: ActionRow | undefined = pending ?? actions.find((a) => last && a.id === last.id) ?? actions.find((a) => a.risk_level === "L3")
    ?? actions.find((a) => a.steps?.some((st) => st.type !== "diagnostics.collect")) ?? actions[0]; // a repair before a snapshot
  const full = useAction(shown?.id);

  if (!shown) {
    return <section className="card" aria-label={s.approval.recommended}><div className="cardhead"><h2>{s.approval.recommended}</h2></div><p className="small mute">{s.approval.none}</p></section>;
  }

  const pb = playbooks.data?.find((p) => p.key === shown.playbook_key);
  const decisionOpen = pending !== undefined && pending.phase === "approval" && canDecide(me?.role);
  const left = pending?.approval_expires_at ? (Date.parse(pending.approval_expires_at) - now) / 1000 : null;
  const expired = left != null && left <= 0;
  // An empty plan is "unknown", never "failed": the panel states only what the API returned.
  const planOk = full.data && full.data.plan.length > 0 ? full.data.plan.every((e) => e.status === "succeeded" || e.exit_code === 0) : null;
  const dry = pending ? (pending.phase === "dry_run" ? s.approval.dryNone : planOk === null ? s.none : planOk ? s.approval.dryOk : s.approval.dryFail) : null;

  // what exactly would happen, e.g. the process and its pid: the same lines as in the Telegram request
  const asked = pending && detail.timeline.find((e) => e.action === "action.awaiting_approval" && e.entity_id === pending.id)?.details?.plan;
  const effect = Array.isArray(asked) ? asked.map(String).join("; ") : null;

  const decidedHere = pending !== undefined && last?.id === pending.id;
  const busy = mut.isPending || decidedHere;
  const ticked = pending !== undefined && checked === pending.id;
  const go = (verb: Verb): void => {
    if (!pending || busy || (verb === "approve" && !ticked)) return;
    mut.mutate({ id: pending.id, verb }, { onSuccess: (res) => setLast({ id: pending.id, verb, res }) });
  };
  const ownError = mut.variables?.id === pending?.id;
  const errText = !ownError ? null : mut.error instanceof ApiError
    ? mut.error.status === 403 ? s.approval.forbidden : mut.error.status === 409 ? s.approval.conflict(mut.error.message) : s.approval.failed
    : mut.isError ? s.approval.failed : null;

  const decided = (): { text: string; sub: string; tone: Tone } => {
    if (last && last.id === shown.id) {
      const d = s.approval.decided;
      if (last.verb === "approve") return { text: d.approved, sub: d.approvedSub, tone: "ok" };
      if (last.verb === "watch") return { text: d.watch, sub: d.watchSub(last.res.watch_until ? clockHM(last.res.watch_until) : s.none), tone: "warn" };
      return { text: d.rejected, sub: d.rejectedSub, tone: "crit" };
    }
    const why = shown.reason ? (s.actions.reason[shown.reason] ?? shown.reason) : shown.decided_by ?? "";
    return { text: s.actions.status[shown.status] ?? shown.status, sub: `${why}${shown.finished_at ? `${why ? " · " : ""}${age(shown.finished_at, now)}` : ""}`, tone: actionState(shown).tone };
  };
  const dd = pending ? null : decided();

  return (
    <section className={`card ${pending ? "approval" : ""}`} aria-label={s.approval.recommended}>
      <div className="cardhead">
        <h2>{pending ? s.approval.head(shown.risk_level) : s.approval.recommended}</h2>
        {left != null && pending && <span className="timer" title={s.approval.timeLeft}><span className="sr-only">{s.approval.timeLeft}: </span>{expired ? s.approval.expiredShort : countdown(left)}</span>}
      </div>
      <div>
        <div className="title">{shown.playbook_name}</div>
        <div className="mono small mute">{shown.playbook_key}</div>
      </div>
      <div className="kv">
        <div><span>{s.approval.target}</span><span className="mono">{shown.hostname}</span></div>
        <div><span>{s.approval.risk}</span><span>{s.approval.riskText(shown.risk_level)}</span></div>
        <div><span>{s.approval.steps}</span><span className="mono">{(shown.steps ?? []).map(stepText).join("; ") || s.none}</span></div>
        {dry && <div><span>{s.approval.dryRun}</span><span><Chip tone={planOk ? "ok" : planOk === false ? "crit" : ""}>{dry}</Chip></span></div>}
        {effect && <div><span>{s.approval.effect}</span><b>{effect}</b></div>}
        <div><span>{s.approval.postCheck}</span><span>{pb?.definition.post_check?.within_seconds ? s.approval.postCheckText(duration(pb.definition.post_check.within_seconds)) : s.none}</span></div>
      </div>

      {pending ? (
        decisionOpen && !expired ? (
          <>
            <label className="check">
              <input type="checkbox" checked={ticked} disabled={busy} onChange={(e) => setChecked(e.target.checked ? pending.id : null)} />
              <span>{s.approval.confirm}</span>
            </label>
            <div className="btns">
              <button type="button" className="btn primary wide" disabled={!ticked || busy} onClick={() => go("approve")}>{mut.isPending && mut.variables?.verb === "approve" ? s.approval.working : s.approval.approve}</button>
              <button type="button" className="btn danger" disabled={busy} onClick={() => go("reject")}>{s.approval.reject}</button>
              <button type="button" className="btn ghost" disabled={busy} onClick={() => go("watch")}>{s.approval.watch}</button>
            </div>
          </>
        ) : (
          <div className="note">{pending.phase !== "approval" ? s.approval.dryNone : expired ? s.approval.expired : s.approval.viewerOnly}</div>
        )
      ) : dd && (
        <div className="verify" role="status"><Dot tone={dd.tone} /><span><b>{dd.text}</b>{dd.sub && <><br /><span className="mute">{dd.sub}</span></>}</span></div>
      )}
      {errText && <div className="note crit" role="alert">{errText}</div>}
      {pending && <p className="tiny dim">{s.approval.audit}</p>}
    </section>
  );
}
