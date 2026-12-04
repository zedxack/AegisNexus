import { useMemo, useState, type KeyboardEvent, type PointerEvent } from "react";
import type { Forecast, Series } from "../api/types";
import { bandPolygon, makeScale, nearest, polyline, timeTicks, toPoints, yDomain, yTicks } from "../lib/chart";
import { clockHM, clockTime, metricValue, num } from "../lib/format";
import { s } from "../strings";

const W = 600;

interface Props {
  series: Series;
  title: string;
  height?: number;
  compact?: boolean;
  /** disk only: extend the x axis to the predicted fill time and draw the trend + limit */
  forecast?: Forecast | null;
}

/** Hand-written SVG chart: actual line, "kutilgan oraliq" band (current baseline), anomaly markers,
 *  optional disk forecast. Keyboard: focus the chart and use Left/Right/Home/End. */
export function SeriesChart({ series, title, height = 220, compact = false, forecast = null }: Props) {
  const pts = useMemo(() => toPoints(series.points), [series.points]);
  const [idx, setIdx] = useState<number | null>(null);
  const percent = series.metric.endsWith("percent");
  const H = 200;

  const t0 = pts[0]?.t ?? 0;
  const lastT = pts[pts.length - 1]?.t ?? 0;
  const lastV = pts[pts.length - 1]?.v ?? 0;
  const showForecast = Boolean(forecast?.qualifies && forecast.eta_seconds != null && pts.length > 1);
  // x axis end: the data end, or (forecast) the ETA, but never further than 2x the window
  const t1 = showForecast && forecast
    ? Math.min(lastT + (forecast.eta_seconds ?? 0) * 1000, lastT + 2 * (lastT - t0))
    : lastT;
  const limit = forecast?.limit_percent;
  const dom = useMemo(() => yDomain(pts, percent, showForecast && limit != null ? [limit] : []), [pts, percent, showForecast, limit]);
  if (pts.length < 2) return <div className="state"><span>{s.chart.noPoints}</span></div>;

  const sc = makeScale(t0, t1, dom, W, H);
  const ready = series.band?.ready === true;
  const band = ready ? bandPolygon(pts, sc) : "";
  const marks = series.alerts
    .map((a) => Date.parse(a.first_breach_at ?? a.started_at))
    .filter((t) => t >= t0 && t <= t1);
  const firstMark = marks.length ? Math.min(...marks) : null;
  const cur = idx == null ? null : pts[idx];

  const moveTo = (clientX: number, el: Element): void => {
    const r = el.getBoundingClientRect();
    const frac = Math.min(1, Math.max(0, (clientX - r.left) / r.width));
    setIdx(nearest(pts, t0 + frac * (lastT - t0) * ((t1 - t0) / Math.max(1, lastT - t0))));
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

  return (
    <div style={{ display: "grid", gap: compact ? 6 : 10 }}>
      {!compact && (
        <div className="legend">
          {ready && <span><i className="lg-band" />{s.chart.expected} · {s.chart.expectedBasis}</span>}
          <span><i className="lg-line" />{s.chart.actual}</span>
          {firstMark !== null && <span><i className="lg-dot" />{s.chart.anomaly}</span>}
          {showForecast && <span><i className="lg-line" style={{ borderTopStyle: "dashed", borderColor: "var(--amber)" }} />{s.chart.forecastLine}</span>}
        </div>
      )}
      <div className="chartwrap">
        <svg
          className="chart" viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" style={{ height }}
          role="img" tabIndex={0} aria-label={s.chart.aria(title, series.hostname, pts.length)}
          onPointerMove={(e: PointerEvent<SVGSVGElement>) => moveTo(e.clientX, e.currentTarget)}
          onPointerLeave={() => setIdx(null)} onKeyDown={onKey} onBlur={() => setIdx(null)}
        >
          {!compact && ticks.map((v) => <line key={v} x1="0" x2={W} y1={sc.y(v)} y2={sc.y(v)} stroke="var(--line)" vectorEffect="non-scaling-stroke" />)}
          {band && <polygon points={band} fill="rgba(94,234,212,0.14)" stroke="rgba(94,234,212,0.45)" vectorEffect="non-scaling-stroke" />}
          {band && <polyline points={polyline(pts, sc, (p) => p.exp)} fill="none" stroke="var(--accent)" strokeDasharray="4 4" vectorEffect="non-scaling-stroke" />}
          {limit != null && showForecast && <line x1="0" x2={W} y1={sc.y(limit)} y2={sc.y(limit)} stroke="var(--red)" strokeDasharray="4 4" vectorEffect="non-scaling-stroke" />}
          {marks.map((t) => <line key={t} x1={sc.x(t)} x2={sc.x(t)} y1="0" y2={H} stroke="var(--amber)" strokeDasharray="3 5" vectorEffect="non-scaling-stroke" />)}
          <polyline points={polyline(pts, sc)} fill="none" stroke="var(--text)" strokeWidth="2" vectorEffect="non-scaling-stroke" />
          {showForecast && forecast && limit != null && (
            <line x1={sc.x(lastT)} y1={sc.y(lastV)} x2={sc.x(t1)} y2={sc.y(Math.min(limit, lastV + forecast.slope_pph * ((t1 - lastT) / 3.6e6)))}
              stroke="var(--amber)" strokeWidth="2" strokeDasharray="5 5" vectorEffect="non-scaling-stroke" />
          )}
          {cur && <line x1={sc.x(cur.t)} x2={sc.x(cur.t)} y1="0" y2={H} stroke="var(--soft)" vectorEffect="non-scaling-stroke" />}
        </svg>
        {!compact && ticks.map((v) => (
          <span key={v} className="yl" style={{ top: `${(sc.y(v) / H) * 100}%` }}>{num(v, v < 10 && v % 1 ? 1 : 0)}</span>
        ))}
      </div>
      <div className={compact ? "xaxis" : "xaxis"} aria-hidden="true">
        {(compact ? [t0, t1] : timeTicks(t0, t1)).map((t, i, a) => (
          <span key={t}>{i === a.length - 1 && !showForecast ? s.time.now : clockHM(t)}</span>
        ))}
      </div>
      {firstMark !== null && !compact && <div className="small tone-warn mono">▲ {clockHM(firstMark)} {s.chart.anomaly}</div>}
      {!compact && <div className="readout" aria-live="off">{readout}</div>}
      {!compact && series.band && ready && <p className="note-line">{s.chart.expectedNote(series.band.detector, series.band.k)}</p>}
      {!compact && series.band && !ready && <p className="note-line">{s.chart.notReady}</p>}
    </div>
  );
}
