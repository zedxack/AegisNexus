import { Link, useParams, useSearchParams } from "react-router";
import { ApiError } from "../api/client";
import { useAction, useActions } from "../api/hooks";
import { Dymo, GreenbarPrintout, Ledger, Stamp } from "../components/material";
import { Async, EmptyState, RiskChip, usePageTitle } from "../components/ui";
import { clockTime, dateAndTime } from "../lib/format";
import { actionStamp } from "../lib/stamps";
import { s } from "../strings";

export function Actions() {
  usePageTitle(s.actions.title);
  const [params, setParams] = useSearchParams();
  const status = params.get("status") ?? "";
  const q = useActions(status);
  return (
    <>
      <section className="pagehead" aria-label={s.actions.title}>
        <div><h1>{s.actions.titleA} <em>{s.actions.titleB}</em></h1><p>{s.actions.sub}</p></div>
        <div className="field" style={{ flexDirection: "row", alignItems: "center", gap: 8 }}>
          <label htmlFor="status">{s.actions.filterStatus}</label>
          <select id="status" className="input" value={status} onChange={(e) => setParams(e.target.value ? { status: e.target.value } : {}, { replace: true })}>
            <option value="">{s.actions.all}</option>
            {Object.entries(s.actions.status).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
        </div>
      </section>
      <Async q={q} rows={4} isEmpty={(d) => d.length === 0} empty={<EmptyState title={s.actions.empty} hint={s.actions.emptyHint} />}>
        {(rows) => (
          <Ledger title={s.actions.ledger} note={s.actions.count(rows.length)}>
            <div className="scroll" role="region" aria-label={s.actions.ledger} tabIndex={0}>
              <table style={{ minWidth: 760 }}>
                <thead><tr><th>{s.actions.cols.time}</th><th>{s.actions.cols.server}</th><th>{s.actions.cols.playbook}</th><th>{s.actions.cols.risk}</th><th>{s.actions.cols.status}</th><th>{s.actions.cols.detail}</th></tr></thead>
                <tbody>
                  {rows.map((a, i) => {
                    const st = actionStamp(a);
                    return (
                      <tr key={a.id}>
                        <td>{dateAndTime(a.requested_at)}</td><td>{a.hostname}</td>
                        <td><Link to={`/actions/${a.id}`}>{a.playbook_key}</Link></td><td>{a.risk_level}</td>
                        <td><Stamp ink={st.ink} small rot={i % 2 ? "2deg" : "-2deg"}>{st.text}</Stamp></td>
                        <td className="small">{a.reason ? (s.actions.reason[a.reason] ?? a.reason) : a.decided_by ?? ""}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </Ledger>
        )}
      </Async>
    </>
  );
}

const json = (v: unknown): string => JSON.stringify(v, null, 2);

/** Scrollable printout: a labelled, focusable region so keyboard users can scroll it. */
const Pre = ({ label, children }: { label: string; children: string }) => (
  <GreenbarPrintout title={label.toUpperCase()}><pre role="region" aria-label={label} tabIndex={0}>{children}</pre></GreenbarPrintout>
);

export function ActionPage() {
  const { id = "" } = useParams();
  usePageTitle(s.actions.detailTitle);
  const q = useAction(id);
  if (q.isError && q.error instanceof ApiError && (q.error.status === 404 || q.error.status === 422)) return <EmptyState title={s.actions.notFound} />;
  return (
    <>
      <Link className="back" to="/actions">{s.actions.back}</Link>
      <Async q={q} rows={3}>
        {(a) => {
          const st = actionStamp(a);
          return (
            <>
              <section className="sheet" aria-label={s.actions.detailTitle}>
                <div className="sheet-body">
                  <div style={{ display: "flex", flexWrap: "wrap", gap: 12, alignItems: "center" }}><Dymo>{a.hostname}</Dymo><span className="type small muted">{a.playbook_key}</span><Stamp ink={st.ink}>{st.text}</Stamp></div>
                  <h1 className="serif" style={{ fontSize: 32 }}>{a.playbook_name}</h1>
                  <div className="kv">
                    <div><span>{s.actions.cols.risk}</span><span><RiskChip level={a.risk_level} /></span></div>
                    <div><span>{s.actions.cols.status}</span><span>{s.actions.status[a.status] ?? a.status}{a.reason ? ` · ${s.actions.reason[a.reason] ?? a.reason}` : ""}</span></div>
                    <div><span>{s.actions.requested}</span><span className="type">{dateAndTime(a.requested_at)}</span></div>
                    <div><span>{s.actions.finished}</span><span className="type">{a.finished_at ? clockTime(a.finished_at) : s.none}</span></div>
                    <div><span>{s.actions.decidedBy}</span><span>{a.decided_by ?? s.none}</span></div>
                    <div><span>{s.actions.postCheck}</span><span>{a.post_check_passed == null ? s.actions.postNone : a.post_check_passed ? s.actions.postOk : s.actions.postFail}</span></div>
                  </div>
                  {a.incident_id && <Link to={`/incidents/${a.incident_id}`}>{s.actions.toIncident}</Link>}
                  {a.error && <div className="alertbox"><strong>{s.actions.error}:</strong> {a.error}</div>}
                </div>
              </section>
              <Pre label={s.approval.steps}>{json(a.steps)}</Pre>
              {a.plan.length > 0 && <Pre label={s.actions.plan}>{json(a.plan)}</Pre>}
              {a.output_json ? <Pre label={s.actions.output}>{json(a.output_json)}</Pre> : a.output ? <Pre label={s.actions.output}>{a.output}</Pre> : null}
            </>
          );
        }}
      </Async>
    </>
  );
}
