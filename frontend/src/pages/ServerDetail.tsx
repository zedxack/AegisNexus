import { Link, Navigate, useParams, useSearchParams } from "react-router";
import { ApiError } from "../api/client";
import { isRealIface, isRealMount } from "../api/derived";
import { usePlaybooks, useSeries, useServer, useServers } from "../api/hooks";
import type { ServerDetail as Detail, ServerRow } from "../api/types";
import { ChartNotes, LineChart } from "../components/LineChart";
import { PageHead } from "../components/PageHead";
import { Async, Card, Dot, EmptyState, HealthChip, LoadingState, RiskChip, SeverityChip, usePageTitle, useNow } from "../components/ui";
import { age, clockTime, duration, labelled, metricValue, num, roleName } from "../lib/format";
import { healthTone } from "../lib/status";
import { s } from "../strings";

const RANGES = ["15m", "1h", "6h", "24h"] as const;
const PLOTTABLE = (m: string): boolean => m !== "service.up" && m !== "proc.count" && m !== "heartbeat";
type Latest = Detail["latest"][number];

/** Worst real mount / busiest interface: which label a small chart shows. */
function pickLabel(latest: Latest[], metric: string): string | null {
  const rows = latest.filter((m) => m.metric === metric && (metric === "disk.used_percent" ? isRealMount(m.label) : isRealIface(m.label)));
  if (!rows.length) return null;
  return [...rows].sort((a, b) => b.value - a.value)[0]?.label ?? null;
}

/** Small chart: latest value + expected value of the current baseline, band and static lines. */
function Mini({ host, name, metric, label, value, range }: { host: string; name: string; metric: string; label: string; value: number | null; range: string }) {
  const q = useSeries(host, metric, label, range);
  const full = label ? `${name} ${label}` : name;
  const expected = q.data?.band?.ready ? q.data.points[q.data.points.length - 1]?.band?.expected : undefined;
  return (
    <Card title={full} link={<span className="mono">{metricValue(metric, value)}</span>}>
      <Async q={q} rows={1}>{(sr) => <LineChart series={sr} title={full} compact height={80} />}</Async>
      <p className="tiny dim">{expected !== undefined ? s.server.expectedNow(metricValue(metric, expected)) : " "}</p>
    </Card>
  );
}

function Picker({ servers, current }: { servers: ServerRow[]; current: string }) {
  return (
    <nav className="row" aria-label={s.server.pick}>
      {servers.map((x) => (
        <Link key={x.id} className={`btn ${x.hostname === current ? "" : "ghost"}`} aria-current={x.hostname === current ? "page" : undefined} to={`/servers/${encodeURIComponent(x.hostname)}`}>
          <Dot tone={healthTone(x.health)} /><span className="mono">{x.hostname}</span><span className="sr-only">{s.health[x.health]}</span>
        </Link>
      ))}
    </nav>
  );
}

