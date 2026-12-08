import { Link } from "react-router";
import type { ActionRow, IncidentRow } from "../api/types";
import { clockHM, duration, shortId } from "../lib/format";
import { incidentState } from "../lib/status";
import { shortTitle } from "../lib/titles";
import { s } from "../strings";

/** Incident rows: severity rail, time, title, what happened next, state label. */
export function IncidentList({ rows, actions = [] }: { rows: IncidentRow[]; actions?: ActionRow[] }) {
  return (
    <ul className="rows">
      {rows.map((i) => {
        const t = shortTitle(i.title);
        const st = incidentState(i);
        const done = i.status === "resolved";
        const act = actions.find((a) => a.incident_id === i.id && a.risk_level === "L3") ?? actions.find((a) => a.incident_id === i.id);
        const meta = [
          s.severity[i.severity] ?? i.severity, t.detail, s.incidents.meta(i.alert_count),
          act ? `${act.playbook_key} · ${act.risk_level} · ${s.actions.status[act.status] ?? act.status}` : "",
          done && i.resolved_at ? s.incidents.lasted(duration((Date.parse(i.resolved_at) - Date.parse(i.detected_at)) / 1000)) : "",
        ].filter(Boolean).join(" · ");
        return (
          <li key={i.id}>
            <Link className="irow" to={`/incidents/${i.id}`}>
              <span className={`rail ${done ? "ok" : i.severity === "critical" ? "crit" : "warn"}`} aria-hidden="true" />
              <span className="t mono">{clockHM(i.detected_at)}</span>
              <span><span className="ti"><span className="mono dim">#{shortId(i.id)}</span> {i.hostname} · {t.title}</span><span className="d">{meta}</span></span>
              <span className={`st ${st.tone ? `tone-${st.tone}` : ""}`}>{st.text}</span>
            </Link>
          </li>
        );
      })}
    </ul>
  );
}
