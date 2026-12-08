import { Link } from "react-router";
import type { DiskCandidate } from "../api/derived";
import type { ServerRow } from "../api/types";
import { sparkline } from "../lib/chart";
import { age, duration, percent, roleName } from "../lib/format";
import { healthTone, loadTone } from "../lib/status";
import { s } from "../strings";
import { Dot, HealthChip } from "./ui";

const BARS = ["cpu", "mem", "disk"] as const;
const COLOR = { ok: "var(--ok)", warn: "var(--warn)", crit: "var(--crit)", "": "var(--accent)" };

function Spark({ values, color, label, id }: { values: number[]; color: string; label: string; id: string }) {
  const line = sparkline(values, 300, 56, 4);
  return (
    <svg className="spark" viewBox="0 0 300 56" preserveAspectRatio="none" role="img" aria-label={label}>
      <defs><linearGradient id={id} x1="0" y1="0" x2="0" y2="1"><stop offset="0" stopColor={color} stopOpacity="0.28" /><stop offset="1" stopColor={color} stopOpacity="0" /></linearGradient></defs>
      {line && <polygon points={`0,56 ${line} 300,56`} fill={`url(#${id})`} />}
      {line && <polyline points={line} fill="none" stroke={color} strokeWidth="1.6" vectorEffect="non-scaling-stroke" />}
    </svg>
  );
}

export function ServerCard({ srv, disk, now }: { srv: ServerRow; disk: DiskCandidate | undefined; now: number }) {
  const tone = healthTone(srv.health);
  const fc = disk?.series.forecast;
  const note = fc?.qualifies && fc.eta_seconds != null ? s.card.diskEta(disk?.label ?? "", duration(fc.eta_seconds))
    : srv.firing_alerts > 0 ? s.card.firing(srv.firing_alerts)
    : srv.health === "healthy" ? s.card.stable : s.health[srv.health] ?? srv.health;
  return (
    <article className="card srv" aria-label={srv.hostname}>
      <div className="head">
        <Dot tone={tone} />
        <div>
          <Link className="host mono" to={`/servers/${encodeURIComponent(srv.hostname)}`} aria-label={s.card.open(srv.hostname)}>{srv.hostname}</Link>
          <div className="role">{[srv.display_name, roleName(srv.role)].filter(Boolean).join(" · ")}</div>
        </div>
        <HealthChip health={srv.health} />
      </div>
      <Spark values={srv.metrics.cpu.spark} color={COLOR[tone]} label={s.chart.spark(srv.hostname)} id={`spark-${srv.id}`} />
      <div className="tiny dim">{s.chart.sparkLabel}</div>
      <div className="bars">
        {BARS.map((k) => {
          const v = srv.metrics[k].value;
          return (
            <div className="meter" key={k}>
              <span>{s.channels[k]}</span>
              <span className="bar" aria-hidden="true"><i className={loadTone(v)} style={{ width: `${Math.min(100, v ?? 0)}%` }} /></span>
              <span className="v">{percent(v)}</span>
            </div>
          );
        })}
      </div>
      <div className="foot"><span>{note}</span><span className="mono dim">{srv.last_seen_at ? s.card.seen(age(srv.last_seen_at, now)) : s.none}</span></div>
    </article>
  );
}
