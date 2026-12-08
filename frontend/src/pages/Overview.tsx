import { useState, type JSX } from "react";
import { Link } from "react-router";
import { isRealIface, isRealMount, pickDisk, useAnomalies, useDiskSeries, type DiskCandidate } from "../api/derived";
import { COUNT_LIMIT, useActions, useOverview, useSeries, useServer, useServers } from "../api/hooks";
import type { ActionRow, IncidentDetail, IncidentRow, Kpi, ServerRow } from "../api/types";
import { useAuth } from "../auth/auth";
import { AnalogGauge } from "../components/AnalogGauge";
import { Icon } from "../components/icons";
import { KillSwitch } from "../components/KillSwitch";
import { Dymo, Lcd, Ledger, StickyNote, Stamp } from "../components/material";
import { Oscilloscope, ScopeNotes } from "../components/Oscilloscope";
import { RackUnit } from "../components/RackUnit";
import { Async, EmptyState, LoadingState, RiskChip, usePageTitle, useNow } from "../components/ui";
import { buildSummary } from "../lib/explain";
import { clockHM, clockTime, countdown, duration, metricValue, num, percent, shortId } from "../lib/format";
import { scaleTicks } from "../lib/gauge";
import { deriveNotes, pageCoversSince, startOfDay } from "../lib/notes";
import { actionStamp } from "../lib/stamps";
import { timelineItems } from "../lib/timeline";
import { shortTitle } from "../lib/titles";
import { s } from "../strings";

const RANGES = ["15m", "1h", "24h"] as const;
type Channel = "cpu" | "mem" | "disk" | "net";
const CHANNELS: Channel[] = ["cpu", "mem", "disk", "net"];
const CHANNEL_OF: Record<string, Channel> = { "cpu.percent": "cpu", "mem.percent": "mem", "disk.used_percent": "disk", "net.rx_bps": "net" };

function kpiView(k: Kpi): { value: string; unit: string } | null {
  const v = k.value;
  if (v == null) return null;
  if (typeof v === "object") return { value: String(v.detected), unit: ` / ${v.n}` };
  return k.unit === "s" ? { value: num(v, 0), unit: ` ${s.units.s}` } : { value: num(v, 1), unit: ` ${k.unit}` };
}
const KPI_ICON: Record<string, () => JSX.Element> = { mttd_median_s: Icon.timer, mttr_median_s: Icon.wrench, recall_obvious: Icon.pulse, recall_subtle_static: Icon.bellOff };

function Kpis({ kpis }: { kpis: Kpi[] }) {
  if (!kpis.length) return <EmptyState title={s.overview.kpiEmpty} />;
  const sources = [...new Set(kpis.map((k) => k.source))].join(", ");
  return (
    <section aria-label={s.overview.kpiTitle} className="stack" style={{ gap: 8 }}>
      <div className="kpis">
        {kpis.map((k) => {
          const v = kpiView(k);
          const I = KPI_ICON[k.key];
          return (
            <div className="paper kpi" key={k.key}>
              <div style={{ display: "flex", alignItems: "center", gap: 10 }}>{I && <span className="icon-tile" aria-hidden="true"><I /></span>}<span className="caps">{s.overview.kpi[k.key] ?? k.key}</span></div>
              <span className="v">{v ? <>{v.value}<small>{v.unit}</small></> : s.none}</span>
              <span className="small muted">{s.overview.kpiSub[k.key] ?? ""}</span>
            </div>
          );
        })}
      </div>
      <span className="tiny muted">{s.overview.kpiNote(sources)}</span>
    </section>
  );
}

/** Channel -> (metric, label) on the focused server, from its own latest samples. */
function channelSeries(ch: Channel, latest: { metric: string; label: string; value: number }[]): { metric: string; label: string } {
  if (ch === "cpu") return { metric: "cpu.percent", label: "" };
  if (ch === "mem") return { metric: "mem.percent", label: "" };
  const metric = ch === "disk" ? "disk.used_percent" : "net.rx_bps";
  const top = latest.filter((m) => m.metric === metric && (ch === "disk" ? isRealMount(m.label) : isRealIface(m.label))).sort((a, b) => b.value - a.value)[0];
  return { metric, label: top?.label ?? "" };
}

