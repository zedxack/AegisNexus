import { Link, useParams } from "react-router";
import { useAssistantStatus } from "../api/assistant";
import { ApiError } from "../api/client";
import { useAction, useIncident, useSeries } from "../api/hooks";
import type { ActionRow, IncidentDetail } from "../api/types";
import { ApprovalPanel } from "../components/ApprovalPanel";
import { ChartNotes, LineChart } from "../components/LineChart";
import { PageHead } from "../components/PageHead";
import { Async, Card, Chip, Dot, EmptyState, SeverityChip, usePageTitle, useNow } from "../components/ui";
import { buildSummary, headerFacts } from "../lib/explain";
import { clockHM, clockTime, dateAndTime, duration, labelled, num, shortId } from "../lib/format";
import { incidentState, type Tone } from "../lib/status";
import { timelineItems } from "../lib/timeline";
import { shortTitle } from "../lib/titles";
import { s } from "../strings";

interface Proc { pid?: number; name?: string; cpu_percent?: number; rss_mb?: number }

/** Top processes from the incident's newest succeeded diagnostics.collect action (real agent output). */
function Diagnostics({ actions }: { actions: ActionRow[] }) {
  const diag = actions.find((a) => a.status === "succeeded" && (a.steps ?? []).some((st) => st.type === "diagnostics.collect"));
  const q = useAction(diag?.id);
  const out = (q.data?.output_json ?? []).find((e) => e.type === "diagnostics.collect")?.output as { top_mem?: Proc[]; top_cpu?: Proc[] } | undefined;
  const mem = out?.top_mem?.slice(0, 5) ?? [];
  const cpu = out?.top_cpu?.slice(0, 5) ?? [];
  const meta = diag ? `${diag.finished_at ? clockTime(diag.finished_at) : s.none} · ${diag.risk_level} · ${s.incident.diagAuto}${diag.started_at && diag.finished_at ? ` · ${duration((Date.parse(diag.finished_at) - Date.parse(diag.started_at)) / 1000)}` : ""}` : "";
  const empty = !diag || (!q.isPending && mem.length === 0 && cpu.length === 0);
  return (
    <Card title={s.incident.diagTitle}>
      {meta && <p className="mono tiny dim">{meta}</p>}
      {empty ? <p className="small mute">{s.incident.diagNone}</p> : q.isPending ? <p className="small mute">{s.loading}</p> : (
        ([[s.incident.diagMem, mem], [s.incident.diagCpu, cpu]] as const).map(([title, rows]) => (
          <div key={title} className="scroll" role="region" aria-label={title} tabIndex={0}>
            <table style={{ minWidth: 380 }}>
              <caption>{title}</caption>
              <thead><tr><th>{s.incident.pid}</th><th>{s.incident.process}</th><th>{s.incident.memory}</th><th>{s.incident.cpu}</th></tr></thead>
              <tbody>
                {rows.map((p) => (
                  <tr key={`${p.pid}-${p.name}`}><td className="mono">{p.pid}</td><td className="mono">{p.name}</td><td className="mono">{p.rss_mb != null ? `${num(p.rss_mb, 1)} MB` : s.none}</td><td className="mono">{p.cpu_percent != null ? `${num(p.cpu_percent, 1)} %` : s.none}</td></tr>
                ))}
              </tbody>
            </table>
          </div>
        ))
      )}
    </Card>
  );
}

const RANGE_FOR: [number, string][] = [[0.75, "1h"], [5, "6h"], [23, "24h"]];

function IncidentChart({ d, now }: { d: IncidentDetail; now: number }) {
  const sig = d.signal;
  const hours = (now - Date.parse(d.incident.detected_at)) / 3.6e6;
  const range = RANGE_FOR.find(([max]) => hours <= max)?.[1];
  const q = useSeries(d.incident.hostname, sig && range ? sig.metric : undefined, sig?.label ?? "", range ?? "1h");
  if (!sig) return null;
  const title = labelled(sig.metric, sig.label);
  return (
    <Card title={`${s.incident.chartTitle} · ${title}`} label={s.incident.chartTitle}>
      {!range ? <p className="small mute">{s.incident.chartTooOld}</p> : <Async q={q} rows={2}>{(sr) => <><LineChart series={sr} title={title} height={200} /><ChartNotes series={sr} /></>}</Async>}
    </Card>
  );
}

const TONE: Record<string, Tone> = { ok: "ok", amber: "warn", red: "crit", mute: "" };

