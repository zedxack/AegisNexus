import { useState } from "react";
import { ApiError } from "../api/client";
import { useAction, useDecision, usePlaybooks, type Verb } from "../api/hooks";
import type { ActionRow, DecisionResult, IncidentDetail } from "../api/types";
import { useAuth } from "../auth/auth";
import { age, clockHM, duration } from "../lib/format";
import { canDecide } from "../lib/roles";
import { s } from "../strings";
import { RiskChip, useMedia, useNow } from "./ui";

const stepText = (st: { type: string; params: Record<string, unknown> }): string => {
  const p = Object.entries(st.params ?? {}).filter(([k]) => !k.startsWith("expect_")).map(([k, v]) => `${k}=${String(v)}`).join(", ");
  return p ? `${st.type} (${p})` : st.type;
};

/** The recommended action + approve / watch / reject. The buttons call the SAME server path as
 *  Telegram (decide()); the role check here only decides what to offer, the API enforces it. */
export function ApprovalPanel({ detail }: { detail: IncidentDetail }) {
  const { me } = useAuth();
  const now = useNow();
  const phone = useMedia("(max-width: 640px)");
  const mut = useDecision();
  const playbooks = usePlaybooks();
  const [last, setLast] = useState<{ id: string; verb: Verb; res: DecisionResult } | null>(null);

  const actions = detail.actions;
  const pending: ActionRow | undefined = actions.find((a) => a.status === "pending_approval");
  const shown: ActionRow | undefined = pending ?? actions.find((a) => last && a.id === last.id) ?? actions.find((a) => a.risk_level === "L3") ?? actions[0];
  const full = useAction(shown?.id);

  if (!shown) {
    return <section className="apanel done" aria-label={s.approval.recommended}><span className="muted">{s.approval.none}</span></section>;
  }

  const pb = playbooks.data?.find((p) => p.key === shown.playbook_key);
  const decisionOpen = pending !== undefined && pending.phase === "approval" && canDecide(me?.role);
  const expired = pending?.approval_expires_at ? Date.parse(pending.approval_expires_at) <= now : false;
  // An empty plan is "unknown", never "failed": the panel states only what the API returned.
  const planOk = full.data && full.data.plan.length > 0 ? full.data.plan.every((e) => e.status === "succeeded" || e.exit_code === 0) : null;
  const dry = pending
    ? (pending.phase === "dry_run" ? s.approval.dryNone : planOk === null ? s.none : planOk ? s.approval.dryOk : s.approval.dryFail)
    : null;

  const go = (verb: Verb): void => {
    if (!pending || busy) return;
    mut.mutate({ id: pending.id, verb }, { onSuccess: (res) => setLast({ id: pending.id, verb, res }) });
  };
  // The POST has returned but the refetch may still show the row as pending: never offer a second
  // decision for the same action, and only show an error that belongs to the action on screen.
  const decidedHere = pending !== undefined && last?.id === pending.id;
  const busy = mut.isPending || decidedHere;
  const ownError = mut.variables?.id === pending?.id;
  const errText = !ownError ? null : mut.error instanceof ApiError
    ? mut.error.status === 403 ? s.approval.forbidden : mut.error.status === 409 ? s.approval.conflict(mut.error.message) : s.approval.failed
    : mut.isError ? s.approval.failed : null;

  const decided = (): { text: string; sub: string; tone: string } => {
    if (last && last.id === shown.id) {
      const d = s.approval.decided;
      if (last.verb === "approve") return { text: d.approved, sub: d.approvedSub, tone: "tone-ok" };
      if (last.verb === "watch") return { text: d.watch, sub: d.watchSub(last.res.watch_until ? clockHM(last.res.watch_until) : "—"), tone: "" };
      return { text: d.rejected, sub: d.rejectedSub, tone: "" };
    }
    const label = s.actions.status[shown.status] ?? shown.status;
    const why = shown.reason ? (s.actions.reason[shown.reason] ?? shown.reason) : shown.decided_by ? shown.decided_by : "";
    return { text: label, sub: why, tone: shown.status === "succeeded" || shown.status === "running" ? "tone-ok" : "" };
  };

  return (
    <section className={`apanel ${pending ? "" : "done"}`} aria-label={s.approval.recommended}>
      <span className="small muted desk-only">{s.approval.playbook(`${shown.playbook_key}`)}</span>
      <div className="pair small muted phone-only">
        <span>{s.approval.phoneMeta(shown.risk_level)}</span>
        {dry && <span>{s.approval.dryRun} · {dry}</span>}
      </div>
      <h2>{shown.playbook_name}</h2>
      {full.data?.approval_text && <p className="approval-text">{full.data.approval_text}</p>}
      <div className="kv">
        <div><span>{s.approval.risk}</span><span><RiskChip level={shown.risk_level} /> {s.approval.riskText(shown.risk_level).split(" · ")[1] ?? ""}</span></div>
        {dry && <div><span>{s.approval.dryRun}</span><span className={planOk ? "tone-ok" : ""}>{dry}</span></div>}
        <div><span>{s.approval.steps}</span><span className="mono">{(shown.steps ?? []).map(stepText).join("; ") || s.none}</span></div>
        {pending?.approval_expires_at && (
          <div><span>{s.approval.expiresIn}</span><span className="mono">{expired ? s.approval.expired : duration((Date.parse(pending.approval_expires_at) - now) / 1000)}</span></div>
        )}
        {pb?.definition.post_check?.within_seconds && (
          <div><span>{s.approval.postCheck}</span><span>{s.approval.postCheckText(duration(pb.definition.post_check.within_seconds))}</span></div>
        )}
      </div>

      {pending ? (
        decisionOpen && !expired ? (
          <div className="btnrow">
            <button type="button" className="btn primary lg" disabled={busy} onClick={() => go("approve")}>
              {mut.isPending ? s.approval.working : phone ? s.approval.approveShort : s.approval.approve}
            </button>
            <div className="two">
              <button type="button" className="btn" disabled={busy} onClick={() => go("watch")}>{phone ? s.approval.watchShort : s.approval.watch}</button>
              <button type="button" className="btn" disabled={busy} onClick={() => go("reject")}>{s.approval.reject}</button>
            </div>
          </div>
        ) : (
          <div className="infobox">
            {pending.phase !== "approval" ? s.approval.dryNone : expired ? s.approval.expired : s.approval.viewerOnly}
          </div>
        )
      ) : (
        <div className="decided" role="status">
          <span className={decided().tone} style={{ fontWeight: 500 }}>{decided().text}</span>
          <span className="small muted">{decided().sub}{shown.finished_at ? ` · ${age(shown.finished_at, now)}` : ""}</span>
        </div>
      )}
      {errText && <div className="alertbox" role="alert">{errText}</div>}
      {pending && <span className="small muted audit-note" style={{ lineHeight: 1.45 }}>{s.approval.audit}</span>}
    </section>
  );
}
