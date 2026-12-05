import { Link, useSearchParams } from "react-router";
import { COUNT_LIMIT, useIncidents, useOverview } from "../api/hooks";
import type { IncidentRow } from "../api/types";
import { CorkBoard, Dymo, Stamp, vars } from "../components/material";
import { Async, EmptyState, usePageTitle, useNow } from "../components/ui";
import { clockHM, duration, shortId } from "../lib/format";
import { countText, pageCoversSince, startOfDay } from "../lib/notes";
import { incidentStamp } from "../lib/stamps";
import { shortTitle } from "../lib/titles";
import { s } from "../strings";

const SEV = ["all", "warning", "critical"] as const;
type Sev = (typeof SEV)[number];
const TILT = ["-1.2deg", "1.4deg", "0.8deg", "-0.6deg", "1.1deg", "-1.6deg", "0.5deg"];

const median = (xs: number[]): number | null => {
  if (!xs.length) return null;
  const a = [...xs].sort((x, y) => x - y);
  const m = Math.floor(a.length / 2);
  return a.length % 2 ? (a[m] as number) : ((a[m - 1] as number) + (a[m] as number)) / 2;
};

function Card({ i, n }: { i: IncidentRow; n: number }) {
  const t = shortTitle(i.title);
  const st = incidentStamp(i);
  const done = i.status === "resolved";
  const pin = done ? "ok" : i.severity === "critical" || i.pending_approvals > 0 ? "crit" : "warn";
  const lasted = done && i.resolved_at ? duration((Date.parse(i.resolved_at) - Date.parse(i.detected_at)) / 1000) : null;
  return (
    <Link to={`/incidents/${i.id}`} className={`card-pinned lift ${i.pending_approvals > 0 ? "yellow" : done ? "done" : ""}`} style={vars({ "--tilt": TILT[n % TILT.length] as string })}>
      <span className={`pin ${pin}`} aria-hidden="true" />
      <div className="spread" style={{ alignItems: "center" }}><Dymo>{i.hostname}</Dymo><span className={`chip ${i.severity === "critical" ? "crit" : "warn"}`}>{s.severity[i.severity] ?? i.severity}</span></div>
      <span className="t">{t.title}</span>
      {t.detail && <span className="meta">{t.detail}</span>}
      <span className="meta">{s.board.meta(clockHM(i.detected_at), i.alert_count)}</span>
      <div className="spread" style={{ alignItems: "center" }}>
        <span className="small muted">{lasted ? s.board.lasted(lasted) : i.pending_approvals > 0 ? s.incidents.pendingBadge(i.pending_approvals) : `№${shortId(i.id)}`}</span>
        <Stamp ink={st.ink} small>{st.text}</Stamp>
      </div>
    </Link>
  );
}

function Column({ title, rows, empty, tilt, complete = true }: { title: string; rows: IncidentRow[]; empty: string; tilt: string; complete?: boolean }) {
  return (
    <div className="cork-col">
      <div className="colhead" style={vars({ "--tilt": tilt })}><span className="pin" aria-hidden="true" /><h2>{title}</h2><span className="type small muted">{countText(rows.length, complete)}</span></div>
      {rows.map((i, n) => <Card key={i.id} i={i} n={n} />)}
      {rows.length === 0 && <div className="cork-empty">{empty}</div>}
    </div>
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
      <section className="pagehead" aria-label={s.incidents.title}>
        <div>
          <h1>{s.board.titleA} <em>{s.board.titleB}</em></h1>
          {overview.data && q.data && <p>{s.board.sub(active.length, active.filter((i) => i.pending_approvals > 0).length, countText(doneToday.length, complete))}</p>}
        </div>
        <div style={{ display: "flex", flexWrap: "wrap", gap: 10, alignItems: "center" }}>
          <div className="seg" role="group" aria-label={s.board.filterSev}>
            {SEV.map((k) => <button key={k} type="button" aria-pressed={sev === k} onClick={() => set("sev", k === "all" ? null : k)}>{s.board.sev[k]}</button>)}
          </div>
          <button type="button" className="switch" aria-pressed={showDone} onClick={() => set("done", showDone ? "0" : null)}>
            <span className="track" aria-hidden="true"><i /></span>{s.board.showDone}
          </button>
        </div>
      </section>

      <Async q={q} rows={3} isEmpty={(d) => d.length === 0 && active.length === 0} empty={<EmptyState title={s.incidents.empty} hint={s.incidents.emptyHint} />}>
        {() => {
          const keep = (i: IncidentRow): boolean => sev === "all" || i.severity === sev;
          const pendingRows = active.filter((i) => i.pending_approvals > 0 && keep(i));
          const openRows = active.filter((i) => i.pending_approvals === 0 && keep(i));
          const doneRows = doneToday.filter(keep);
          const mttr = median(doneToday.flatMap((i) => (i.resolved_at ? [(Date.parse(i.resolved_at) - Date.parse(i.detected_at)) / 1000] : [])));
          return (
            <>
              <section className="kpis" aria-label={s.board.kpis}>
                <div className="paper kpi"><span className="caps">{s.board.kActive}</span><span className="v">{active.length}</span><span className="small muted">{[...new Set(active.map((i) => i.hostname))].join(" · ") || s.none}</span></div>
                <div className="paper kpi"><span className="caps">{s.board.kPending}</span><span className="v">{active.filter((i) => i.pending_approvals > 0).length}</span><span className="small muted">{s.board.kPendingSub}</span></div>
                <div className="paper kpi"><span className="caps">{s.board.kToday}</span><span className="v">{countText(doneToday.length, complete)}</span><span className="small muted">{s.board.kTodaySub}</span></div>
                <div className="paper kpi"><span className="caps">{s.board.kMttr}</span><span className="v">{mttr == null ? s.none : duration(mttr)}</span><span className="small muted">{complete ? s.board.kMttrSub : s.board.kMttrPartial(COUNT_LIMIT)}</span></div>
              </section>
              <CorkBoard label={s.board.board}>
                <Column title={s.board.colOpen} rows={openRows} empty={s.board.emptyOpen} tilt="-1.5deg" />
                <Column title={s.board.colPending} rows={pendingRows} empty={s.board.emptyPending} tilt="1deg" />
                {showDone && <Column title={s.board.colDone} rows={doneRows} empty={s.board.emptyDone} tilt="-0.8deg" complete={complete} />}
              </CorkBoard>
            </>
          );
        }}
      </Async>
    </>
  );
}
