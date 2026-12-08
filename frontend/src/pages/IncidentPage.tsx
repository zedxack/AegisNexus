import { useState } from "react";
import { Link, useParams } from "react-router";
import { ApiError } from "../api/client";
import { useAction, useIncident, useSeries } from "../api/hooks";
import type { ActionRow, IncidentDetail } from "../api/types";
import { ApprovalPanel } from "../components/ApprovalPanel";
import { Paperclip } from "../components/icons";
import { Dymo, GreenbarPrintout, Lcd, Led, Ledger, Stamp } from "../components/material";
import { Oscilloscope } from "../components/Oscilloscope";
import { Async, EmptyState, SeverityChip, usePageTitle, useNow } from "../components/ui";
import { buildSummary, headerFacts } from "../lib/explain";
import { clockHM, clockTime, dateAndTime, duration, num, shortId } from "../lib/format";
import { incidentStamp } from "../lib/stamps";
import { timelineItems } from "../lib/timeline";
import { shortTitle } from "../lib/titles";
import { s } from "../strings";

interface Proc { pid?: number; name?: string; cpu_percent?: number; rss_mb?: number }

/** Top processes from the incident's newest succeeded diagnostics.collect action (real agent output). */
function Diagnostics({ actions, host }: { actions: ActionRow[]; host: string }) {
  const diag = actions.find((a) => a.status === "succeeded" && (a.steps ?? []).some((st) => st.type === "diagnostics.collect"));
  const q = useAction(diag?.id);
  const out = (q.data?.output_json ?? []).find((e) => e.type === "diagnostics.collect")?.output as { top_mem?: Proc[]; top_cpu?: Proc[] } | undefined;
  const mem = out?.top_mem?.slice(0, 5) ?? [];
  const cpu = out?.top_cpu?.slice(0, 5) ?? [];
  const right = diag ? `${diag.risk_level} · ${s.incident.diagAuto}${diag.started_at && diag.finished_at ? ` · ${duration((Date.parse(diag.finished_at) - Date.parse(diag.started_at)) / 1000)}` : ""}` : undefined;
  return (
    <div className="more" style={{ flexDirection: "column" }}>
      <GreenbarPrintout title={s.incident.diagHead(host.toUpperCase(), diag?.finished_at ? clockTime(diag.finished_at) : s.none)} right={right} label={s.incident.diagTitle}>
        {!diag ? <p className="type small">{s.incident.diagNone}</p> : q.isPending ? <p className="type small">{s.loading}</p> : mem.length === 0 && cpu.length === 0 ? <p className="type small">{s.incident.diagNone}</p> : (
          [[s.incident.diagMem, mem], [s.incident.diagCpu, cpu]].map(([title, rows]) => (
            <div key={title as string} className="scroll" role="region" aria-label={title as string} tabIndex={0}>
              <table style={{ minWidth: 420 }}>
                <caption>{title as string}</caption>
                <thead><tr><th>{s.incident.pid}</th><th>{s.incident.process}</th><th>{s.incident.memory}</th><th>{s.incident.cpu}</th></tr></thead>
                <tbody>
                  {(rows as Proc[]).map((p, i) => (
                    <tr key={`${p.pid}-${p.name}`} style={i === 0 ? { color: "var(--red)" } : undefined}><td>{p.pid}</td><td>{p.name}</td><td>{p.rss_mb != null ? `${num(p.rss_mb, 1)} MB` : s.none}</td><td>{p.cpu_percent != null ? `${num(p.cpu_percent, 1)} %` : s.none}</td></tr>
                  ))}
                </tbody>
              </table>
            </div>
          ))
        )}
      </GreenbarPrintout>
    </div>
  );
}