function Scope({ servers, range, incident }: { servers: ServerRow[]; range: string; incident: IncidentDetail | undefined }) {
  const sig = incident?.signal;
  const memTop = [...servers].sort((a, b) => (b.metrics.mem.value ?? 0) - (a.metrics.mem.value ?? 0))[0];
  const host = incident?.incident.hostname ?? memTop?.hostname;
  const [picked, setPicked] = useState<Channel | null>(null);
  const now = useNow();
  const ch: Channel = picked ?? (sig && CHANNEL_OF[sig.metric]) ?? "mem";
  const srv = useServer(host ?? "");
  const onSignal = sig && CHANNEL_OF[sig.metric] === ch;
  const { metric, label } = onSignal && sig ? { metric: sig.metric, label: sig.label } : channelSeries(ch, srv.data?.latest ?? []);
  const q = useSeries(host, (ch === "cpu" || ch === "mem" || srv.data) ? metric : undefined, label, range);
  const title = `${host ?? ""} · ${s.channels[ch]}${label ? ` ${label}` : ""}`;
  const last = q.data?.points[q.data.points.length - 1];
  const inBand = last?.band && q.data?.band?.ready ? last.value >= last.band.lo && last.value <= last.band.hi : null;
  const readout = last ? `${s.channels[ch].toUpperCase()} ${metricValue(metric, last.value)}${inBand === null ? "" : ` · ${inBand ? s.scope.normal : s.scope.outside}`}` : "";
  const note = incident && onSignal ? buildSummary(incident, now).sentences[0]
    : last && last.band && inBand !== null ? s.scope.bandNote(s.channels[ch], metricValue(metric, last.value), metricValue(metric, last.band.lo), metricValue(metric, last.band.hi), inBand)
    : null;
  return (
    <section className="scope-panel" aria-label={s.scope.title}>
      <div className="stack" style={{ flex: "1 1 560px", gap: 12 }}>
        <div className="spread"><h2>{s.scope.title} · <em>{title}</em></h2>{readout && <Lcd>{readout}</Lcd>}</div>
        {host ? <Async q={q} rows={2}>{(d) => <><Oscilloscope series={d} title={title} /><ScopeNotes series={d} /></>}</Async> : <LoadingState rows={2} />}
        {note && <p className="scope-note"><span className="caps">{s.incident.explainLabel} · </span>{note}</p>}
      </div>
      <div className="stack" style={{ flex: "0 1 200px", justifyContent: "center" }}>
        <span className="caps" style={{ color: "#b8bec6" }}>{s.scope.channel}</span>
        <div className="channels" role="group" aria-label={s.scope.channel}>
          {CHANNELS.map((c) => <button key={c} type="button" className="press on-dark" aria-pressed={c === ch} onClick={() => setPicked(c)}>{s.channels[c].toUpperCase()}</button>)}
        </div>
      </div>
    </section>
  );
}

function DiskForecast({ items, loading }: { items: DiskCandidate[]; loading: boolean }) {
  const { best, qualifying } = pickDisk(items);
  const fc = best?.series.forecast ?? null;
  const level = fc?.level ?? best?.series.points[best.series.points.length - 1]?.value ?? null;
  const eta = qualifying && fc?.eta_seconds != null ? fc.eta_seconds : null;
  const scale = { min: 0, max: 100 };
  return (
    <section className="paper on-paper" aria-label={s.overview.forecastTitle} style={{ alignItems: "center" }}>
      <div className="spread" style={{ alignSelf: "stretch" }}><h2 style={{ fontSize: 20 }}>{s.overview.forecastTitle}</h2>{best && <span className="small muted">{best.host} · {best.label}</span>}</div>
      {loading && !best ? <LoadingState rows={1} /> : !best || level == null ? <p className="small muted">{s.overview.forecastNone}</p> : (
        <>
          <AnalogGauge name={s.overview.forecastGauge} value={level} scale={scale} labels={scaleTicks(scale).map((t) => num(t))}
            thresholds={best.series.thresholds ?? []} readout={eta != null ? duration(eta) : s.overview.noRise} alarm={eta != null}
            aria={eta != null && fc?.eta_at ? s.overview.forecastAria(best.host, best.label, percent(level), duration(eta)) : s.overview.forecastAriaNone(best.host, best.label, percent(level))} />
          <p className="small" style={{ textAlign: "center" }}>
            {s.overview.mountNow(percent(level, 1))}{fc ? ` · ${s.overview.trend(num(fc.slope_pph, 1))}` : ""}<br />
            <span className="muted">{eta != null && fc?.eta_at ? s.overview.reachAt(fc.limit_percent, clockHM(fc.eta_at)) : s.overview.forecastNoneNote}</span>
          </p>
          <Link className="small" to={`/servers/${encodeURIComponent(best.host)}?metric=disk.used_percent&label=${encodeURIComponent(best.label)}`}>{s.overview.toServer(best.host)}</Link>
        </>
      )}
    </section>
  );
}

