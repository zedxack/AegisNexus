import type { ReactNode } from "react";
import { START, SWEEP, angleFor, arcPath, polar, rangeAngles, thresholdArcs, type GaugeScale, type Threshold } from "../lib/gauge";
import { vars } from "./material";

export interface GaugeProps {
  name: string;
  value: number | null;
  scale: GaugeScale;
  /** six tick labels, formatted by the caller (units differ per metric) */
  labels: string[];
  /** adaptive detector: expected value + band (current baseline) */
  expected?: number | null;
  band?: { lo: number; hi: number } | null;
  /** static rules: warn / crit arcs */
  thresholds?: Threshold[];
  /** LCD text in the dial */
  readout: string;
  alarm?: boolean;
  note?: ReactNode;
  aria: string;
}

const C = 90;
const TICKS = Array.from({ length: 21 }, (_, i) => START + (SWEEP / 20) * i);

/** SVG analog gauge: one dial carries all detectors — needle = value, green arc = adaptive band,
 *  triangle = expected value, amber/red arcs = static thresholds, LCD = the exact reading. */
export function AnalogGauge({ name, value, scale, labels, expected, band, thresholds = [], readout, alarm, note, aria }: GaugeProps) {
  const needle = value == null ? null : angleFor(value, scale);
  const th = thresholdArcs(thresholds, scale);
  const bandArc = band ? arcPath(C, C, 62, ...rangeAngles(band.lo, band.hi, scale)) : "";
  // The LCD sits in the gap below the 0/max labels; long readouts get a smaller font, never a wider box.
  const lcdFont = readout.length > 9 ? 15 : 17;
  const lcdW = Math.min(88, Math.max(56, readout.length * lcdFont * 0.5 + 14));
  return (
    <figure className="gauge">
      <svg viewBox="0 0 180 180" role="img" aria-label={aria}>
        <circle cx={C} cy={C} r="89" fill="#6E747C" /><circle cx={C} cy={C} r="86" fill="#D9DDE1" /><circle cx={C} cy={C} r="83" fill="#FBF6EA" />
        {bandArc && <path d={bandArc} fill="none" stroke="rgba(47,125,85,.42)" strokeWidth="10" />}
        {th.warn && <path d={arcPath(C, C, 79, th.warn[0], th.warn[1])} fill="none" stroke="#D99A2B" strokeWidth="5" />}
        {th.crit && <path d={arcPath(C, C, 79, th.crit[0], th.crit[1])} fill="none" stroke="#B23A2E" strokeWidth="5" />}
        <g stroke="#3B3024">
          {TICKS.map((a, i) => {
            const major = i % 2 === 0;
            const p0 = polar(C, C, major ? 68 : 72, a);
            const p1 = polar(C, C, 79, a);
            return <line key={a} x1={p0.x} y1={p0.y} x2={p1.x} y2={p1.y} strokeWidth={major ? 2 : 1} />;
          })}
        </g>
        <g fontFamily="Courier Prime, monospace" fontSize="11" fill="#3B3024" textAnchor="middle" dominantBaseline="central">
          {labels.map((l, i) => { const p = polar(C, C, 49, START + (SWEEP / 5) * i); return <text key={i} x={p.x} y={p.y}>{l}</text>; })}
        </g>
        {expected != null && (
          <g transform={`rotate(${angleFor(expected, scale)} ${C} ${C})`}><path d="M150 90 L141 85 L141 95 Z" fill="#2F7D55" /></g>
        )}
        <rect x={C - lcdW / 2} y="134" width={lcdW} height="22" rx="4" fill="#0D1A13" />
        <text x={C} y="145" textAnchor="middle" dominantBaseline="central" fontFamily="VT323, monospace" fontSize={lcdFont} fill={alarm ? "#FFC857" : "#8CFFB8"}>{readout}</text>
        {needle != null && (
          <g transform={`rotate(${needle} ${C} ${C})`}>
            <g className="needle" style={vars({ "--from": `${-(needle - START)}deg`, transformOrigin: `${C}px ${C}px` })}>
              <path d="M90 86.5 L158 90 L90 93.5 Z" fill="#9B2C22" />
              <line x1="90" y1="90" x2="74" y2="90" stroke="#9B2C22" strokeWidth="4" strokeLinecap="round" />
            </g>
          </g>
        )}
        <circle cx={C} cy={C} r="9" fill="#B08A22" /><circle cx="88" cy="88" r="3.5" fill="#F4DE92" />
      </svg>
      <figcaption>
        <span className="gname">{name}</span>
        {note && <span className="gnote">{note}</span>}
      </figcaption>
    </figure>
  );
}
