import { Link, Navigate, useNavigate, useParams, useSearchParams } from "react-router";
import { ApiError } from "../api/client";
import { isRealIface, isRealMount } from "../api/derived";
import { useSeries, useServer, useServers } from "../api/hooks";
import type { ServerDetail as Detail, Series, ServerRow } from "../api/types";
import { AnalogGauge } from "../components/AnalogGauge";
import { Dymo, GreenbarPrintout, Led } from "../components/material";
import { Oscilloscope, ScopeNotes } from "../components/Oscilloscope";
import { alertLed, TALKING_S } from "../components/RackUnit";
import { Async, EmptyState, HealthChip, LoadingState, SeverityChip, usePageTitle, useNow } from "../components/ui";
import { age, clockTime, duration, labelled, metricValue, num, roleName } from "../lib/format";
import { niceMax, scaleTicks, type GaugeScale } from "../lib/gauge";
import { s } from "../strings";

const RANGES = ["15m", "1h", "6h", "24h"] as const;
const PLOTTABLE = (m: string): boolean => m !== "service.up" && m !== "proc.count" && m !== "heartbeat";
type Latest = Detail["latest"][number];

/** Worst real mount / busiest interface: which label a dial shows. */
function pickLabel(latest: Latest[], metric: string): string | null {
  const rows = latest.filter((m) => m.metric === metric && (metric === "disk.used_percent" ? isRealMount(m.label) : isRealIface(m.label)));
  if (!rows.length) return null;
  return [...rows].sort((a, b) => b.value - a.value)[0]?.label ?? null;
}

function unitScale(max: number): { div: number; unit: string } {
  return max >= 1e6 ? { div: 1e6, unit: "MB/s" } : max >= 1e3 ? { div: 1e3, unit: "KB/s" } : { div: 1, unit: "B/s" };
}

/** One dial = all detectors: needle (latest sample), adaptive band + expected (current baseline),
 *  static warn/crit arcs (RULES_FILE via the API). */
function Dial({ host, name, metric, label, value }: { host: string; name: string; metric: string; label: string; value: number | null }) {
  const q = useSeries(host, metric, label, "1h");
  const sr: Series | undefined = q.data;
  const lastBand = sr?.band?.ready ? sr.points[sr.points.length - 1]?.band ?? null : null;
  const percent = metric.endsWith("percent");
  const top = percent ? 100 : niceMax(Math.max(value ?? 0, lastBand?.hi ?? 0, lastBand?.expected ?? 0, ...(sr?.thresholds ?? []).map((t) => t.threshold)) * 1.1);
  const scale: GaugeScale = { min: 0, max: top };
  const u = percent ? { div: 1, unit: "%" } : unitScale(top);
  const labels = scaleTicks(scale).map((t) => num(t / u.div, t / u.div < 10 && (t / u.div) % 1 ? 1 : 0));
  const th = sr?.thresholds ?? [];
  const outside = lastBand && value != null ? value < lastBand.lo || value > lastBand.hi : false;
  const breach = value != null && th.some((t) => (t.op.startsWith(">") ? value > t.threshold : t.op.startsWith("<") ? value < t.threshold : false));
  const fullName = label ? `${name} ${label}` : name;
  const state = !sr ? null : lastBand ? (outside ? s.gauge.outside : s.gauge.normal) : sr.band && !sr.band.ready ? s.gauge.notReady : th.length ? s.gauge.staticOnly : s.gauge.noBaseline;
  const readout = metricValue(metric, value);
  return (
    <AnalogGauge name={fullName} value={value} scale={scale} labels={labels} expected={lastBand?.expected ?? null}
      band={lastBand ? { lo: lastBand.lo, hi: lastBand.hi } : null} thresholds={th} readout={readout} alarm={outside || breach}
      aria={s.gauge.aria(fullName, readout, lastBand ? metricValue(metric, lastBand.expected) : null, state ?? "")}
      note={<>{lastBand ? `${s.gauge.expected(metricValue(metric, lastBand.expected))} · ` : u.unit !== "%" ? `${u.unit} · ` : ""}{state && <span className={outside || breach ? "out" : "in"}>{breach && !outside ? s.gauge.overThreshold : state}</span>}</>} />
  );
}

function Picker({ servers, current }: { servers: ServerRow[]; current: string }) {
  const nav = useNavigate();
  return (
    <div className="picker steel" role="group" aria-label={s.rack.pick} style={{ flexDirection: "row", padding: 8, borderRadius: 14 }}>
      {servers.map((x) => {
        const warn = x.health !== "healthy";
        return (
          <button key={x.id} type="button" className="key" aria-pressed={x.hostname === current} onClick={() => nav(`/servers/${encodeURIComponent(x.hostname)}`)}>
            <Led state={warn ? (x.health === "critical" || x.health === "offline" ? "red" : "amber") : "on"} />
            <Dymo>{x.hostname}</Dymo>
          </button>
        );
      })}
    </div>
  );
}

