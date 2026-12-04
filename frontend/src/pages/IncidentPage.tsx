import { useState } from "react";
import { Link, useParams } from "react-router";
import { ApiError } from "../api/client";
import { useAction, useIncident, useSeries } from "../api/hooks";
import type { ActionRow, IncidentDetail } from "../api/types";
import { ApprovalPanel } from "../components/ApprovalPanel";
import { SeriesChart } from "../components/SeriesChart";
import { Async, EmptyState, SeverityChip, usePageTitle, useNow } from "../components/ui";
import { buildSummary, headerFacts } from "../lib/explain";
import { clockHM, clockTime, dateAndTime, duration, num, shortId } from "../lib/format";
import { timelineItems } from "../lib/timeline";
import { s } from "../strings";

interface Proc { pid?: number; name?: string; cpu_percent?: number; rss_mb?: number }

/** Top processes come from the incident's newest succeeded diagnostics.collect action (real agent output). */
function Diagnostics({ actions }: { actions: ActionRow[] }) {
  const diag = actions.find((a) => a.status === "succeeded" && (a.steps ?? []).some((st) => st.type === "diagnostics.collect"));
  const q = useAction(diag?.id);
  const out = (q.data?.output_json ?? []).find((e) => e.type === "diagnostics.collect")?.output as { top_mem?: Proc[]; top_cpu?: Proc[] } | undefined;
  const mem = out?.top_mem?.slice(0, 5) ?? [];
  const cpu = out?.top_cpu?.slice(0, 5) ?? [];
  return (
    <section className="card more" aria-label={s.incident.diagTitle}>
      <h2 style={{ fontSize: 17 }}>{s.incident.diagTitle}</h2>
      {!diag ? <p className="soft">{s.incident.diagNone}</p> : q.isPending ? <p className="soft">{s.loading}</p> : mem.length === 0 && cpu.length === 0 ? <p className="soft">{s.incident.diagNone}</p> : (
        <>
          {[[s.incident.diagMem, mem], [s.incident.diagCpu, cpu]].map(([title, rows]) => (
            <div key={title as string} className="tablewrap">
              <table>
                <caption className="small muted" style={{ textAlign: "left", paddingBottom: 6 }}>{title as string}</caption>
                <thead><tr><th>{s.incident.pid}</th><th>{s.incident.process}</th><th>{s.incident.memory}</th><th>{s.incident.cpu}</th></tr></thead>
                <tbody>
                  {(rows as Proc[]).map((p) => (
                    <tr key={`${p.pid}-${p.name}`}><td className="mono">{p.pid}</td><td className="mono">{p.name}</td><td className="mono">{p.rss_mb != null ? `${num(p.rss_mb, 1)} MB` : s.none}</td><td className="mono">{p.cpu_percent != null ? `${num(p.cpu_percent, 1)} %` : s.none}</td></tr>
                  ))}
                </tbody>
              </table>
            </div>
          ))}
          <p className="small muted">{s.incident.diagAt(clockTime(diag.finished_at))}</p>
        </>
      )}
    </section>
  );
}