function ActiveIncident({ inc, detail, pending }: { inc: IncidentRow; detail: IncidentDetail | undefined; pending: ActionRow | undefined }) {
  const now = useNow(1000);
  const items = detail ? timelineItems(detail.timeline).slice(-4) : [];
  const t = shortTitle(inc.title);
  const left = pending?.approval_expires_at ? (Date.parse(pending.approval_expires_at) - now) / 1000 : null;
  return (
    <section className="sheet" aria-label={s.overview.activeIncident}>
      <div className="hazard" aria-hidden="true" />
      <div className="sheet-body" style={{ flexDirection: "row", flexWrap: "wrap", gap: 24, alignItems: "center" }}>
        <div className="stack" style={{ flex: "1 1 480px" }}>
          <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: 14 }}>
            <span className="type small muted">{s.overview.sheetNo(shortId(inc.id))}</span>
            {pending ? <Stamp ink="crit">{s.stamps.pending}</Stamp> : <Stamp ink="warn">{s.incidents.status[inc.status] ?? inc.status}</Stamp>}
            <Dymo>{inc.hostname}</Dymo>
          </div>
          <h2 className="serif" style={{ fontSize: 28, fontWeight: 700 }}>{t.title}</h2>
          {t.detail && <span className="muted">{t.detail}</span>}
          <ol style={{ listStyle: "none", margin: 0, padding: 0, display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(150px, 1fr))", gap: 12 }}>
            {items.map((it) => (
              <li key={it.key} className="stack" style={{ gap: 3, paddingTop: 12, borderTop: `2px solid ${it.tone === "amber" ? "#c98a12" : it.tone === "red" ? "#9b2c22" : it.tone === "mute" ? "#b9a98f" : "#2f5d46"}` }}>
                <span className="type tiny muted">{clockTime(it.ts)}</span><span style={{ fontWeight: 600 }}>{it.title}{it.count > 1 ? ` ×${it.count}` : ""}</span><span className="small muted">{it.sub}</span>
              </li>
            ))}
          </ol>
        </div>
        <div className="stack" style={{ flex: "0 1 300px", gap: 10 }}>
          {left != null && (
            <div className="spread" style={{ alignItems: "center" }}><span className="small muted">{s.approval.timeLeft}</span><Lcd amber>{left > 0 ? countdown(left) : s.approval.expiredShort}</Lcd></div>
          )}
          {pending
            ? <Link className="brass press" to={`/incidents/${inc.id}`}>{s.overview.review}</Link>
            : <Link className="key" to={`/incidents/${inc.id}`}>{s.overview.openIncident}</Link>}
          {pending && <span className="tiny muted" style={{ textAlign: "center" }}><RiskChip level={pending.risk_level} /> {pending.playbook_name}</span>}
        </div>
      </div>
    </section>
  );
}

