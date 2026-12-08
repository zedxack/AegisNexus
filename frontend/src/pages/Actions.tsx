import { Link, useParams, useSearchParams } from "react-router";
import { ApiError } from "../api/client";
import { useAction, useActions } from "../api/hooks";
import { PageHead } from "../components/PageHead";
import { Async, Card, Chip, EmptyState, RiskChip, usePageTitle } from "../components/ui";
import { clockTime, dateAndTime } from "../lib/format";
import { actionState } from "../lib/status";
import { s } from "../strings";

export function Actions() {
  usePageTitle(s.actions.title);
  const [params, setParams] = useSearchParams();
  const status = params.get("status") ?? "";
  const q = useActions(status);
  return (
    <>
      <PageHead title={s.actions.title} sub={s.actions.sub}>
        <label htmlFor="status" className="small mute">{s.actions.filterStatus}</label>
        <select id="status" className="input" value={status} onChange={(e) => setParams(e.target.value ? { status: e.target.value } : {}, { replace: true })}>
          <option value="">{s.actions.all}</option>
          {Object.entries(s.actions.status).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select>
      </PageHead>
      <Async q={q} rows={4} isEmpty={(d) => d.length === 0} empty={<EmptyState title={s.actions.empty} hint={s.actions.emptyHint} />}>
        {(rows) => (
          <Card title={s.actions.ledger} link={<span className="st">{s.actions.count(rows.length)}</span>}>
            <div className="scroll" role="region" aria-label={s.actions.ledger} tabIndex={0}>
              <table style={{ minWidth: 760 }}>
                <thead><tr><th>{s.actions.cols.time}</th><th>{s.actions.cols.server}</th><th>{s.actions.cols.playbook}</th><th>{s.actions.cols.risk}</th><th>{s.actions.cols.status}</th><th>{s.actions.cols.detail}</th></tr></thead>
                <tbody>
                  {rows.map((a) => {
                    const st = actionState(a);
                    return (
                      <tr key={a.id}>
                        <td className="mono">{dateAndTime(a.requested_at)}</td><td className="mono">{a.hostname}</td>
                        <td className="mono"><Link to={`/actions/${a.id}`}>{a.playbook_key}</Link></td><td><RiskChip level={a.risk_level} /></td>
                        <td><Chip tone={st.tone}>{st.text}</Chip></td>
                        <td className="small mute">{a.reason ? (s.actions.reason[a.reason] ?? a.reason) : a.decided_by ?? ""}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </Card>
        )}
      </Async>
    </>
  );
}

const json = (v: unknown): string => JSON.stringify(v, null, 2);

/** Scrollable block: a labelled, focusable region so keyboard users can scroll it. */
const Pre = ({ label, children }: { label: string; children: string }) => (
  <Card title={label}><pre className="block" role="region" aria-label={label} tabIndex={0}>{children}</pre></Card>
);

export function ActionPage() {
  const { id = "" } = useParams();
  usePageTitle(s.actions.detailTitle);
  const q = useAction(id);
  if (q.isError && q.error instanceof ApiError && (q.error.status === 404 || q.error.status === 422)) return <EmptyState title={s.actions.notFound} />;
  const a = q.data;
  const st = a ? actionState(a) : null;
  return (
    <>
      <PageHead crumb={<><Link to="/actions">{s.actions.title}</Link> / {a?.playbook_key ?? s.none}</>} title={a?.playbook_name ?? s.actions.detailTitle}>
        {st && <Chip tone={st.tone}>{st.text}</Chip>}
      </PageHead>
      <Async q={q} rows={3}>
        {(d) => (
          <>
            <Card title={s.actions.detailTitle}>
              <div className="kv">
                <div><span>{s.actions.cols.server}</span><span className="mono">{d.hostname}</span></div>
                <div><span>{s.actions.cols.risk}</span><span><RiskChip level={d.risk_level} /></span></div>
                <div><span>{s.actions.cols.status}</span><span>{s.actions.status[d.status] ?? d.status}{d.reason ? ` · ${s.actions.reason[d.reason] ?? d.reason}` : ""}</span></div>
                <div><span>{s.actions.requested}</span><span className="mono">{dateAndTime(d.requested_at)}</span></div>
                <div><span>{s.actions.finished}</span><span className="mono">{d.finished_at ? clockTime(d.finished_at) : s.none}</span></div>
                <div><span>{s.actions.decidedBy}</span><span>{d.decided_by ?? s.none}</span></div>
                <div><span>{s.actions.postCheck}</span><span>{d.post_check_passed == null ? s.actions.postNone : d.post_check_passed ? s.actions.postOk : s.actions.postFail}</span></div>
              </div>
              {d.incident_id && <p><Link to={`/incidents/${d.incident_id}`}>{s.actions.toIncident}</Link></p>}
              {d.error && <div className="note crit"><b>{s.actions.error}:</b> {d.error}</div>}
            </Card>
            <Pre label={s.approval.steps}>{json(d.steps)}</Pre>
            {d.plan.length > 0 && <Pre label={s.actions.plan}>{json(d.plan)}</Pre>}
            {d.output_json ? <Pre label={s.actions.output}>{json(d.output_json)}</Pre> : d.output ? <Pre label={s.actions.output}>{d.output}</Pre> : null}
          </>
        )}
      </Async>
    </>
  );
}