function Body({ d }: { d: IncidentDetail }) {
  const now = useNow(1000);
  const [expanded, setExpanded] = useState(false);
  const inc = d.incident;
  const open = inc.status !== "resolved";
  const summary = buildSummary(d, now);
  const facts = headerFacts(d);
  const items = timelineItems(d.timeline);
  const sig = d.signal;
  const miniSeries = useSeries(inc.hostname, sig?.metric, sig?.label ?? "", "1h");
  const pending = d.actions.find((a) => a.status === "pending_approval");
  const statusText = pending ? s.incident.pendingWait : (s.incidents.status[inc.status] ?? inc.status);
  const end = inc.resolved_at ? Date.parse(inc.resolved_at) : now;

  return (
    <div className={`inc-page ${expanded ? "expanded" : ""}`} style={{ display: "flex", flexDirection: "column", gap: 22 }}>
      <Link className="back" to="/incidents">{s.incident.back}</Link>

      <header className="inc-head">
        <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
          <div style={{ display: "flex", flexWrap: "wrap", gap: 8, alignItems: "center" }}>
            <span className="mono small muted">{s.incident.heading(shortId(inc.id))}</span>
            <SeverityChip severity={inc.severity} />
            <span className="chip">{statusText}</span>
          </div>
          <h1>{inc.hostname}: {inc.title}</h1>
          <span className="muted inc-meta-long">
            {s.incident.startedAt} <span className="mono">{clockTime(inc.detected_at)}</span>
            {open ? <> · {s.incident.duration} <span className="mono">{duration((end - Date.parse(inc.detected_at)) / 1000)}</span></> : <> · {s.incident.resolvedAt} <span className="mono">{clockTime(inc.resolved_at)}</span></>}
            {" · "}{s.incident.merged(d.alerts.length)}
          </span>
          <span className="muted small mini-only">{s.incident.sinceShort(open ? s.incident.since(clockHM(inc.detected_at)) : `${clockHM(inc.detected_at)}–${clockHM(inc.resolved_at)}`, `${facts[0]?.value ?? s.none}`, `${facts[1]?.label.toLowerCase() ?? ""} ${facts[1]?.value ?? s.none}`)}</span>
        </div>
        <div className="facts">
          {facts.map((f) => <div key={f.label}><span className="small muted">{f.label}</span><div className={`v ${f.warn ? "tone-warn" : ""}`}>{f.value}</div></div>)}
        </div>
      </header>

      <div className="inc-cols">
        <div className="l">
          {sig && open && (
            <div className="card mini-only" style={{ padding: "14px 14px 10px" }}>
              <Async q={miniSeries} rows={1}>{(sr) => <SeriesChart series={sr} title={inc.title} compact height={96} />}</Async>
            </div>
          )}
          <section className="card explain" aria-label={s.incident.explainTitle}>
            <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
              <h2 style={{ fontSize: 17 }}>{s.incident.explainTitle}</h2>
              <span className="chip">{s.incident.explainLabel}</span>
              <span className="small muted">{s.incident.explainNote}</span>
            </div>
            <p className="t">{summary.sentences.join(" ")}</p>
            <p className="note-line">{s.incident.explainSource(summary.source)}</p>
          </section>
          <Diagnostics actions={d.actions} />
          <section className="card more" aria-label={s.incident.timelineTitle}>
            <h2 style={{ fontSize: 17 }}>{s.incident.timelineTitle}</h2>
            {items.length === 0 ? <p className="soft">{s.incident.timelineEmpty}</p> : (
              <ol className="vtl">
                {items.map((it) => (
                  <li key={it.key}>
                    <div className="rail"><span className={`pt ${it.tone === "ok" ? "" : it.tone}`} /><span className="ln" /></div>
                    <div className="body">
                      <span><span className="mono small muted">{clockTime(it.ts)}</span> &nbsp;{it.title}</span>
                      {it.sub && <span className="small muted">{it.sub}</span>}
                    </div>
                  </li>
                ))}
              </ol>
            )}
          </section>
        </div>
        <aside className="r">
          <ApprovalPanel detail={d} />
          <button type="button" className="linkbtn more-toggle" aria-expanded={expanded} onClick={() => setExpanded((v) => !v)}>
            {expanded ? s.incident.lessIncident : s.incident.fullIncident}
          </button>
          <section className="card more" aria-label={s.incident.protectionsTitle}>
            <h2 style={{ fontSize: 16 }}>{s.incident.protectionsTitle}</h2>
            <ProtectionRows d={d} />
          </section>
          <section className="card more" aria-label={s.incident.alertsTitle}>
            <h2 style={{ fontSize: 16 }}>{s.incident.alertsTitle}</h2>
            {d.alerts.length === 0 ? <p className="soft">{s.incident.alertsEmpty}</p> : d.alerts.map((a) => (
              <div className="pair" key={a.id}>
                <span className="mono">{a.rule_key}</span>
                <span className="muted" style={{ textAlign: "right" }}>{s.explain.detector[a.detector] ?? a.detector} · {clockTime(a.started_at)}{a.state === "resolved" ? " ✓" : ""}</span>
              </div>
            ))}
          </section>
          {inc.watch_until && Date.parse(inc.watch_until) > now && <div className="infobox">{s.incident.watchUntil(dateAndTime(inc.watch_until))}</div>}
        </aside>
      </div>
    </div>
  );
}

function ProtectionRows({ d }: { d: IncidentDetail }) {
  const p = d.protections;
  const srv = p.servers[0];
  return (
    <>
      <div className="pair"><span className="muted">{s.protections.killSwitch}</span><span className={p.autoremediation.effective ? "tone-ok" : "tone-warn"}>{p.autoremediation.effective ? s.protections.on : s.protections.off}</span></div>
      <div className="pair"><span className="muted">{s.protections.cooldown} ({d.incident.hostname})</span><span className="mono">{srv && srv.cooldown_remaining_s > 0 ? s.protections.cooldownLeft(duration(srv.cooldown_remaining_s)) : s.protections.cooldownNone}</span></div>
      <div className="pair"><span className="muted">{s.protections.breaker}</span><span>{srv?.paused ? s.protections.breakerOpen : s.protections.breakerClosed(p.circuit_breaker_threshold)}</span></div>
      <div className="pair"><span className="muted">{s.protections.agentPerms}</span><span>{s.protections.commandTypes(p.backend_command_types.length)}</span></div>
    </>
  );
}

export function IncidentPage() {
  const { id = "" } = useParams();
  usePageTitle(`${s.incident.heading(shortId(id))}`);
  const q = useIncident(id);
  if (q.isError && q.error instanceof ApiError && (q.error.status === 404 || q.error.status === 422)) return <EmptyState title={s.incident.notFound} />;
  return <Async q={q} rows={4}>{(d) => <Body d={d} />}</Async>;
}
