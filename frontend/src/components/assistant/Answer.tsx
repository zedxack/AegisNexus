// One answer, live or stored: steps, provisional -> final text, citations (open = the data block),
// post-check lines, hypotheses, proposals and feedback.
import { useState, type FormEvent, type ReactNode } from "react";
import { Link } from "react-router";
import { useFeedback, useProposalDecision, type Feedback, type Proposal } from "../../api/assistant";
import { ApiError } from "../../api/client";
import { useAction, usePlaybooks, useServer } from "../../api/hooks";
import { useAuth } from "../../auth/auth";
import { argText, callText, checks, type AnswerView, type StepView } from "../../lib/assistant";
import { duration } from "../../lib/format";
import { canDecide } from "../../lib/roles";
import { s } from "../../strings";
import { Icon } from "../icons";
import { Chip, Dot } from "../ui";
import { DataBlock } from "./DataBlock";
import { SpeakButton } from "./Voice";

function Step({ x }: { x: StepView }) {
  const meta = [x.label, argText(x.args), x.rows ? `${x.rows}` : "", x.duplicate ? s.assistant.duplicate : "", x.auto ? s.assistant.auto : ""].filter(Boolean).join(" · ");
  return (
    <li>
      {x.running ? <span className="spinner" aria-hidden="true" /> : <span className={`tick ${x.failed || x.duplicate ? "warn" : ""}`} aria-hidden="true">{x.failed || x.duplicate ? <Icon.cross /> : <Icon.check />}</span>}
      <span><span className="mono">{x.tool}</span> <span className="args">{meta}</span></span>
    </li>
  );
}

export function Cites({ a }: { a: AnswerView }) {
  const [open, setOpen] = useState<string | null>(null);
  const ids = [...new Set([...a.citations, ...a.hypotheses.flatMap((h) => h.evidence.map((e) => e.block))])];
  if (!ids.length) return null;
  const step = a.steps.find((x) => x.blockId === open);
  return (
    <div className="stack" style={{ gap: 8 }}>
      <div className="row" role="group" aria-label={s.assistant.cites}>
        {ids.map((id) => {
          const call = a.steps.find((x) => x.blockId === id);
          return <button type="button" key={id} className="cite" aria-expanded={open === id} onClick={() => setOpen(open === id ? null : id)}>{id}{call ? ` · ${call.tool}` : ""}</button>;
        })}
      </div>
      {open && (
        <DataBlock key={open} title={s.assistant.citeTitle(open, step ? callText(step.tool, step.args) : "", step?.rows ?? null)}
          text={a.blocks[open] ?? s.assistant.citeMissing} />
      )}
    </div>
  );
}

export function Checks({ a }: { a: AnswerView }) {
  return <>{checks(a).map((c, i) => <div key={i} className={`verify tone-${c.tone}`}><Dot tone={c.tone} /><span>{c.text}</span></div>)}</>;
}

function ProposalCard({ p }: { p: Proposal }) {
  const { me } = useAuth();
  const mut = useProposalDecision();
  const playbooks = usePlaybooks();
  const action = useAction(p.action_id ?? mut.data?.action_id ?? undefined);
  const server = useServer(p.hostname);
  const res = mut.data;
  const status = res ? (res.status as Proposal["status"]) : p.status;
  const outcome = res?.outcome ?? p.outcome;
  const risk = res?.risk_level ?? action.data?.risk_level ?? playbooks.data?.find((x) => x.key === p.playbook_key)?.risk_level ?? "";
  const actionStatus = action.data?.status ?? res?.action_status;
  // the host's open incident is related only while the proposal still waits
  const incidentId = action.data?.incident_id ?? (status === "pending" ? server.data?.open_incident?.id : undefined);
  return (
    <section className="card warn" aria-label={s.assistant.proposal(risk)}>
      <div className="cardhead"><h2 className="tone-warn">{s.assistant.proposal(risk)}</h2><span className="st">{s.assistant.proposalStatus[status] ?? status}</span></div>
      <div className="mono">{p.playbook_key} → {p.hostname}</div>
      <p className="small mute">{p.reason}</p>
      {outcome && <p className="small">{s.assistant.outcome[outcome] ?? s.assistant.outcomeSkipped(s.actions.reason[outcome] ?? outcome)}{actionStatus ? `. ${s.assistant.actionState(s.actions.status[actionStatus] ?? actionStatus)}` : ""}</p>}
      <div className="row">
        {status === "pending" && canDecide(me?.role) && (
          <>
            <button type="button" className="btn primary" disabled={mut.isPending} onClick={() => mut.mutate({ id: p.id, verb: "accept" })}>{s.assistant.accept}</button>
            <button type="button" className="btn ghost" disabled={mut.isPending} onClick={() => mut.mutate({ id: p.id, verb: "reject" })}>{s.assistant.reject}</button>
          </>
        )}
        {incidentId && <Link className="btn" to={`/incidents/${incidentId}`}>{s.assistant.toIncident}</Link>}
        {action.data && <Link className="small" to={`/actions/${action.data.id}`}>{s.assistant.toAction}</Link>}
      </div>
      {status === "pending" && <p className="tiny dim">{canDecide(me?.role) ? s.assistant.proposalNote : s.assistant.proposalViewer}</p>}
      {/* the server note names API paths; the UI says the same in its own words */}
      {actionStatus === "pending_approval" && <p className="tiny dim">{s.assistant.awaitsApproval}</p>}
      {mut.isError && <div className="note crit" role="alert">{s.assistant.proposalFailed(mut.error instanceof ApiError ? mut.error.message : s.none)}</div>}
    </section>
  );
}

