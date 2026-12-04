import { useState } from "react";
import { Link } from "react-router";
import { useActions, useIncident, useOverview, useSeries, useServers } from "../api/hooks";
import type { ActionRow, Kpi, ServerRow } from "../api/types";
import { ForecastCard } from "../components/ForecastCard";
import { LiveBar } from "../components/Layout";
import { SeriesChart } from "../components/SeriesChart";
import { ServerCard } from "../components/ServerCard";
import { Async, EmptyState, LoadingState, RiskChip, SeverityChip, usePageTitle, useNow } from "../components/ui";
import { age, clockTime, metricTitle, num, shortId, dateAndTime } from "../lib/format";
import { timelineItems } from "../lib/timeline";
import { s } from "../strings";

const RANGES = ["15m", "1h", "24h"] as const;

function kpiView(k: Kpi): { value: string; unit: string } | null {
  const v = k.value;
  if (v == null) return null;
  if (typeof v === "object") return { value: String(v.detected), unit: `/${v.n}` };
  return k.unit === "s" ? { value: num(v, 0), unit: ` ${s.units.s}` } : { value: num(v, 1), unit: k.unit };
}

function Kpis({ kpis }: { kpis: Kpi[] }) {
  if (!kpis.length) return <EmptyState title={s.overview.kpiEmpty} />;
  const sources = [...new Set(kpis.map((k) => k.source))].join(", ");
  return (
    <section aria-label={s.overview.kpiTitle} style={{ display: "grid", gap: 8 }}>
      <div className="grid g-kpi">
        {kpis.map((k) => {
          const v = kpiView(k);
          return (
            <div className="kpi" key={k.key}>
              <span className="small muted">{s.overview.kpi[k.key] ?? k.key}</span>
              <span className="v">{v ? <>{v.value}<small>{v.unit}</small></> : s.none}</span>
            </div>
          );
        })}
      </div>
      <p className="small muted">{s.overview.kpiNote(sources)}</p>
    </section>
  );
}

function Chart({ servers, range }: { servers: ServerRow[]; range: string }) {
  const overview = useOverview();
  const inc = overview.data?.active_incidents[0];
  const detail = useIncident(inc?.id ?? "");
  const memTop = [...servers].sort((a, b) => (b.metrics.mem.value ?? 0) - (a.metrics.mem.value ?? 0))[0];
  const sig = inc ? detail.data?.signal : null;
  const host = inc?.hostname ?? memTop?.hostname;
  const metric = sig?.metric ?? "mem.percent";
  const label = sig?.label ?? "";
  const q = useSeries(host, metric, label, range);
  const title = `${host ?? ""} · ${metricTitle(metric)}${label ? ` ${label}` : ""}`;
  return (
    <section className="card" aria-label={title}>
      <h2>{title}</h2>
      {!inc && <p className="sub">{s.overview.noIncidentChart}</p>}
      {host ? <Async q={q} rows={2}>{(d) => <SeriesChart series={d} title={title} />}</Async> : <LoadingState rows={2} />}
    </section>
  );
}

function ActiveIncident() {
  const overview = useOverview();
  const inc = overview.data?.active_incidents[0];
  const detail = useIncident(inc?.id ?? "");
  const now = useNow(30_000);
  if (!inc) return null;
  const items = detail.data ? timelineItems(detail.data.timeline).slice(-4) : [];
  const pending = overview.data?.pending_approvals.find((a) => a.incident_id === inc.id);
  return (
    <section className="card warn" aria-label={s.overview.activeIncident}>
      <div className="pagehead">
        <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
          <span className="small tone-warn">{s.overview.activeIncident} · #{shortId(inc.id)} · <SeverityChip severity={inc.severity} /></span>
          <h2 style={{ fontSize: 20 }}>{inc.hostname}: {inc.title}</h2>
        </div>
        <Link className="btn" to={`/incidents/${inc.id}`}>{s.overview.openIncident}</Link>
      </div>
      <ol className="steps">
        {items.map((it) => (
          <li key={it.key} className={it.tone === "amber" ? "amber" : ""}>
            <span className="mono small muted">{clockTime(it.ts)}</span>
            <span>{it.title}</span>
            <span className="small muted">{it.sub}</span>
          </li>
        ))}
      </ol>
      <p className="small muted">{age(inc.detected_at, now)}{pending ? ` · ${s.overview.pendingSuffix}` : ""}</p>
    </section>
  );
}

