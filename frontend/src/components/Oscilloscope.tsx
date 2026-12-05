import { useId, useMemo, useState, type KeyboardEvent, type PointerEvent } from "react";
import type { Forecast, Series } from "../api/types";
import { bandPolygon, makeScale, nearest, polyline, timeTicks, toPoints, yDomain, yTicks } from "../lib/chart";
import { clockHM, clockTime, metricValue, num } from "../lib/format";
import { s } from "../strings";

const W = 600;
const H = 220;

interface Props {
  series: Series;
  title: string;
  height?: number;
  compact?: boolean;
  /** disk only: extend the x axis to the predicted fill time and draw the trend + limit */
  forecast?: Forecast | null;
}

/** CRT oscilloscope: phosphor trace, "kutilgan oraliq" band (CURRENT baseline), expected line,
 *  amber detection marker, optional disk forecast. Focus it and use Left/Right/Home/End. */
export function Oscilloscope({ series, title, height = 240, compact = false, forecast = null }: Props) {
  const clip = useId().replace(/:/g, "");
  const pts = useMemo(() => toPoints(series.points), [series.points]);
  const [idx, setIdx] = useState<number | null>(null);
  const percent = series.metric.endsWith("percent");

  const t0 = pts[0]?.t ?? 0;
  const lastT = pts[pts.length - 1]?.t ?? 0;
  const lastV = pts[pts.length - 1]?.v ?? 0;
  const showForecast = Boolean(forecast?.qualifies && forecast.eta_seconds != null && pts.length > 1);
  const t1 = showForecast && forecast ? Math.min(lastT + (forecast.eta_seconds ?? 0) * 1000, lastT + 2 * (lastT - t0)) : lastT;
  const limit = forecast?.limit_percent;
  const dom = useMemo(() => yDomain(pts, percent, showForecast && limit != null ? [limit] : []), [pts, percent, showForecast, limit]);
  if (pts.length < 2) return <div className="crt"><p className="readout">{s.chart.noPoints}</p></div>;

  const sc = makeScale(t0, t1, dom, W, H);
  const ready = series.band?.ready === true;
  const band = ready ? bandPolygon(pts, sc) : "";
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
  const xt = compact ? [t0, t1] : timeTicks(t0, t1);

  return (
    <div className={`crt ${compact ? "sm" : ""}`}>
      <svg viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" style={{ height }} role="img" tabIndex={compact ? undefined : 0}
        aria-label={s.chart.aria(title, series.hostname, pts.length)}
        onPointerMove={compact ? undefined : (e: PointerEvent<SVGSVGElement>) => moveTo(e.clientX, e.currentTarget)}
        onPointerLeave={() => setIdx(null)} onKeyDown={compact ? undefined : onKey} onBlur={() => setIdx(null)}>
        <defs><clipPath id={clip}><rect className="wipe" x="0" y="0" width={W} height={H} /></clipPath></defs>
        {!compact && (
          <g stroke="rgba(140,255,184,.10)">
            {ticks.map((v) => <line key={`y${v}`} x1="0" x2={W} y1={sc.y(v)} y2={sc.y(v)} vectorEffect="non-scaling-stroke" />)}
            {[1, 2, 3, 4, 5].map((i) => <line key={`x${i}`} x1={(W / 6) * i} x2={(W / 6) * i} y1="0" y2={H} vectorEffect="non-scaling-stroke" />)}
          </g>
        )}
        {band && <polygon points={band} fill="rgba(140,255,184,.10)" stroke="rgba(140,255,184,.35)" strokeDasharray="4 4" vectorEffect="non-scaling-stroke" />}
        {band && <polyline points={polyline(pts, sc, (p) => p.exp)} fill="none" stroke="rgba(140,255,184,.55)" strokeDasharray="2 5" vectorEffect="non-scaling-stroke" />}
        {limit != null && showForecast && <line x1="0" x2={W} y1={sc.y(limit)} y2={sc.y(limit)} stroke="#FF8A7A" strokeDasharray="4 4" vectorEffect="non-scaling-stroke" />}
        {marks.map((t, i) => <line key={`${t}-${i}`} x1={sc.x(t)} x2={sc.x(t)} y1="0" y2={H} stroke="#FFB020" strokeDasharray="3 5" vectorEffect="non-scaling-stroke" />)}
        <polyline clipPath={`url(#${clip})`} points={polyline(pts, sc)} fill="none" stroke="#8CFFB8" strokeWidth="2.2" vectorEffect="non-scaling-stroke" className="phosphor" />
        {showForecast && forecast && limit != null && (
          <line x1={sc.x(lastT)} y1={sc.y(lastV)} x2={sc.x(t1)} y2={sc.y(Math.min(limit, lastV + forecast.slope_pph * ((t1 - lastT) / 3.6e6)))}
            stroke="#FFC857" strokeWidth="2" strokeDasharray="5 5" vectorEffect="non-scaling-stroke" />
        )}
        {cur && <line x1={sc.x(cur.t)} x2={sc.x(cur.t)} y1="0" y2={H} stroke="rgba(255,255,255,.45)" vectorEffect="non-scaling-stroke" />}
      </svg>
      {!compact && ticks.map((v) => (
        <span key={v} className="yl" aria-hidden="true" style={{ top: `calc(14px + ${(sc.y(v) / H) * height}px)` }}>{num(v, v < 10 && v % 1 ? 1 : 0)}</span>
      ))}
      {!compact && (
        <div className="axis" aria-hidden="true">
          {xt.map((t, i, a) => (
            <span key={t}>{i === a.length - 1 && !showForecast ? s.time.now : clockHM(t)}</span>
          ))}
        </div>
      )}
      {!compact && (
        <div className="readout" aria-live="off">
          {readout || (firstMark !== null ? <span className="mark" style={{ color: "#FFB020" }}>▲ {clockHM(firstMark)} {s.chart.anomaly}</span> : " ")}
        </div>
      )}
    </div>
  );
}

/** Legend + basis note under a scope (outside the CRT). */
export function ScopeNotes({ series }: { series: Series }) {
  const ready = series.band?.ready === true;
  return (
    <>
      <div className="scope-legend">
        {ready && <><span className="bandkey" />{s.chart.expected} ({s.chart.expectedBasis})</>}
        <span className="linekey" />{s.chart.actual}
      </div>
      {series.band && ready && <p className="scope-note tiny">{s.chart.expectedNote(series.band.detector, series.band.k)}</p>}
      {series.band && !ready && <p className="scope-note tiny">{s.chart.notReady}</p>}
    </>
  );
}
