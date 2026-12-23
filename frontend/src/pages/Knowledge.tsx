import { type FormEvent, useState } from "react";
import { Link } from "react-router";
import { useAssistantStatus } from "../api/assistant";
import { ApiError } from "../api/client";
import { KNOWLEDGE_LIMITS, useDecideKnowledge, useKnowledge, useProposeKnowledge, useWithdrawKnowledge, type KnowledgeRow, type KnowledgeState } from "../api/knowledge";
import { useAuth } from "../auth/auth";
import { PageHead } from "../components/PageHead";
import { Async, Card, Chip, ConfirmDialog, EmptyState, usePageTitle } from "../components/ui";
import { dateAndTime } from "../lib/format";
import { atLeast } from "../lib/roles";
import { s } from "../strings";

type Pending = { row: KnowledgeRow; what: "approve" | "retire" | "withdraw" };

function ProposeForm() {
  const mut = useProposeKnowledge();
  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");
  const submit = (e: FormEvent): void => {
    e.preventDefault();
    mut.mutate({ title: title.trim(), body: body.trim() }, { onSuccess: () => { setTitle(""); setBody(""); } });
  };
  const k = s.knowledge;
  return (
    <Card title={k.proposeTitle}>
      <form className="stack" style={{ gap: 10 }} onSubmit={submit}>
        <div className="field">
          <label htmlFor="kn-title">{k.fieldTitle}</label>
          <input id="kn-title" className="input" maxLength={KNOWLEDGE_LIMITS.title} value={title} onChange={(e) => setTitle(e.target.value)} required />
        </div>
        <div className="field">
          <label htmlFor="kn-body">{k.fieldBody}</label>
          <textarea id="kn-body" className="input" rows={4} maxLength={KNOWLEDGE_LIMITS.body} value={body} onChange={(e) => setBody(e.target.value)} required minLength={3} />
          <span className="tiny dim">{k.chars(body.length, KNOWLEDGE_LIMITS.body)}</span>
        </div>
        <div className="row">
          <button type="submit" className="btn primary" disabled={mut.isPending}>{k.propose}</button>
          {mut.isSuccess && <span className="tiny dim" role="status">{k.proposed}</span>}
        </div>
        {mut.isError && <div className="note crit" role="alert">{k.failed(mut.error instanceof ApiError ? mut.error.message : s.none)}</div>}
      </form>
    </Card>
  );
}

function Entry({ row, admin, mine, onAsk }: { row: KnowledgeRow; admin: boolean; mine: boolean; onAsk: (p: Pending) => void }) {
  const k = s.knowledge;
  const tone = row.status === "approved" ? "ok" : row.status === "retired" ? "" : "warn";
  return (
    <article className="card" aria-label={row.title}>
      <div className="cardhead">
        <h2>{row.title}</h2>
        <span className="row"><Chip tone={tone}>{k.states[row.status]}</Chip><Chip tone="">{k.sources[row.source]}</Chip></span>
      </div>
      <p style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{row.body}</p>
      <p className="tiny dim">
        {k.by(row.created_by, dateAndTime(row.created_at))}
        {row.approved_by && row.approved_at && ` · ${k.approvedBy(row.approved_by, dateAndTime(row.approved_at))}`}
        {row.retired_by && row.retired_at && ` · ${k.retiredBy(row.retired_by, dateAndTime(row.retired_at))}`}
        {row.status === "approved" && !row.indexed && ` · ${k.indexedNo}`}
      </p>
      <div className="row">
        {admin && row.status === "draft" && <button type="button" className="btn primary" onClick={() => onAsk({ row, what: "approve" })}>{k.approve}</button>}
        {admin && row.status !== "retired" && <button type="button" className="btn ghost" onClick={() => onAsk({ row, what: "retire" })}>{k.retire}</button>}
        {row.status === "draft" && (admin || mine) && <button type="button" className="btn ghost" onClick={() => onAsk({ row, what: "withdraw" })}>{k.withdraw}</button>}
      </div>
    </article>
  );
}

export function Knowledge() {
  const status = useAssistantStatus();
  const name = status.data?.name ?? s.loading;
  usePageTitle(s.knowledge.title(name));
  const { me } = useAuth();
  const operator = atLeast(me?.role, "operator");
  const admin = atLeast(me?.role, "admin");
  const [state, setState] = useState<KnowledgeState | "">("");
  const q = useKnowledge(state);
  const decide = useDecideKnowledge();
  const withdraw = useWithdrawKnowledge();
  const [pending, setPending] = useState<Pending | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const k = s.knowledge;
  const busy = decide.isPending || withdraw.isPending;
  const texts = pending && {
    approve: [k.approveTitle, k.approveText, k.approve],
    retire: [k.retireTitle, k.retireText(name), k.retire],
    withdraw: [k.withdrawTitle, k.withdrawText, k.withdraw],
  }[pending.what];
  const run = (p: Pending): void => {
    setNotice(null);
    const done = { onSettled: () => setPending(null) };
    const fail = (e: unknown): void => setNotice(k.failed(e instanceof ApiError ? e.message : s.none));
    if (p.what === "withdraw") withdraw.mutate(p.row.id, { ...done, onError: fail });
    else decide.mutate({ id: p.row.id, verb: p.what, sha: p.row.text_sha256 }, { ...done, onError: fail, onSuccess: (r) => { if (p.what === "approve" && !r.indexed) setNotice(k.notIndexed); } });
  };
  return (
    <>
      <PageHead title={k.title(name)} sub={k.sub}>
        <Link className="btn ghost" to="/assistant">{k.back}</Link>
      </PageHead>
      {operator ? <ProposeForm /> : <p className="small mute">{k.viewerHint}</p>}
      {operator && (
        <div className="field" style={{ maxWidth: 240 }}>
          <label htmlFor="kn-state">{k.filter}</label>
          <select id="kn-state" className="input" value={state} onChange={(e) => setState(e.target.value as KnowledgeState | "")}>
            <option value="">{k.all}</option>
            {(["draft", "approved", "retired"] as const).map((x) => <option key={x} value={x}>{k.states[x]}</option>)}
          </select>
        </div>
      )}
      {notice && <div className="note warn" role="alert">{notice}</div>}
      <Async q={q} rows={3} isEmpty={(d) => d.length === 0} empty={<EmptyState title={k.empty} hint={operator ? k.emptyHint : undefined} />}>
        {(rows) => <div className="grid2">{rows.map((r) => <Entry key={r.id} row={r} admin={admin} mine={r.created_by === me?.username} onAsk={setPending} />)}</div>}
      </Async>
      {pending && texts && (
        <ConfirmDialog title={texts[0]!} text={`${texts[1]!} (${pending.row.title})`} confirm={texts[2]!} cancel={k.cancel} danger={pending.what !== "approve"}
          busy={busy} onCancel={() => setPending(null)} onConfirm={() => run(pending)} />
      )}
    </>
  );
}
