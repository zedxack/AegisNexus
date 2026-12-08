// Hand-written SVG chart of DESIGN.md s.5: thin line + 10 % area, adaptive expected range (CURRENT
// baseline), static thresholds with labels, detection marker, optional disk forecast.
// Focus it and use Left/Right/Home/End to read points.
import { useMemo, useState, type KeyboardEvent, type PointerEvent } from "react";
import type { Forecast, Series } from "../api/types";
import { bandPolygon, makeScale, nearest, polyline, timeTicks, toPoints, yDomain, yTicks } from "../lib/chart";
import { clockHM, clockTime, metricValue, num } from "../lib/format";
import { s } from "../strings";

const W = 600;
const H = 200;

interface Props {
  series: Series;
  title: string;
  height?: number;
  compact?: boolean;
  /** disk only: extend the x axis to the predicted fill time and draw the trend + limit */
  forecast?: Forecast | null;
}

export function LineChart({ series, title, height = 220, compact = false, forecast = null }: Props) {
  const pts = useMemo(() => toPoints(series.points), [series.points]);
  const [idx, setIdx] = useState<number | null>(null);
  const percent = series.metric.endsWith("percent");
  const thresholds = useMemo(() => series.thresholds ?? [], [series.thresholds]);

  const t0 = pts[0]?.t ?? 0;
  const lastT = pts[pts.length - 1]?.t ?? 0;
  const lastV = pts[pts.length - 1]?.v ?? 0;
  const showForecast = Boolean(forecast?.qualifies && forecast.eta_seconds != null && pts.length > 1);
  const t1 = showForecast && forecast ? Math.min(lastT + (forecast.eta_seconds ?? 0) * 1000, lastT + 2 * (lastT - t0)) : lastT;
  const limit = showForecast ? forecast?.limit_percent ?? null : null;
  const dom = useMemo(
    // percent metrics always show the whole 0-100 scale, so levels are comparable at a glance
    () => (percent ? { min: 0, max: 100 } : yDomain(pts, percent, [...thresholds.map((t) => t.threshold), ...(limit != null ? [limit] : [])])),
    [pts, percent, thresholds, limit],
  );
  if (pts.length < 2) return <p className="empty">{s.chart.noPoints}</p>;

  const sc = makeScale(t0, t1, dom, W, H);
  const ready = series.band?.ready === true;
  const band = ready ? bandPolygon(pts, sc) : "";
  const line = polyline(pts, sc);
  const area = `${sc.x(t0)},${H} ${line} ${sc.x(lastT)},${H}`;
  const marks = series.alerts.map((a) => Date.parse(a.first_breach_at ?? a.started_at)).filter((t) => t >= t0 && t <= t1);
  const firstMark = marks.length ? Math.min(...marks) : null;
  const cur = idx == null ? null : pts[idx];

  const moveTo = (clientX: number, el: Element): void => {
    const r = el.getBoundingClientRect();
    const frac = Math.min(1, Math.max(0, (clientX - r.left) / r.width));
    setIdx(nearest(pts, t0 + frac * (t1 - t0)));
  };
  const onKey = (e: KeyboardEvent): void => {
    const cap = pts.length - 1;
    const base = idx ?? cap;
    const next = e.key === "ArrowLeft" ? base - 1 : e.key === "ArrowRight" ? base + 1 : e.key === "Home" ? 0 : e.key === "End" ? cap : null;
    if (next === null) return;
    e.preventDefault();
    setIdx(Math.min(cap, Math.max(0, next)));
  };
  const ticks = yTicks(dom);
  const readout = cur
    ? s.chart.readout(clockTime(new Date(cur.t).toISOString()), metricValue(series.metric, cur.v)) +
      (cur.lo != null && cur.hi != null && ready ? ` · ${s.chart.readoutBand(metricValue(series.metric, cur.lo), metricValue(series.metric, cur.hi))}` : "")
    : "";
  const top = (v: number): number => (sc.y(v) / H) * height;

  return (
    <div className={compact ? "chart compact" : "chart"}>
      <div className={compact ? undefined : "plot"}>
        {!compact && (
          <div className="yaxis mono" aria-hidden="true" style={{ height }}>
            {ticks.map((v) => <span key={v} style={{ top: top(v) }}>{percent || v === 0 ? num(v, 0) : metricValue(series.metric, v)}</span>)}
          </div>
        )}
        <svg viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" style={{ height }} role="img" tabIndex={compact ? undefined : 0}
          aria-label={s.chart.aria(title, series.hostname, pts.length)}
          onPointerMove={compact ? undefined : (e: PointerEvent<SVGSVGElement>) => moveTo(e.clientX, e.currentTarget)}
          onPointerLeave={() => setIdx(null)} onKeyDown={compact ? undefined : onKey} onBlur={() => setIdx(null)}>
          {!compact && ticks.map((v) => <line key={v} className="grid-line" x1="0" x2={W} y1={sc.y(v)} y2={sc.y(v)} vectorEffect="non-scaling-stroke" />)}
          <polygon className="area" points={area} />
          {band && <polygon className="band" points={band} vectorEffect="non-scaling-stroke" />}
          {band && <polyline className="expected" points={polyline(pts, sc, (p) => p.exp)} vectorEffect="non-scaling-stroke" />}
          {thresholds.map((t) => <line key={t.rule_key} className={`th ${t.severity === "critical" ? "crit" : ""}`} x1="0" x2={W} y1={sc.y(t.threshold)} y2={sc.y(t.threshold)} vectorEffect="non-scaling-stroke" />)}
          {limit != null && <line className="th crit" x1="0" x2={W} y1={sc.y(limit)} y2={sc.y(limit)} vectorEffect="non-scaling-stroke" />}
          {marks.map((t, i) => <line key={`${t}-${i}`} className="mark" x1={sc.x(t)} x2={sc.x(t)} y1="0" y2={H} vectorEffect="non-scaling-stroke" />)}
          <polyline className="line" points={line} vectorEffect="non-scaling-stroke" />
          {showForecast && forecast && limit != null && (
            <line className="forecast" x1={sc.x(lastT)} y1={sc.y(lastV)} x2={sc.x(t1)} y2={sc.y(Math.min(limit, lastV + forecast.slope_pph * ((t1 - lastT) / 3.6e6)))} vectorEffect="non-scaling-stroke" />
          )}
          {cur && <line className="cursor" x1={sc.x(cur.t)} x2={sc.x(cur.t)} y1="0" y2={H} vectorEffect="non-scaling-stroke" />}
        </svg>
      </div>
      {(thresholds.length > 0 || !compact) && (
        <div className="labels" aria-hidden="true" style={{ height }}>
          {thresholds.map((t, i) => (
            <span key={t.rule_key} className={t.severity === "critical" ? "tone-crit" : "tone-warn"} style={{ top: Math.max(0, top(t.threshold) - 13), right: 2 + (i % 2) * 120 }}>
              {s.chart.threshold(t.rule_key, metricValue(series.metric, t.threshold))}
            </span>
          ))}
          {!compact && firstMark !== null && (
            // the label sits on the side of the marker that has room
            <span className="tone-warn" style={{ top: height - 14, left: `${(sc.x(firstMark) / W) * 100}%`, transform: sc.x(firstMark) > W / 2 ? "translateX(calc(-100% - 4px))" : "translateX(4px)" }}>{s.chart.anomaly(clockHM(firstMark))}</span>
          )}
        </div>
      )}
      {!compact && (
        <div className="xaxis mono" aria-hidden="true">
          {timeTicks(t0, t1).map((t, i, a) => <span key={t}>{i === a.length - 1 && !showForecast ? s.time.now : clockHM(t)}</span>)}
        </div>
      )}
      {!compact && <div className="readout mono" aria-live="off">{readout}</div>}
    </div>
  );
}

/** Legend + basis note under a chart. */
export function ChartNotes({ series }: { series: Series }) {
  const ready = series.band?.ready === true;
  const sev = new Set((series.thresholds ?? []).map((t) => (t.severity === "critical" ? "crit" : "warn")));
  return (
    <>
      <div className="legend">
        <span><i />{s.chart.actual}</span>
        {ready && <span><i className="band" />{s.chart.expected}</span>}
        {sev.has("warn") && <span><i className="th" />{s.chart.warnLine}</span>}
        {sev.has("crit") && <span><i className="crit" />{s.chart.critLine}</span>}
      </div>
      {series.band && ready && <p className="tiny dim">{s.chart.expectedNote(series.band.detector, series.band.k)}</p>}
      {series.band && !ready && <p className="tiny dim">{s.chart.notReady}</p>}
    </>
  );
}