function Body({ d, hostname, servers }: { d: Detail; hostname: string; servers: ServerRow[] }) {
  const [params, setParams] = useSearchParams();
  const now = useNow();
  const srv = d.server;
  const row = servers.find((x) => x.hostname === hostname);
  const options = d.latest.filter((m) => PLOTTABLE(m.metric) && !m.label.startsWith("/etc/"));
  const key = (m: string, l: string): string => `${m}|${l}`;
  const fallback = options.find((o) => o.metric === "mem.percent") ?? options[0];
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
  const online = srv.status === "online";
  const talking = srv.last_seen_at != null && now - Date.parse(srv.last_seen_at) < TALKING_S * 1000;
  const alr = alertLed(srv.health, d.firing_alerts.length);

  return (
    <>
      <section className="unit front" aria-label={s.rack.frontPanel}>
        <span className="ears" aria-hidden="true"><i /><i /></span>
        <div className="stack" style={{ gap: 8, minWidth: 200 }}><Dymo size="lg">{srv.hostname}</Dymo><span>{[srv.display_name, roleName(srv.role)].filter(Boolean).join(" · ")}</span></div>
        <div aria-hidden="true" style={{ display: "grid", gridTemplateColumns: "repeat(2, auto)", gap: "8px 16px" }}>
          <span className="ledrow"><Led state={online ? "on" : "off"} />PWR</span>
          <span className="ledrow"><Led state={talking ? "on" : "off"} pulse={talking} />NET</span>
          <span className="ledrow"><Led state={alr} pulse={alr !== "off"} />ALR</span>
          <span className="ledrow"><Led state={srv.auto_remediation_paused ? "amber" : "on"} />AUTO</span>
        </div>
        <span className="lcd">{s.rack.frontLcd(srv.agent_version ?? s.none, age(srv.last_seen_at, now).toUpperCase(), s.serverStatus[srv.status]?.toUpperCase() ?? srv.status, srv.ip_address ?? s.none)}</span>
        <HealthChip health={srv.health} />
      </section>
      {srv.auto_remediation_paused && <div className="infobox">{s.server.paused}{srv.auto_remediation_paused_reason ? ` — ${s.server.pausedWhy(srv.auto_remediation_paused_reason)}` : ""}</div>}

      <section className="cluster leather stitch" aria-label={s.gauge.cluster}>
        <div className="spread"><h2>{s.gauge.cluster} · <em>{srv.hostname}</em></h2><span className="small" style={{ color: "var(--leather-muted)" }}>{s.gauge.clusterSub}</span></div>
        <div className="dials">
          <Dial host={hostname} name={s.channels.cpu} metric="cpu.percent" label="" value={latest("cpu.percent", "")} />
          <Dial host={hostname} name={s.channels.mem} metric="mem.percent" label="" value={latest("mem.percent", "")} />
          {diskLabel != null && <Dial host={hostname} name={s.channels.disk} metric="disk.used_percent" label={diskLabel} value={latest("disk.used_percent", diskLabel)} />}
          {netLabel != null && <Dial host={hostname} name={s.channels.net} metric="net.rx_bps" label={netLabel} value={latest("net.rx_bps", netLabel)} />}
        </div>
        <div className="legend">
          <span><i style={{ width: 22, height: 3, background: "#c0392b" }} />{s.gauge.lgNeedle}</span>
          <span><i style={{ width: 22, height: 8, borderRadius: 4, background: "rgba(79,176,127,.7)" }} />{s.gauge.lgBand}</span>
          <span><i style={{ width: 0, height: 0, borderLeft: "9px solid #4FB07F", borderTop: "6px solid transparent", borderBottom: "6px solid transparent" }} />{s.gauge.lgExpected}</span>
          <span><i style={{ width: 22, height: 4, background: "linear-gradient(90deg,#D99A2B 50%,#B23A2E 50%)" }} />{s.gauge.lgStatic}</span>
        </div>
      </section>

      <section className="scope-panel" aria-label={s.server.series}>
        <div className="stack" style={{ flex: "1 1 100%", gap: 12 }}>
          <div className="spread" style={{ alignItems: "center" }}>
            <h2>{s.scope.title} · <em>{title}</em></h2>
            <div style={{ display: "flex", gap: 10, flexWrap: "wrap", alignItems: "center" }}>
              <label htmlFor="metric-pick" className="small" style={{ color: "#b8bec6" }}>{s.server.metricPicker}</label>
              <select id="metric-pick" className="on-dark" value={metric ? key(metric, label) : ""} onChange={(e) => { const [m, l] = e.target.value.split("|"); set({ metric: m ?? "", label: l ?? "" }); }}>
                {options.map((o) => <option key={key(o.metric, o.label)} value={key(o.metric, o.label)}>{labelled(o.metric, o.label)}</option>)}
              </select>
              <div className="channels" role="group" aria-label={s.overview.range} style={{ gridTemplateColumns: "repeat(4, minmax(56px, 1fr))" }}>
                {RANGES.map((r) => <button key={r} type="button" className="on-dark" aria-pressed={range === r} onClick={() => set({ range: r })}>{s.overview.ranges[r]}</button>)}
              </div>
            </div>
          </div>
          {metric ? <Async q={q} rows={2}>{(sr) => <><Oscilloscope series={sr} title={title} height={260} forecast={sr.forecast} /><ScopeNotes series={sr} /></>}</Async> : <EmptyState title={s.chart.noPoints} />}
          {metric === "disk.used_percent" && q.data && (
            <p className="scope-note">
              <span className="caps">{s.server.forecastTitle} · </span>
              {q.data.forecast?.qualifies && q.data.forecast.eta_seconds != null && q.data.forecast.eta_at
                ? s.server.forecastEta(q.data.forecast.limit_percent, clockTime(q.data.forecast.eta_at), duration(q.data.forecast.eta_seconds))
                : s.server.forecastNo}
              {q.data.forecast ? ` ${s.server.forecastBasis(num(q.data.forecast.slope_pph, 1), q.data.forecast.n, duration(q.data.forecast.window_seconds))}` : ""}
            </p>
          )}
          {metric && metric !== "disk.used_percent" && <p className="scope-note tiny">{s.server.forecastOnlyDisk}</p>}
        </div>
      </section>

      <div className="row">
        <div style={{ flex: "3 1 520px", minWidth: 0 }}>
          <GreenbarPrintout title={s.server.printTitle(srv.hostname.toUpperCase())} right={row?.last_seen_at ? clockTime(row.last_seen_at) : undefined} label={s.server.latest}>
            <div className="scroll" role="region" aria-label={s.server.latest} tabIndex={0}>
              <table style={{ minWidth: 420 }}>
                <thead><tr><th>{s.server.colMetric}</th><th>{s.server.colLabel}</th><th>{s.server.colValue}</th><th>{s.server.colAt}</th></tr></thead>
                <tbody>{d.latest.map((m) => <tr key={key(m.metric, m.label)}><td>{s.metricNames[m.metric] ?? m.metric}</td><td>{m.label || s.none}</td><td>{metricValue(m.metric, m.value)}</td><td>{clockTime(m.ts)}</td></tr>)}</tbody>
              </table>
            </div>
          </GreenbarPrintout>
        </div>
        <div className="stack" style={{ flex: "2 1 320px", gap: 20 }}>
          <section className="steel" aria-label={s.server.firing}>
            <h2 className="plate">{s.server.firing}</h2>
            {d.firing_alerts.length === 0 ? <span className="small">{s.server.noFiring}</span> : d.firing_alerts.map((a) => (
              <div className="well" key={a.id} style={{ flexDirection: "row", alignItems: "center", gap: 12 }}>
                <Led state={a.severity === "critical" ? "red" : "amber"} pulse lg />
                <span className="stack" style={{ gap: 2 }}><span className="type" style={{ fontWeight: 700, color: "#1f2328" }}>{a.rule_key}</span><span className="tiny">{s.explain.detector[a.detector] ?? a.detector} · {clockTime(a.started_at)}</span></span>
                <span style={{ marginLeft: "auto" }}><SeverityChip severity={a.severity} /></span>
              </div>
            ))}
          </section>
          <section className="paper" aria-label={s.server.services}>
            <h2 style={{ fontSize: 20 }}>{s.server.services}</h2>
            {services.length === 0 ? <span className="small muted">{s.server.noServices}</span> : services.map((v) => (
              <div className="lamprow" key={v.label}>
                <Led state={v.value >= 1 ? "on" : "red"} />
                <span className="type" style={{ fontWeight: 700 }}>{v.label}</span>
                <span className={`st ${v.value >= 1 ? "tone-ok" : "tone-crit"}`}>{v.value >= 1 ? s.server.svcUp : s.server.svcDown}</span>
              </div>
            ))}
            <h3 style={{ marginTop: 6 }}>{s.server.openIncident}</h3>
            {d.open_incident
              ? <p><Link to={`/incidents/${d.open_incident.id}`}>{d.open_incident.title}</Link> · <SeverityChip severity={d.open_incident.severity} /></p>
              : <p className="small muted">{s.server.noIncident}</p>}
          </section>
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
  const healthy = list.filter((x) => x.health === "healthy").length;
  return (
    <>
      <section className="pagehead" aria-label={s.nav.servers}>
        <div>
          <h1>{s.rack.pageTitleA}<em>{s.rack.pageTitleB}</em></h1>
          {servers.data && <p>{s.rack.pageSub(list.length, healthy, list.length - healthy)}</p>}
        </div>
        {list.length > 0 && <Picker servers={list} current={hostname} />}
      </section>
      {q.isError && q.error instanceof ApiError && q.error.status === 404
        ? <EmptyState title={s.server.notFound} />
        : <Async q={q} rows={3}>{(d) => <Body d={d} hostname={hostname} servers={list} />}</Async>}
    </>
  );
}
