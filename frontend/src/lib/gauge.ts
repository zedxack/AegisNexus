// Analog gauge geometry (pure, tested). Angles are SVG degrees (0 = +x, clockwise, y down).
// The dial sweeps 270° from bottom-left (135°) over the top to bottom-right (405° = 45°),
// exactly like docs/design/v2/DeskRack.dc.html.

export const START = 135;
export const SWEEP = 270;

export interface GaugeScale { min: number; max: number }
export interface Threshold { op: string; threshold: number; severity: string }

/** Position of v on the scale, clamped to 0..1 (a pinned needle never leaves the dial). */
export function fraction(v: number, sc: GaugeScale): number {
  const span = sc.max - sc.min;
  if (!(span > 0) || !Number.isFinite(v)) return 0;
  return Math.min(1, Math.max(0, (v - sc.min) / span));
}

export function angleFor(v: number, sc: GaugeScale): number {
  return START + fraction(v, sc) * SWEEP;
}

/** Below / above the scale: the needle is pinned and the readout must say so. */
export function pinned(v: number, sc: GaugeScale): "low" | "high" | null {
  return v < sc.min ? "low" : v > sc.max ? "high" : null;
}

const r2 = (n: number): number => Math.round(n * 10) / 10;

export function polar(cx: number, cy: number, r: number, deg: number): { x: number; y: number } {
  const a = (deg * Math.PI) / 180;
  return { x: r2(cx + r * Math.cos(a)), y: r2(cy + r * Math.sin(a)) };
}

/** Clockwise arc between two angles; "" when the arc is empty. */
export function arcPath(cx: number, cy: number, r: number, a0: number, a1: number): string {
  if (!(a1 - a0 > 0.05)) return "";
  const p0 = polar(cx, cy, r, a0);
  const p1 = polar(cx, cy, r, a1);
  const large = a1 - a0 > 180 ? 1 : 0;
  return `M${p0.x} ${p0.y} A${r} ${r} 0 ${large} 1 ${p1.x} ${p1.y}`;
}

/** Angle range of a value interval on the dial (clamped), e.g. the adaptive band lo..hi. */
export function rangeAngles(lo: number, hi: number, sc: GaugeScale): [number, number] {
  return [angleFor(Math.min(lo, hi), sc), angleFor(Math.max(lo, hi), sc)];
}

/** Warn / crit arcs from the static rules: an upper threshold ("> 90") colours the dial from the
 *  threshold to the end; the warning arc stops where the critical one starts. Lower-bound rules
 *  ("<") colour from the start up to the threshold. Unknown ops draw nothing. */
export function thresholdArcs(th: Threshold[], sc: GaugeScale): { warn: [number, number] | null; crit: [number, number] | null } {
  const pick = (sev: string): Threshold | undefined => th.find((t) => t.severity === sev && t.op !== "==");
  const arc = (t: Threshold | undefined, stopAt: number | null): [number, number] | null => {
    if (!t) return null;
    const upper = t.op === ">" || t.op === ">=";
    const [a0, a1] = upper
      ? [angleFor(t.threshold, sc), stopAt ?? START + SWEEP]
      : [stopAt ?? START, angleFor(t.threshold, sc)];
    return a1 - a0 > 0.05 ? [a0, a1] : null;
  };
  const crit = arc(pick("critical"), null);
  const warnRule = pick("warning");
  const upperWarn = warnRule && (warnRule.op === ">" || warnRule.op === ">=");
  const warn = arc(warnRule, crit ? (upperWarn ? crit[0] : crit[1]) : null);
  return { warn, crit };
}

/** 1-2-5 rounding up: the top of a non-percent scale (network bytes/s). */
export function niceMax(v: number): number {
  if (!(v > 0) || !Number.isFinite(v)) return 1;
  const mag = 10 ** Math.floor(Math.log10(v));
  return ([1, 2, 5, 10].map((m) => m * mag).find((c) => c >= v - 1e-9) as number);
}

/** n + 1 evenly spaced labels from min to max. */
export function scaleTicks(sc: GaugeScale, n = 5): number[] {
  return Array.from({ length: n + 1 }, (_, i) => sc.min + ((sc.max - sc.min) * i) / n);
}
