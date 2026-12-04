import { Link, useSearchParams } from "react-router";
import { useIncidents } from "../api/hooks";
import { LiveBar } from "../components/Layout";
import { Async, EmptyState, SeverityChip, usePageTitle } from "../components/ui";
import { dateAndTime, shortId } from "../lib/format";
import { s } from "../strings";

export function Incidents() {
  usePageTitle(s.incidents.title);
  const [params, setParams] = useSearchParams();
  const status = params.get("status") ?? "";
  const q = useIncidents(status);
  return (
    <>
      <header className="pagehead">
        <div style={{ display: "grid", gap: 6 }}><LiveBar /><h1>{s.incidents.title}</h1></div>
        <div className="field" style={{ flexDirection: "row", alignItems: "center", gap: 8 }}>
          <label htmlFor="status" className="small muted">{s.incidents.filterStatus}</label>
          <select id="status" className="input" value={status} onChange={(e) => setParams(e.target.value ? { status: e.target.value } : {}, { replace: true })}>
            <option value="">{s.incidents.all}</option>
            {Object.entries(s.incidents.status).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
        </div>
      </header>
      <Async q={q} rows={4} isEmpty={(d) => d.length === 0} empty={<EmptyState title={s.incidents.empty} hint={s.incidents.emptyHint} />}>
        {(rows) => (
          <section className="card">
            <div className="tablewrap">
              <table>
                <thead><tr>
                  <th>{s.incidents.cols.id}</th><th>{s.incidents.cols.server}</th><th>{s.incidents.cols.title}</th><th>{s.incidents.cols.severity}</th>
                  <th>{s.incidents.cols.status}</th><th>{s.incidents.cols.detected}</th><th>{s.incidents.cols.alerts}</th>
                </tr></thead>
                <tbody>
                  {rows.map((i) => (
                    <tr key={i.id}>
                      <td className="mono"><Link to={`/incidents/${i.id}`} aria-label={`${s.incidents.open} #${shortId(i.id)}`}>#{shortId(i.id)}</Link></td>
                      <td>{i.hostname}</td>
                      <td style={{ minWidth: 220 }}>{i.title}{i.pending_approvals > 0 && <> <span className="chip warn">{s.incidents.pendingBadge(i.pending_approvals)}</span></>}</td>
                      <td><SeverityChip severity={i.severity} /></td>
                      <td>{s.incidents.status[i.status] ?? i.status}</td>
                      <td className="mono muted">{dateAndTime(i.detected_at)}</td>
                      <td className="mono">{i.alert_count}</td>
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
