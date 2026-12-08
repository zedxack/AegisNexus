import { useSearchParams } from "react-router";
import { COUNT_LIMIT, useIncidents, useOverview } from "../api/hooks";
import type { IncidentRow } from "../api/types";
import { IncidentList } from "../components/IncidentList";
import { PageHead } from "../components/PageHead";
import { Async, Card, EmptyState, usePageTitle, useNow } from "../components/ui";
import { countText, median, pageCoversSince, startOfDay } from "../lib/day";
import { duration } from "../lib/format";
import { s } from "../strings";

const SEV = ["all", "warning", "critical"] as const;
type Sev = (typeof SEV)[number];

function Group({ title, rows, empty, complete = true }: { title: string; rows: IncidentRow[]; empty: string; complete?: boolean }) {
  return (
    <Card title={title} link={<span className="st">{countText(rows.length, complete)}</span>}>
      {rows.length === 0 ? <p className="small mute">{empty}</p> : <IncidentList rows={rows} />}
    </Card>
  );
}

export function Incidents() {
  usePageTitle(s.incidents.title);
  const [params, setParams] = useSearchParams();
  const sev = (SEV as readonly string[]).includes(params.get("sev") ?? "") ? (params.get("sev") as Sev) : "all";
  const showDone = params.get("done") !== "0";
  const set = (k: string, v: string | null): void => setParams((p) => { const n = new URLSearchParams(p); if (v == null) n.delete(k); else n.set(k, v); return n; }, { replace: true });
  // Active incidents: the overview's server-side list (one open incident per server, not cut by a page);
  // resolved: the newest COUNT_LIMIT resolved rows, enough for "today" or marked "N+" when cut.
  const overview = useOverview();
  const q = useIncidents("resolved", COUNT_LIMIT);
  const now = useNow(60_000);
  const day = startOfDay(now);
  const active = overview.data?.active_incidents ?? [];
  const resolvedRows = q.data ?? [];
  const doneToday = resolvedRows.filter((i) => i.resolved_at && Date.parse(i.resolved_at) >= day);
  // the resolved list is ordered by detected_at: a page reaching back before today holds every incident resolved today
  const complete = pageCoversSince(resolvedRows.map((i) => ({ ts: i.detected_at })), COUNT_LIMIT, day);

  return (
    <>
      <PageHead title={s.incidents.title} sub={overview.data && q.data ? s.incidents.sub(active.length, active.filter((i) => i.pending_approvals > 0).length, countText(doneToday.length, complete)) : undefined}>
        <div className="seg" role="group" aria-label={s.incidents.filterSev}>
          {SEV.map((k) => <button key={k} type="button" aria-pressed={sev === k} onClick={() => set("sev", k === "all" ? null : k)}>{s.incidents.sev[k]}</button>)}
        </div>
        <label className="check">
          <input type="checkbox" checked={showDone} onChange={(e) => set("done", e.target.checked ? null : "0")} />
          <span>{s.incidents.showDone}</span>
        </label>
      </PageHead>

      <Async q={q} rows={3} isEmpty={(d) => d.length === 0 && active.length === 0} empty={<EmptyState title={s.incidents.empty} hint={s.incidents.emptyHint} />}>
        {() => {
          const keep = (i: IncidentRow): boolean => sev === "all" || i.severity === sev;
          const mttr = median(doneToday.flatMap((i) => (i.resolved_at ? [(Date.parse(i.resolved_at) - Date.parse(i.detected_at)) / 1000] : [])));
          const cell = (label: string, value: string, hint: string) => <div className="card kpi"><span className="lab">{label}</span><span className="val">{value}</span><span className="hint">{hint}</span></div>;
          return (
            <>
              <section className="kpis" aria-label={s.incidents.kpis}>
                {cell(s.incidents.kActive, String(active.length), [...new Set(active.map((i) => i.hostname))].join(" · ") || s.none)}
                {cell(s.incidents.kPending, String(active.filter((i) => i.pending_approvals > 0).length), s.incidents.kPendingSub)}
                {cell(s.incidents.kToday, countText(doneToday.length, complete), s.incidents.kTodaySub)}
                {cell(s.incidents.kMttr, mttr == null ? s.none : duration(mttr), complete ? s.incidents.kMttrSub : s.incidents.kMttrPartial(COUNT_LIMIT))}
              </section>
              <Group title={s.incidents.colPending} rows={active.filter((i) => i.pending_approvals > 0 && keep(i))} empty={s.incidents.emptyPending} />
              <Group title={s.incidents.colOpen} rows={active.filter((i) => i.pending_approvals === 0 && keep(i))} empty={s.incidents.emptyOpen} />
              {showDone && <Group title={s.incidents.colDone} rows={doneToday.filter(keep)} empty={s.incidents.emptyDone} complete={complete} />}
            </>
          );
        }}
      </Async>
    </>
  );
}