function RecentActions({ rows }: { rows: ActionRow[] }) {
  return (
    <section className="card" aria-label={s.overview.recentActions}>
      <h2>{s.overview.recentActions}</h2>
      <div className="tablewrap">
        <table>
          <thead><tr><th>{s.actions.cols.time}</th><th>{s.actions.cols.server}</th><th>{s.actions.cols.playbook}</th><th>{s.actions.cols.risk}</th><th>{s.actions.cols.status}</th></tr></thead>
          <tbody>
            {rows.map((a) => (
              <tr key={a.id}>
                <td className="mono muted">{dateAndTime(a.requested_at)}</td>
                <td>{a.hostname}</td>
                <td><Link to={`/actions/${a.id}`}>{a.playbook_key}</Link></td>
                <td><RiskChip level={a.risk_level} /></td>
                <td className={a.status === "succeeded" ? "tone-ok" : a.status === "failed" ? "tone-crit" : "muted"}>
                  {s.actions.status[a.status] ?? a.status}{a.reason ? ` · ${s.actions.reason[a.reason] ?? a.reason}` : ""}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

export function Overview() {
  usePageTitle(s.overview.title);
  const [range, setRange] = useState<(typeof RANGES)[number]>("1h");
  const overview = useOverview();
  const servers = useServers();
  const actions = useActions("");
  const now = useNow(30_000);

  return (
    <>
      <header className="pagehead">
        <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
          <LiveBar />
          <h1>
            {overview.data
              ? overview.data.fleet.total === 0 ? s.overview.title : s.overview.headline(overview.data.fleet.healthy, overview.data.fleet.total)
              : s.overview.title}
          </h1>
          {overview.data && (
            <p className="soft">
              {overview.data.active_incidents[0]
                ? `${s.overview.activeLine(overview.data.active_incidents[0].hostname, overview.data.active_incidents[0].title, age(overview.data.active_incidents[0].detected_at, now))}${overview.data.pending_approvals.length ? ` ${s.overview.pendingSuffix}` : ""}`
                : overview.data.fleet.total > 0 ? s.overview.allCalm : ""}
            </p>
          )}
        </div>
        <div className="seg" role="group" aria-label={s.overview.range}>
          {RANGES.map((r) => <button key={r} type="button" aria-pressed={range === r} onClick={() => setRange(r)}>{s.overview.ranges[r]}</button>)}
        </div>
      </header>

      <Async q={overview} rows={2}>{(o) => <Kpis kpis={o.kpis} />}</Async>

      <section aria-label={s.overview.serversTitle}>
        <Async q={servers} rows={3} isEmpty={(d) => d.length === 0}
          empty={<EmptyState title={s.overview.noServers} hint={s.overview.noServersHint} />}>
          {(list) => (
            <>
              <div className="grid g-srv">{list.map((x) => <ServerCard key={x.id} srv={x} />)}</div>
              <div className="row2" style={{ marginTop: 16 }}>
                <div className="a"><Chart servers={list} range={range} /></div>
                <div className="b"><ForecastCard servers={list} /></div>
              </div>
            </>
          )}
        </Async>
      </section>

      <ActiveIncident />

      <Async q={actions} rows={2} isEmpty={(d) => d.length === 0} empty={null}>
        {(rows) => <RecentActions rows={rows.slice(0, 6)} />}
      </Async>
    </>
  );
}
