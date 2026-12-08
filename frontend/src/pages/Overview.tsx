import { Link } from "react-router";
import { pickDisk, useDiskSeries } from "../api/derived";
import { COUNT_LIMIT, useActions, useIncidents, useOverview, useServers } from "../api/hooks";
import type { Kpi, Overview as OverviewData } from "../api/types";
import { useAuth } from "../auth/auth";
import { SummaryCard } from "../components/assistant/SummaryCard";
import { IncidentList } from "../components/IncidentList";
import { KillSwitch } from "../components/KillSwitch";
import { useLive } from "../components/live";
import { PageHead } from "../components/PageHead";
import { ServerCard } from "../components/ServerCard";
import { Async, Card, Dot, EmptyState, LoadingState, Pill, usePageTitle, useNow } from "../components/ui";
import { startOfDay } from "../lib/day";
import { age, duration, headDate, num, shortId } from "../lib/format";
import { s } from "../strings";

function kpiValue(k: Kpi | undefined): { value: string; unit: string } {
  const v = k?.value;
  if (v == null) return { value: s.none, unit: "" };
  if (typeof v === "object") return { value: `${v.detected} / ${v.n}`, unit: "" };
  return k?.unit === "s" ? { value: num(v, 0), unit: ` ${s.units.s}` } : { value: num(v, 1), unit: ` ${k?.unit ?? ""}` };
}

function Kpis({ o }: { o: OverviewData }) {
  const by = (key: string): Kpi | undefined => o.kpis.find((k) => k.key === key);
  const subtle = by("recall_subtle_static");
  const cell = (label: string, v: { value: string; unit: string }, hint: string) => (
    <div className="card kpi"><span className="lab">{label}</span><span className="val">{v.value}<small>{v.unit}</small></span><span className="hint">{hint}</span></div>
  );
  const sources = [...new Set(o.kpis.map((k) => k.source))].join(", ");
  return (
    <section className="stack" style={{ gap: 6 }} aria-label={s.overview.kpiTitle}>
      <div className="kpis">
        {cell(s.overview.kpiMttd, kpiValue(by("mttd_median_s")), s.overview.kpiMttdSub)}
        {cell(s.overview.kpiMttr, kpiValue(by("mttr_median_s")), s.overview.kpiMttrSub)}
        {cell(s.overview.kpiRecall, kpiValue(by("recall_obvious")), s.overview.kpiRecallSub(subtle?.value != null ? kpiValue(subtle).value : null))}
        {cell(s.overview.kpiPending, { value: String(o.pending_approvals.length), unit: "" }, s.overview.kpiPendingSub)}
      </div>
      {sources && <p className="tiny dim">{s.overview.kpiNote(sources)}</p>}
    </section>
  );
}

/** A pending L3 decision is never below the fold (DESIGN.md s.1). */
function Banner({ o, now }: { o: OverviewData; now: number }) {
  const waiting = o.pending_approvals
    .filter((a) => a.phase === "approval" && a.incident_id)
    .sort((a, b) => Date.parse(a.approval_expires_at ?? "") - Date.parse(b.approval_expires_at ?? ""));
  const a = waiting[0];
  if (!a) return null;
  const left = a.approval_expires_at ? (Date.parse(a.approval_expires_at) - now) / 1000 : null;
  return (
    <section className="banner" aria-label={s.incidents.pending}>
      <Dot tone="crit" />
      <div className="text">
        <b>{s.overview.bannerTitle(a.hostname)}</b> <span className="mono">{a.playbook_key}</span> — {a.playbook_name}
        <div className="small mute">
          {s.overview.bannerMeta(shortId(a.incident_id as string), age(a.requested_at, now), left != null && left > 0 ? duration(left) : null)}
          {left != null && left <= 0 ? ` · ${s.overview.bannerExpired}` : ""}
          {waiting.length > 1 ? ` · ${s.overview.bannerMore(waiting.length - 1)}` : ""}
        </div>
      </div>
      <Link className="btn primary" to={`/incidents/${a.incident_id as string}`}>{s.overview.review}</Link>
    </section>
  );
}

export function Overview() {
  usePageTitle(s.overview.title);
  const { me } = useAuth();
  const live = useLive();
  const now = useNow(1000);
  const overview = useOverview();
  const servers = useServers();
  const actions = useActions("", COUNT_LIMIT);
  const resolved = useIncidents("resolved", 20);
  const disks = useDiskSeries(servers.data ?? []);
  const o = overview.data;
  const day = startOfDay(now);
  const doneToday = (resolved.data ?? []).filter((i) => i.resolved_at && Date.parse(i.resolved_at) >= day);
  const list = [...(o?.active_incidents ?? []), ...doneToday].slice(0, 6);
  const lastMs = o?.last_data_age_s != null ? overview.dataUpdatedAt - o.last_data_age_s * 1000 : null;

  return (
    <>
      <PageHead title={s.overview.title}
        sub={<span className="mono">{headDate(now)}{live ? ` · ${s.live.connected}` : ""} · {lastMs ? s.live.lastData(age(new Date(lastMs).toISOString(), now)) : s.live.noData}</span>}>
        {o && <Pill tone={o.autoremediation.effective ? "ok" : "crit"}>{s.killswitch.pill(o.autoremediation.effective)}</Pill>}
        {o && <KillSwitch compact state={o.autoremediation} role={me?.role} />}
      </PageHead>

      {o && <Banner o={o} now={now} />}
      <Async q={overview} rows={1}>{(ov) => <Kpis o={ov} />}</Async>

      <Async q={servers} rows={2} isEmpty={(d) => d.length === 0} empty={<EmptyState title={s.overview.noServers} hint={s.overview.noServersHint} />}>
        {(rows) => (
          <section className="grid3" aria-label={s.overview.serversTitle}>
            {rows.map((x) => <ServerCard key={x.id} srv={x} now={now} disk={pickDisk(disks.items.filter((d) => d.host === x.hostname)).best ?? undefined} />)}
          </section>
        )}
      </Async>

      <div className="cols two">
        <Card title={s.overview.today} link={<Link to="/incidents">{s.overview.todayAll}</Link>}>
          {!o || resolved.isPending ? <LoadingState rows={2} h={48} />
            : list.length === 0 ? <p className="small mute">{s.overview.todayEmpty}</p>
            : <IncidentList rows={list} actions={actions.data} />}
        </Card>
        <SummaryCard />
      </div>
    </>
  );
}