function FeedbackRow({ name, messageId, saved }: { name: string; messageId: string; saved: Feedback | null }) {
  const mut = useFeedback();
  const [wrong, setWrong] = useState(false);
  const [text, setText] = useState(saved?.correction ?? "");
  const rating = mut.isSuccess ? mut.variables.rating : saved?.rating;
  const k = mut.isSuccess ? mut.data.knowledge : null;
  const draftNote = k === "created" ? s.assistant.draftCreated : k === "updated" ? s.assistant.draftUpdated : k === "too_long" ? s.assistant.draftTooLong : k === "limit" ? s.assistant.draftLimit : "";
  const submit = (e: FormEvent): void => {
    e.preventDefault();
    mut.mutate({ message_id: messageId, rating: "down", ...(text.trim() ? { correction: text.trim() } : {}) }, { onSuccess: () => setWrong(false) });
  };
  return (
    <div className="stack" style={{ gap: 8, borderTop: "1px solid var(--line)", paddingTop: 10 }}>
      <div className="row">
        <button type="button" className="btn ghost" aria-pressed={rating === "up"} disabled={mut.isPending} onClick={() => { setWrong(false); mut.mutate({ message_id: messageId, rating: "up" }); }}><Icon.check />{s.assistant.useful}</button>
        <button type="button" className="btn ghost" aria-pressed={rating === "down"} aria-expanded={wrong} disabled={mut.isPending} onClick={() => setWrong((v) => !v)}><Icon.cross />{s.assistant.wrong}</button>
        <span className="tiny dim" role="status">{rating ? s.assistant.rated : ""}{draftNote ? ` ${draftNote}` : ""}</span>
      </div>
      {wrong && (
        <form className="stack" style={{ gap: 8 }} onSubmit={submit}>
          <div className="field">
            <label htmlFor={`fix-${messageId}`}>{s.assistant.correction}</label>
            <textarea id={`fix-${messageId}`} className="input" rows={3} maxLength={800} value={text} onChange={(e) => setText(e.target.value)} aria-describedby={`fixh-${messageId}`} />
            <span id={`fixh-${messageId}`} className="tiny dim">{s.assistant.correctionHint(name)}</span>
          </div>
          <div><button type="submit" className="btn" disabled={mut.isPending}>{s.assistant.send}</button></div>
        </form>
      )}
      {mut.isError && <div className="note crit" role="alert">{s.assistant.feedbackFailed}</div>}
    </div>
  );
}

export function Answer({ name, a, phase, proposals, feedback, voice = false, footer }: {
  name: string; a: AnswerView; phase?: "queued" | "started"; proposals: Proposal[]; feedback: Feedback | null; voice?: boolean; footer?: ReactNode;
}) {
  const waiting = a.provisional && phase !== undefined;
  const status = a.status && a.status !== "ok" ? s.assistant.status[a.status] ?? a.status : null;
  return (
    <article className="card answer" aria-label={name} aria-busy={waiting}>
      <div className="cardhead">
        <h2><span className="avatar" aria-hidden="true">{name.slice(0, 1)}</span>{name}<span className="exp">{s.assistant.experimental}</span>{status && <Chip tone="warn">{status}</Chip>}</h2>
        <span className="tiny dim">{!waiting && s.assistant.stepsMeta(a.totalS != null ? duration(a.totalS) : null, a.steps.length)}</span>
      </div>
      {waiting && <div className="verify" role="status"><span className="spinner" aria-hidden="true" /><span className="mute">{phase === "queued" ? s.assistant.queued : a.text ? s.assistant.writing : s.assistant.started}</span></div>}
      {a.steps.length > 0 && (
        <details open={waiting || undefined}>
          <summary className="small mute">{s.assistant.steps}</summary>
          <ol className="steps">{a.steps.map((x, i) => <Step key={`${x.n}-${x.tool}-${i}`} x={x} />)}</ol>
        </details>
      )}
      {a.text && <p className={`text ${a.provisional ? "provisional" : ""}`}>{a.text}</p>}
      {a.provisional && a.text && <p className="tiny dim">{s.assistant.provisional}</p>}
      {!a.provisional && (
        <>
          {(a.hypotheses.length > 0 || a.insufficient || a.missing.length > 0) && (
            <div className="stack" style={{ gap: 6 }}>
              {a.hypotheses.length > 0 && <h3 className="small">{s.assistant.hypotheses}</h3>}
              {a.hypotheses.map((h, i) => (
                <div className="note" key={i}>
                  <b>{s.assistant.causes[h.cause_class] ?? h.cause_class}</b> <span className="dim tiny">{s.assistant.confidence(s.assistant.confidenceNames[h.confidence] ?? h.confidence)}</span>
                  <ul className="bullets">{h.evidence.map((e, j) => <li key={j}>{e.fact} <span className="mono">[{e.block}]</span></li>)}</ul>
                </div>
              ))}
              {a.insufficient && <p className="small tone-warn">{s.assistant.insufficient}</p>}
              {a.missing.length > 0 && <p className="small mute">{s.assistant.missing}: {a.missing.join("; ")}</p>}
            </div>
          )}
          {voice && a.messageId && a.text && <div className="row"><SpeakButton messageId={a.messageId} /></div>}
          <Cites a={a} />
          <Checks a={a} />
          {proposals.map((p) => <ProposalCard key={p.id} p={p} />)}
          {a.messageId && <FeedbackRow key={a.messageId} name={name} messageId={a.messageId} saved={feedback} />}
        </>
      )}
      {footer}
    </article>
  );
}