function Body({ d, hostname }: { d: Detail; hostname: string }) {
  const [params, setParams] = useSearchParams();
  const now = useNow();
  const playbooks = usePlaybooks();
  const srv = d.server;
  const options = d.latest.filter((m) => PLOTTABLE(m.metric) && !m.label.startsWith("/etc/"));
  const key = (m: string, l: string): string => `${m}|${l}`;
  const fallback = options.find((o) => o.metric === "cpu.percent") ?? options[0];
  const metric = params.get("metric") ?? fallback?.metric;
  const label = params.get("label") ?? (params.get("metric") ? "" : fallback?.label ?? "");
  const range = (RANGES as readonly string[]).includes(params.get("range") ?? "") ? (params.get("range") as string) : "1h";
  const q = useSeries(hostname, metric, label, range);
  const set = (next: Record<string, string>): void => setParams((p) => { const n = new URLSearchParams(p); for (const [k, v] of Object.entries(next)) n.set(k, v); return n; }, { replace: true });
  const title = metric ? labelled(metric, label) : "";
  const latest = (m: string, l: string | null): number | null => (l == null ? null : d.latest.find((x) => x.metric === m && x.label === l)?.value ?? null);
  const diskLabel = pickLabel(d.latest, "disk.used_percent");
  const netLabel = pickLabel(d.latest, "net.rx_bps");
  const services = d.latest.filter((m) => m.metric === "service.up");
  const matching = (playbooks.data ?? []).filter((p) => p.enabled && (!p.definition.applies_to_roles?.length || p.definition.applies_to_roles.includes(srv.role ?? "")));
  const fc = q.data?.forecast;

  return (
    <>
      {srv.auto_remediation_paused && <div className="note warn">{s.server.paused}{srv.auto_remediation_paused_reason ? ` — ${s.server.pausedWhy(srv.auto_remediation_paused_reason)}` : ""}</div>}
      <div className="cols main-aside">
        <Card label={s.server.series} title={title}
          link={<div className="seg" role="group" aria-label={s.server.range}>{RANGES.map((r) => <button key={r} type="button" aria-pressed={range === r} onClick={() => set({ range: r })}>{s.server.ranges[r]}</button>)}</div>}>
          <div className="row">
            <label htmlFor="metric-pick" className="small mute">{s.server.metricPicker}</label>
            <select id="metric-pick" className="input" value={metric ? key(metric, label) : ""} onChange={(e) => { const [m, l] = e.target.value.split("|"); set({ metric: m ?? "", label: l ?? "" }); }}>
              {options.map((o) => <option key={key(o.metric, o.label)} value={key(o.metric, o.label)}>{labelled(o.metric, o.label)}</option>)}
            </select>
          </div>
          {metric ? <Async q={q} rows={2}>{(sr) => <><LineChart series={sr} title={title} height={240} forecast={sr.forecast} /><ChartNotes series={sr} /></>}</Async> : <EmptyState title={s.chart.noPoints} />}
          {metric === "disk.used_percent" && q.data && (
            <p className="note">
              <b>{s.server.forecastTitle}: </b>
              {fc?.qualifies && fc.eta_seconds != null && fc.eta_at ? s.server.forecastEta(fc.limit_percent, clockTime(fc.eta_at), duration(fc.eta_seconds)) : s.server.forecastNo}
              {fc ? ` ${s.server.forecastBasis(num(fc.slope_pph, 1), fc.n, duration(fc.window_seconds))}` : ""}
            </p>
          )}
        </Card>
        <Card title={s.server.info}>
          <div className="kv">
            <div><span>{s.server.infoRole}</span><span>{[srv.display_name, roleName(srv.role)].filter(Boolean).join(" · ") || s.none}</span></div>
            <div><span>{s.server.infoOs}</span><span>{srv.os_info ?? s.none}</span></div>
            <div><span>{s.server.infoAgent}</span><span className="mono">{srv.agent_version ?? s.none}</span></div>
            <div><span>{s.server.infoIp}</span><span className="mono">{srv.ip_address ?? s.none}</span></div>
            <div><span>{s.server.infoStatus}</span><span>{s.serverStatus[srv.status] ?? srv.status}</span></div>
            <div><span>{s.server.infoSeen}</span><span>{age(srv.last_seen_at, now)}</span></div>
            <div><span>{s.server.infoAuto}</span><span className={srv.auto_remediation_paused ? "tone-warn" : ""}>{srv.auto_remediation_paused ? s.server.paused : s.server.autoOn}</span></div>
          </div>
        </Card>
      </div>

      <div className="grid3">
        <Mini host={hostname} name={s.channels.mem} metric="mem.percent" label="" value={latest("mem.percent", "")} range={range} />
        {diskLabel != null && <Mini host={hostname} name={s.channels.disk} metric="disk.used_percent" label={diskLabel} value={latest("disk.used_percent", diskLabel)} range={range} />}
        {netLabel != null && <Mini host={hostname} name={s.channels.net} metric="net.rx_bps" label={netLabel} value={latest("net.rx_bps", netLabel)} range={range} />}
      </div>

      <div className="cols two">
        <Card title={s.server.latest}>
          <div className="scroll" role="region" aria-label={s.server.latest} tabIndex={0}>
            <table style={{ minWidth: 420 }}>
              <thead><tr><th>{s.server.colMetric}</th><th>{s.server.colLabel}</th><th>{s.server.colValue}</th><th>{s.server.colAt}</th></tr></thead>
              <tbody>{d.latest.map((m) => <tr key={key(m.metric, m.label)}><td>{s.metricNames[m.metric] ?? m.metric}</td><td className="mono">{m.label || s.none}</td><td className="mono">{metricValue(m.metric, m.value)}</td><td className="mono dim">{clockTime(m.ts)}</td></tr>)}</tbody>
            </table>
          </div>
        </Card>
        <div className="stack">
          <Card title={s.server.firing}>
            {d.firing_alerts.length === 0 ? <p className="small mute">{s.server.noFiring}</p> : d.firing_alerts.map((a) => (
              <div className="row spread" key={a.id}>
                <span><span className="mono">{a.rule_key}</span><br /><span className="tiny dim">{s.explain.detector[a.detector] ?? a.detector} · {clockTime(a.started_at)}</span></span>
                <SeverityChip severity={a.severity} />
              </div>
            ))}
          </Card>
          <Card title={s.server.openIncident}>
            {d.open_incident
              ? <div className="row spread"><Link to={`/incidents/${d.open_incident.id}`}>{d.open_incident.title}</Link><SeverityChip severity={d.open_incident.severity} /></div>
              : <p className="small mute">{s.server.noIncident}</p>}
          </Card>
          <Card title={s.server.services}>
            {services.length === 0 ? <p className="small mute">{s.server.noServices}</p> : services.map((v) => (
              <div className="row spread" key={v.label}>
                <span className="row"><Dot tone={v.value >= 1 ? "ok" : "crit"} /><span className="mono">{v.label}</span></span>
                <span className={`st ${v.value >= 1 ? "tone-ok" : "tone-crit"}`}>{v.value >= 1 ? s.server.svcUp : s.server.svcDown}</span>
              </div>
            ))}
          </Card>
          <Card title={s.server.playbooks} link={<Link to="/playbooks">{s.nav.playbooks}</Link>}>
            {matching.length === 0 ? <p className="small mute">{s.server.noPlaybooks}</p> : matching.map((p) => (
              <div className="row spread" key={p.key}><span className="mono small">{p.key}</span><RiskChip level={p.risk_level} /></div>
            ))}
          </Card>
        </div>
      </div>
    </>
  );
}

export function ServerDetail() {
  const { hostname = "" } = useParams();
  usePageTitle(hostname ? s.server.title(hostname) : s.nav.servers);
  const servers = useServers();
  const q = useServer(hostname);
  const list = servers.data ?? [];
  if (!hostname) {
    if (servers.isPending) return <LoadingState rows={3} />;
    const first = list[0];
    return first ? <Navigate to={`/servers/${encodeURIComponent(first.hostname)}`} replace /> : <EmptyState title={s.overview.noServers} hint={s.overview.noServersHint} />;
  }
  return (
    <>
      <PageHead crumb={`${s.nav.servers} / ${hostname}`} title={<><span className="mono">{hostname}</span>{q.data && <HealthChip health={q.data.server.health} />}</>}>
        {list.length > 0 && <Picker servers={list} current={hostname} />}
      </PageHead>
      {q.isError && q.error instanceof ApiError && q.error.status === 404
        ? <EmptyState title={s.server.notFound} />
        : <Async q={q} rows={3}>{(d) => <Body key={hostname} d={d} hostname={hostname} />}</Async>}
    </>
  );
}