function Body({ d }: { d: IncidentDetail }) {
  const now = useNow(1000);
  const assistant = useAssistantStatus();
  const inc = d.incident;
  const open = inc.status !== "resolved";
  const summary = buildSummary(d, now);
  const items = timelineItems(d.timeline);
  const p = d.protections;
  const srv = p.servers[0];
  const row = (label: string, value: string, tone: Tone) => <div><span>{label}</span><span className={tone ? `tone-${tone}` : ""}>{value}</span></div>;

  return (
    <div className="cols main-aside">
      <div className="stack">
        <IncidentChart d={d} now={now} />
        <Card title={s.incident.explainTitle}>
          <p className="tiny dim"><b>{s.incident.explainLabel}</b> · {s.incident.explainNote}</p>
          <p>{summary.sentences.join(" ")}</p>
          <p className="small dim">{s.incident.explainSource(summary.source)}</p>
        </Card>
        <Card title={s.incident.timelineTitle}>
          {items.length === 0 ? <p className="small mute">{s.incident.timelineEmpty}</p> : (
            <ol className="timeline">
              {items.map((it) => (
                <li key={it.key}>
                  <span className="when mono">{it.tsEnd ? `${clockHM(it.ts)}–${clockHM(it.tsEnd)}` : clockTime(it.ts)}</span>
                  <Dot tone={TONE[it.tone] ?? ""} />
                  <span><span className="what">{it.title}{it.count > 1 ? ` ×${it.count}` : ""}</span>{it.sub && <span className="more">{it.count > 1 ? s.incident.collapsed(it.sub) : it.sub}</span>}</span>
                </li>
              ))}
            </ol>
          )}
        </Card>
        <Diagnostics actions={d.actions} />
        <Card title={s.incident.alertsTitle}>
          {d.alerts.length === 0 ? <p className="small mute">{s.incident.alertsEmpty}</p> : (
            <div className="scroll" role="region" aria-label={s.incident.alertsTitle} tabIndex={0}>
              <table style={{ minWidth: 440 }}>
                <thead><tr><th>{s.incident.colRule}</th><th>{s.incident.colDetector}</th><th>{s.incident.colStarted}</th><th>{s.incident.colState}</th></tr></thead>
                <tbody>{d.alerts.map((a) => (
                  <tr key={a.id}><td className="mono">{a.rule_key}</td><td>{s.explain.detector[a.detector] ?? a.detector}</td><td className="mono">{clockTime(a.started_at)}</td><td>{a.state === "resolved" ? s.incident.alertResolved : s.incident.alertFiring}</td></tr>
                ))}</tbody>
              </table>
            </div>
          )}
        </Card>
      </div>

      <aside className="stack aside-first">
        <ApprovalPanel detail={d} />
        {inc.watch_until && Date.parse(inc.watch_until) > now && <div className="note warn">{s.incident.watchUntil(dateAndTime(inc.watch_until))}</div>}
        <Card title={s.incident.facts}>
          <div className="kv">
            {headerFacts(d).map((f) => <div key={f.label}><span>{f.label}</span><span className={`mono ${f.warn ? "tone-warn" : ""}`}>{f.value}</span></div>)}
            <div><span>{s.incident.startedAt}</span><span className="mono">{dateAndTime(inc.detected_at)}</span></div>
            {open
              ? <div><span>{s.incident.lasted}</span><span className="mono">{duration((now - Date.parse(inc.detected_at)) / 1000)} · {s.incident.duration}</span></div>
              : <div><span>{s.incident.resolvedAt}</span><span className="mono">{dateAndTime(inc.resolved_at)}</span></div>}
          </div>
          <p className="tiny dim">{s.incident.merged(d.alerts.length)}</p>
        </Card>
        {assistant.data?.enabled && (
          <Card title={s.incident.askTitle}>
            <p className="small mute">{s.incident.askText(assistant.data.name)}</p>
            <Link className="btn" to={`/assistant?q=${encodeURIComponent(s.incident.askQuestion(inc.hostname, shortId(inc.id)))}`}>{s.incident.askLink(assistant.data.name)}</Link>
          </Card>
        )}
        <Card title={s.incident.protectionsTitle}>
          <div className="kv">
            {row(s.protections.killSwitch, p.autoremediation.effective ? s.protections.on : s.protections.off, p.autoremediation.effective ? "ok" : "crit")}
            {row(s.protections.cooldown, srv && srv.cooldown_remaining_s > 0 ? s.protections.cooldownLeft(duration(srv.cooldown_remaining_s)) : s.protections.cooldownNone, srv && srv.cooldown_remaining_s > 0 ? "warn" : "")}
            {row(s.protections.breaker, srv?.paused ? s.protections.breakerOpen : s.protections.breakerClosedShort, srv?.paused ? "crit" : "ok")}
            {row(s.protections.agentPerms, s.protections.commandTypes(p.backend_command_types.length), "")}
          </div>
        </Card>
      </aside>
    </div>
  );
}

export function IncidentPage() {
  const { id = "" } = useParams();
  usePageTitle(s.incident.heading(shortId(id)));
  const q = useIncident(id);
  if (q.isError && q.error instanceof ApiError && (q.error.status === 404 || q.error.status === 422)) return <EmptyState title={s.incident.notFound} />;
  const inc = q.data?.incident;
  const st = inc ? incidentState({ status: inc.status, pending_approvals: q.data?.actions.filter((a) => a.status === "pending_approval").length ?? 0 }) : null;
  return (
    <>
      <PageHead crumb={<><Link to="/incidents">{s.incident.crumb}</Link> / #{shortId(id)}</>} title={inc ? `${inc.hostname}: ${shortTitle(inc.title).title}` : s.incident.heading(shortId(id))}
        sub={inc ? shortTitle(inc.title).detail : undefined}>
        {inc && st && <><SeverityChip severity={inc.severity} /><Chip tone={st.tone}>{st.text}</Chip></>}
      </PageHead>
      <Async q={q} rows={4}>{(d) => <Body key={id} d={d} />}</Async>
    </>
  );
}