const DOT: Record<string, string> = { ok: "", amber: "amber", mute: "mute", red: "red" };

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
  const pendingCount = d.actions.filter((a) => a.status === "pending_approval").length;
  const stamp = incidentStamp({ status: inc.status, pending_approvals: pendingCount });
  const end = inc.resolved_at ? Date.parse(inc.resolved_at) : now;
  const t = shortTitle(inc.title);
  const when = open ? s.incident.since(clockHM(inc.detected_at)) : `${clockHM(inc.detected_at)}–${clockHM(inc.resolved_at)}`;
  const p = d.protections;
  const srv = p.servers[0];

  return (
    <div className={`inc-page stack ${expanded ? "expanded" : ""}`} style={{ gap: 22 }}>
      <Link className="back desk-only" to="/incidents">{s.incident.back}</Link>

      <header className="manila" aria-label={s.incident.headerLabel}>
        <span className="tab">{s.incident.heading(shortId(inc.id))}</span>
        <div className="stack" style={{ gap: 10, flex: "1 1 420px" }}>
          <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: 14 }}>
            <Stamp ink={stamp.ink}>{stamp.text}</Stamp>
            <SeverityChip severity={inc.severity} />
            <Dymo>{inc.hostname}</Dymo>
          </div>
          <h1>{inc.hostname}: {t.title}</h1>
          <span>
            {t.detail && <>{t.detail} · </>}
            {s.incident.startedAt} <span className="type">{clockTime(inc.detected_at)}</span>
            {open ? <> · <b>{duration((end - Date.parse(inc.detected_at)) / 1000)}</b> {s.incident.duration}</> : <> · {s.incident.resolvedAt} <span className="type">{clockTime(inc.resolved_at)}</span></>}
            {" · "}{s.incident.merged(d.alerts.length)}
          </span>
        </div>
        <div style={{ display: "flex", gap: 10, flexWrap: "wrap" }}>
          {facts.map((f) => <div className="lcdfact" key={f.label}><Lcd xl amber={f.warn}>{f.value}</Lcd><span>{f.label}</span></div>)}
        </div>
      </header>

      {/* 390 px pager card (docs/design/v2/DeskPager.dc.html) */}
      <section className="sheet pager-card mini-only" aria-label={s.incident.pagerLabel} style={{ flexDirection: "column" }}>
        <div className="hazard" aria-hidden="true" />
        <div className="sheet-body">
          <div className="spread" style={{ alignItems: "center" }}><Dymo>{inc.hostname}</Dymo><Stamp ink={stamp.ink} small>{stamp.text}</Stamp></div>
          <h1>{t.title}</h1>
          <span className="small muted">{s.incident.sinceShort(when, facts[0]?.value ?? s.none, `${facts[1]?.label.toLowerCase() ?? ""} ${facts[1]?.value ?? s.none}${facts[2] && facts[2].value !== s.none ? `, ${facts[2].value}` : ""}`)}</span>
          {sig && open && miniSeries.data && <Oscilloscope series={miniSeries.data} title={t.title} compact height={76} />}
          <p className="type small" style={{ lineHeight: 1.55 }}>{summary.sentences[0]}</p>
        </div>
      </section>

      <div className="inc-cols">
        <div className="l">
          <section className="paperstack more" aria-label={s.incident.explainTitle} style={{ flexDirection: "column" }}>
            <Paperclip />
            <div style={{ display: "flex", flexWrap: "wrap", alignItems: "baseline", gap: 10, marginBottom: 10 }}>
              <h2 className="serif" style={{ fontSize: 24, fontWeight: 700 }}>{s.incident.explainTitle}</h2>
              <span className="caps">{s.incident.explainLabel} · {s.incident.explainNote}</span>
            </div>
            <p className="summary-text">{summary.sentences.join(" ")}</p>
            <p className="small muted" style={{ marginTop: 12 }}>{s.incident.explainSource(summary.source)}</p>
          </section>
          <Diagnostics actions={d.actions} host={inc.hostname} />
          <div className="more" style={{ flexDirection: "column" }}>
            <Ledger title={s.incident.timelineTitle} note={dateAndTime(inc.detected_at).split(" ")[0]}>
              {items.length === 0 ? <p className="small muted">{s.incident.timelineEmpty}</p> : (
                <ol>
                  {items.map((it) => (
                    <li key={it.key}>
                      <span className={`dot ${DOT[it.tone] ?? ""}`} aria-hidden="true" />
                      <span className="when">{it.tsEnd ? `${clockHM(it.ts)}–${clockHM(it.tsEnd)}` : clockTime(it.ts)}</span>
                      <span className="what">{it.title}{it.count > 1 ? ` ×${it.count}` : ""}</span>
                      {it.sub && <span className="sub">{it.count > 1 ? s.incident.collapsed(it.sub) : it.sub}</span>}
                    </li>
                  ))}
                </ol>
              )}
            </Ledger>
          </div>
        </div>
        <aside className="r">
          <ApprovalPanel detail={d} />
          <button type="button" className="more-toggle" aria-expanded={expanded} onClick={() => setExpanded((v) => !v)}>
            {expanded ? s.incident.lessIncident : s.incident.fullIncident}
          </button>
          <section className="paper more" aria-label={s.incident.protectionsTitle}>
            <h2 style={{ fontSize: 20 }}>{s.incident.protectionsTitle}</h2>
            <div className="lamprow"><Led state={p.autoremediation.effective ? "on" : "red"} /><span className="nm"><span>{s.protections.killSwitch}</span><span>{s.incident.ksSub}</span></span><span className={`st ${p.autoremediation.effective ? "tone-ok" : "tone-crit"}`}>{p.autoremediation.effective ? s.protections.on : s.protections.off}</span></div>
            <div className="lamprow"><Led state={srv && srv.cooldown_remaining_s > 0 ? "amber" : "on"} /><span className="nm"><span>{s.protections.cooldown} · {inc.hostname}</span><span>{s.incident.cooldownSub}</span></span><span className="st">{srv && srv.cooldown_remaining_s > 0 ? s.protections.cooldownLeft(duration(srv.cooldown_remaining_s)) : s.protections.cooldownNone}</span></div>
            <div className="lamprow"><Led state={srv?.paused ? "red" : "on"} /><span className="nm"><span>{s.protections.breaker}</span><span>{s.protections.breakerThreshold(p.circuit_breaker_threshold)}</span></span><span className={`st ${srv?.paused ? "tone-crit" : "tone-ok"}`}>{srv?.paused ? s.protections.breakerOpen : s.protections.breakerClosedShort}</span></div>
            <div className="lamprow"><Led state="on" /><span className="nm"><span>{s.protections.agentPerms}</span><span>{s.incident.permsSub}</span></span><span className="st">{s.protections.commandTypes(p.backend_command_types.length)}</span></div>
          </section>
          <section className="paper more" aria-label={s.incident.alertsTitle}>
            <h2 style={{ fontSize: 20 }}>{s.incident.alertsTitle}</h2>
            {d.alerts.length === 0 ? <p className="small muted">{s.incident.alertsEmpty}</p> : (
              <div style={{ display: "flex", flexWrap: "wrap", gap: 10 }}>
                {d.alerts.map((a) => <Dymo key={a.id} ghost={a.state === "resolved"}>{a.rule_key} · {clockHM(a.started_at)}{a.state === "resolved" ? ` · ${s.incident.alertResolved}` : ""}</Dymo>)}
              </div>
            )}
            <span className="tiny muted">{s.incident.alertsNote}</span>
          </section>
          {inc.watch_until && Date.parse(inc.watch_until) > now && <div className="infobox">{s.incident.watchUntil(dateAndTime(inc.watch_until))}</div>}
        </aside>
      </div>
    </div>
  );
}

export function IncidentPage() {
  const { id = "" } = useParams();
  usePageTitle(`${s.incident.heading(shortId(id))}`);
  const q = useIncident(id);
  if (q.isError && q.error instanceof ApiError && (q.error.status === 404 || q.error.status === 422)) return <EmptyState title={s.incident.notFound} />;
  return <Async q={q} rows={4}>{(d) => <Body d={d} />}</Async>;
}
