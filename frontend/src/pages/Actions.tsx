import { Link, useParams, useSearchParams } from "react-router";
import { ApiError } from "../api/client";
import { useAction, useActions } from "../api/hooks";
import { LiveBar } from "../components/Layout";
import { Async, EmptyState, RiskChip, usePageTitle } from "../components/ui";
import { clockTime, dateAndTime } from "../lib/format";
import { s } from "../strings";

const tone = (st: string): string => (st === "succeeded" ? "tone-ok" : st === "failed" ? "tone-crit" : st === "pending_approval" ? "tone-warn" : "muted");

export function Actions() {
  usePageTitle(s.actions.title);
  const [params, setParams] = useSearchParams();
  const status = params.get("status") ?? "";
  const q = useActions(status);
  return (
    <>
      <header className="pagehead">
        <div style={{ display: "grid", gap: 6 }}><LiveBar /><h1>{s.actions.title}</h1></div>
        <div className="field" style={{ flexDirection: "row", alignItems: "center", gap: 8 }}>
          <label htmlFor="status" className="small muted">{s.actions.filterStatus}</label>
          <select id="status" className="input" value={status} onChange={(e) => setParams(e.target.value ? { status: e.target.value } : {}, { replace: true })}>
            <option value="">{s.actions.all}</option>
            {Object.entries(s.actions.status).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
        </div>
      </header>
      <Async q={q} rows={4} isEmpty={(d) => d.length === 0} empty={<EmptyState title={s.actions.empty} hint={s.actions.emptyHint} />}>
        {(rows) => (
          <section className="card">
            <div className="tablewrap">
              <table>
                <thead><tr><th>{s.actions.cols.time}</th><th>{s.actions.cols.server}</th><th>{s.actions.cols.playbook}</th><th>{s.actions.cols.risk}</th><th>{s.actions.cols.status}</th><th>{s.actions.cols.detail}</th></tr></thead>
                <tbody>
                  {rows.map((a) => (
                    <tr key={a.id}>
                      <td className="mono muted">{dateAndTime(a.requested_at)}</td>
                      <td>{a.hostname}</td>
                      <td><Link to={`/actions/${a.id}`}>{a.playbook_key}</Link></td>
                      <td><RiskChip level={a.risk_level} /></td>
                      <td className={tone(a.status)}>{s.actions.status[a.status] ?? a.status}</td>
                      <td className="muted">{a.reason ? (s.actions.reason[a.reason] ?? a.reason) : a.decided_by ?? ""}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        )}
      </Async>
    </>
  );
}

const json = (v: unknown): string => JSON.stringify(v, null, 2);

/** Scrollable code block: a labelled, focusable region so keyboard users can scroll it. */
const Pre = ({ label, children }: { label: string; children: string }) => (
  <pre className="pre" role="region" aria-label={label} tabIndex={0}>{children}</pre>
);

export function ActionPage() {
  const { id = "" } = useParams();
  usePageTitle(s.actions.detailTitle);
  const q = useAction(id);
  if (q.isError && q.error instanceof ApiError && (q.error.status === 404 || q.error.status === 422)) return <EmptyState title={s.actions.notFound} />;
  return (
    <>
      <Link className="back" to="/actions">{s.back}</Link>
      <Async q={q} rows={3}>
        {(a) => (
          <>
            <header className="pagehead"><div style={{ display: "grid", gap: 6 }}>
              <span className="small muted mono">{a.hostname} · {a.playbook_key}</span>
              <h1>{a.playbook_name}</h1>
            </div></header>
            <div className="card">
              <div className="kv">
                <div><span>{s.actions.cols.risk}</span><span><RiskChip level={a.risk_level} /></span></div>
                <div><span>{s.actions.cols.status}</span><span className={tone(a.status)}>{s.actions.status[a.status] ?? a.status}{a.reason ? ` · ${s.actions.reason[a.reason] ?? a.reason}` : ""}</span></div>
                <div><span>{s.actions.requested}</span><span className="mono">{dateAndTime(a.requested_at)}</span></div>
                <div><span>{s.actions.finished}</span><span className="mono">{a.finished_at ? clockTime(a.finished_at) : s.none}</span></div>
                <div><span>{s.actions.decidedBy}</span><span>{a.decided_by ?? s.none}</span></div>
                <div><span>{s.actions.postCheck}</span><span>{a.post_check_passed == null ? s.actions.postNone : a.post_check_passed ? s.actions.postOk : s.actions.postFail}</span></div>
              </div>
              {a.incident_id && <Link to={`/incidents/${a.incident_id}`}>{s.nav.incidents} →</Link>}
              {a.error && <div className="alertbox"><strong>{s.actions.error}:</strong> {a.error}</div>}
              {a.approval_text && <p className="soft">{a.approval_text}</p>}
              <h2 style={{ fontSize: 16 }}>{s.approval.steps}</h2>
              <Pre label={s.approval.steps}>{json(a.steps)}</Pre>
              {a.plan.length > 0 && <><h2 style={{ fontSize: 16 }}>{s.actions.plan}</h2><Pre label={s.actions.plan}>{json(a.plan)}</Pre></>}
              {a.output_json ? <><h2 style={{ fontSize: 16 }}>{s.actions.output}</h2><Pre label={s.actions.output}>{json(a.output_json)}</Pre></>
                : a.output ? <><h2 style={{ fontSize: 16 }}>{s.actions.output}</h2><Pre label={s.actions.output}>{a.output}</Pre></> : null}
            </div>
          </>
        )}
      </Async>
    </>
  );
}
