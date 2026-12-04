import { Link, useParams, useSearchParams } from "react-router";
import { useSeries, useServer } from "../api/hooks";
import { ApiError } from "../api/client";
import type { ServerDetail as Detail } from "../api/types";
import { LiveBar } from "../components/Layout";
import { SeriesChart } from "../components/SeriesChart";
import { Async, EmptyState, HealthChip, SeverityChip, usePageTitle, useNow } from "../components/ui";
import { age, clockTime, duration, labelled, metricValue, num } from "../lib/format";
import { s } from "../strings";

const RANGES = ["15m", "1h", "6h", "24h"] as const;
const PLOTTABLE = (m: string): boolean => m !== "service.up" && m !== "proc.count" && m !== "heartbeat";

function Body({ d, hostname }: { d: Detail; hostname: string }) {
  const [params, setParams] = useSearchParams();
  const now = useNow();
  const options = d.latest.filter((m) => PLOTTABLE(m.metric) && !m.label.startsWith("/etc/"));
  const key = (m: string, l: string): string => `${m}|${l}`;
  const fallback = options.find((o) => o.metric === "mem.percent") ?? options[0];
  const metric = params.get("metric") ?? fallback?.metric;
  const label = params.get("label") ?? (params.get("metric") ? "" : fallback?.label ?? "");
  const range = (RANGES as readonly string[]).includes(params.get("range") ?? "") ? (params.get("range") as string) : "1h";
  const q = useSeries(hostname, metric, label, range);
  const set = (next: Record<string, string>): void => setParams((p) => { const n = new URLSearchParams(p); for (const [k, v] of Object.entries(next)) n.set(k, v); return n; }, { replace: true });
  const title = metric ? labelled(metric, label) : "";
  const srv = d.server;

  return (
    <>
      <header className="pagehead">
        <div style={{ display: "grid", gap: 6 }}>
          <LiveBar />
          <h1>{srv.hostname} <span style={{ verticalAlign: "middle" }}><HealthChip health={srv.health} /></span></h1>
          <p className="soft">{[srv.display_name, srv.role].filter(Boolean).join(" · ")}</p>
        </div>
      </header>

      <div className="grid g-kpi">
        <div className="kpi"><span className="small muted">{s.server.status}</span><span className="mono" style={{ fontSize: 18 }}>{s.serverStatus[srv.status] ?? srv.status}</span></div>
        <div className="kpi"><span className="small muted">{s.server.lastSeen}</span><span className="mono" style={{ fontSize: 18 }}>{age(srv.last_seen_at, now)}</span></div>
        <div className="kpi"><span className="small muted">{s.server.agent}</span><span className="mono" style={{ fontSize: 18 }}>{srv.agent_version ?? s.none}</span></div>
        <div className="kpi"><span className="small muted">{s.server.ip}</span><span className="mono" style={{ fontSize: 18 }}>{srv.ip_address ?? s.none}</span></div>
      </div>
      {srv.auto_remediation_paused && <div className="infobox tone-warn">{s.server.paused}{srv.auto_remediation_paused_reason ? ` — ${s.server.pausedWhy(srv.auto_remediation_paused_reason)}` : ""}</div>}

      <section className="card" aria-label={s.server.series}>
        <div className="pagehead">
          <h2>{title}</h2>
          <div style={{ display: "flex", gap: 10, flexWrap: "wrap" }}>
            <div className="field" style={{ flexDirection: "row", alignItems: "center", gap: 8 }}>
              <label htmlFor="metric-pick" className="small muted">{s.server.metricPicker}</label>
              <select id="metric-pick" className="input" value={metric ? key(metric, label) : ""} onChange={(e) => { const [m, l] = e.target.value.split("|"); set({ metric: m ?? "", label: l ?? "" }); }}>
                {options.map((o) => <option key={key(o.metric, o.label)} value={key(o.metric, o.label)}>{labelled(o.metric, o.label)}</option>)}
              </select>
            </div>
            <div className="seg" role="group" aria-label={s.overview.range}>
              {RANGES.map((r) => <button key={r} type="button" aria-pressed={range === r} onClick={() => set({ range: r })}>{s.overview.ranges[r]}</button>)}
            </div>
          </div>
        </div>
        {metric ? <Async q={q} rows={2}>{(sr) => <SeriesChart series={sr} title={title} height={260} forecast={sr.forecast} />}</Async> : <EmptyState title={s.chart.noPoints} />}
      </section>

      {metric === "disk.used_percent" && (
        <Async q={q} rows={1}>
          {(sr) => {
            const f = sr.forecast;
            return (
              <section className="card" aria-label={s.server.forecastTitle}>
                <h2>{s.server.forecastTitle} · {label}</h2>
                {f?.qualifies && f.eta_seconds != null && f.eta_at ? (
                  <p>{s.server.forecastEta(f.limit_percent, `${clockTime(f.eta_at)}`, duration(f.eta_seconds))}</p>
                ) : <p className="soft">{s.server.forecastNo}</p>}
                {f && <p className="note-line">{s.server.forecastBasis(num(f.slope_pph, 1), f.n, duration(f.window_seconds))}</p>}
              </section>
            );
          }}
        </Async>
      )}
      {metric && metric !== "disk.used_percent" && <p className="note-line">{s.server.forecastOnlyDisk}</p>}

      <div className="row2">
        <section className="card a" aria-label={s.server.firing}>
          <h2>{s.server.firing}</h2>
          {d.firing_alerts.length === 0 ? <p className="soft">{s.server.noFiring}</p> : (
            <div className="tablewrap"><table><tbody>
              {d.firing_alerts.map((a) => (
                <tr key={a.id}><td className="mono">{a.rule_key}</td><td><SeverityChip severity={a.severity} /></td><td>{a.message}</td><td className="mono muted">{clockTime(a.started_at)}</td></tr>
              ))}
            </tbody></table></div>
          )}
          <h3 style={{ fontSize: 15 }}>{s.server.openIncident}</h3>
          {d.open_incident
            ? <p><Link to={`/incidents/${d.open_incident.id}`}>{d.open_incident.title}</Link> · <SeverityChip severity={d.open_incident.severity} /></p>
            : <p className="soft">{s.server.noIncident}</p>}
        </section>
        <section className="card b" aria-label={s.server.latest}>
          <h2>{s.server.latest}</h2>
          <div className="tablewrap"><table><tbody>
            {d.latest.map((m) => <tr key={key(m.metric, m.label)}><td>{labelled(m.metric, m.label)}</td><td className="mono">{metricValue(m.metric, m.value)}</td></tr>)}
          </tbody></table></div>
        </section>
      </div>
    </>
  );
}

export function ServerDetail() {
  const { hostname = "" } = useParams();
  usePageTitle(s.server.title(hostname));
  const q = useServer(hostname);
  return (
    <>
      <Link className="back" to="/">{s.server.backToOverview}</Link>
      {q.isError && q.error instanceof ApiError && q.error.status === 404
        ? <EmptyState title={s.server.notFound} />
        : <Async q={q} rows={3}>{(d) => <Body d={d} hostname={hostname} />}</Async>}
    </>
  );
}