function ActionsLedger({ rows }: { rows: ActionRow[] }) {
  return (
    <Ledger title={s.overview.recentActions} note={s.overview.ledgerNote}>
      <div className="scroll" role="region" aria-label={s.overview.recentActions} tabIndex={0}>
        <table style={{ minWidth: 640 }}>
          <thead><tr><th>{s.actions.cols.time}</th><th>{s.actions.cols.server}</th><th>{s.actions.cols.playbook}</th><th>{s.actions.cols.risk}</th><th>{s.actions.cols.status}</th></tr></thead>
          <tbody>
            {rows.map((a, i) => {
              const st = actionStamp(a);
              return (
                <tr key={a.id}>
                  <td>{clockTime(a.requested_at)}</td><td>{a.hostname}</td>
                  <td><Link to={`/actions/${a.id}`}>{a.playbook_key}</Link></td><td>{a.risk_level}</td>
                  <td><Stamp ink={st.ink} small rot={i % 2 ? "2deg" : "-3deg"}>{st.text}</Stamp></td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </Ledger>
  );
}

export function Overview() {
  usePageTitle(s.overview.title);
  const { me } = useAuth();
  const [range, setRange] = useState<(typeof RANGES)[number]>("1h");
  const overview = useOverview();
  const servers = useServers();
  const actions = useActions("", COUNT_LIMIT); // one page for both the ledger and today's count
  const now = useNow(30_000);
  const o = overview.data;
  const disks = useDiskSeries(servers.data ?? []);
  const { anomalies, details } = useAnomalies(o?.active_incidents ?? []);
  const notes = o ? deriveNotes({
    now, dayStart: startOfDay(now), pending: o.pending_approvals,
    forecasts: disks.items.flatMap((i) => (i.series.forecast ? [{ host: i.host, label: i.label, forecast: i.series.forecast }] : [])),
    anomalies, actions: actions.data ?? [],
    actionsComplete: pageCoversSince((actions.data ?? []).map((a) => ({ ts: a.requested_at })), COUNT_LIMIT, startOfDay(now)),
  }) : [];
  const first = o?.active_incidents[0];
  const firstDetail = details[0];
  const pending = o?.pending_approvals.find((a) => a.incident_id === first?.id);
  const hour = new Date(now).getHours();

  return (
    <>
      <section className="pagehead" aria-label={s.overview.title}>
        <div>
          <h1>{s.overview.greeting(hour)}, <em>{me?.username ?? ""}</em></h1>
          {o && (
            <p>{o.fleet.total === 0 ? s.overview.noServers : <>
              {s.overview.fleetLine(o.fleet.total, o.fleet.healthy)}{" · "}
              {o.pending_approvals.length ? <b className="tone-crit">{s.overview.pendingLine(o.pending_approvals.length)}</b> : o.active_incidents.length ? s.overview.activeLine(o.active_incidents.length) : s.overview.allCalm}
            </>}</p>
          )}
        </div>
        <div className="seg" role="group" aria-label={s.overview.range}>
          {RANGES.map((r) => <button key={r} type="button" aria-pressed={range === r} onClick={() => setRange(r)}>{s.overview.ranges[r]}</button>)}
        </div>
      </section>

      {o ? (
        <section className="notes" aria-label={s.notes.region}>
          {notes.map((n, i) => <StickyNote key={n.key} note={n} index={i} />)}
        </section>
      ) : <LoadingState rows={1} />}

      <Async q={overview} rows={1}>{(ov) => <Kpis kpis={ov.kpis} />}</Async>

      <Async q={servers} rows={3} isEmpty={(d) => d.length === 0} empty={<EmptyState title={s.overview.noServers} hint={s.overview.noServersHint} />}>
        {(list) => (
          <>
            <div className="row" style={{ alignItems: "stretch" }}>
              <section className="paper" aria-label={s.rack.title} style={{ flex: "3 1 600px" }}>
                <div className="spread"><h2>{s.rack.title}</h2><Link className="small" to="/servers">{s.rack.all}</Link></div>
                <div className="rack">
                  {list.map((x) => <RackUnit key={x.id} srv={x} now={now} />)}
                  <div className="slot" aria-hidden="true">{s.rack.emptySlot}</div>
                </div>
              </section>
              <div className="stack" style={{ flex: "2 1 300px", gap: 20 }}>
                {o && <KillSwitch state={o.autoremediation} role={me?.role} />}
                <DiskForecast items={disks.items} loading={disks.loading} />
              </div>
            </div>
            <Scope servers={list} range={range} incident={firstDetail} />
          </>
        )}
      </Async>

      {first && <ActiveIncident inc={first} detail={firstDetail} pending={pending} />}

      <Async q={actions} rows={2} isEmpty={(d) => d.length === 0} empty={null}>
        {(rows) => <ActionsLedger rows={rows.slice(0, 6)} />}
      </Async>
    </>
  );
}
