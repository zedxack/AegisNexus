// Hand-written SVG chart math (no chart library). Pure functions: tested in chart.test.ts.

import type { SeriesPoint } from "../api/types";

export interface Pt { t: number; v: number; lo: number | null; hi: number | null; exp: number | null }

export function toPoints(points: SeriesPoint[]): Pt[] {
  return points
    .map((p) => ({
      t: Date.parse(p.ts), v: p.value,
      lo: p.band?.lo ?? null, hi: p.band?.hi ?? null, exp: p.band?.expected ?? null,
    }))
    .filter((p) => Number.isFinite(p.t) && Number.isFinite(p.v))
    .sort((a, b) => a.t - b.t);
}

export interface Domain { min: number; max: number }

/** Y domain: data plus the band, 8 % headroom; percentages never leave 0..100. */
export function yDomain(pts: Pt[], percent: boolean, extra: number[] = []): Domain {
  const vals = [...pts.flatMap((p) => [p.v, p.lo, p.hi]), ...extra].filter((x): x is number => x != null && Number.isFinite(x));
  if (!vals.length) return { min: 0, max: 1 };
  let min = Math.min(...vals);
  let max = Math.max(...vals);
  if (max - min < 1e-9) { min -= 1; max += 1; }
  const pad = (max - min) * 0.08;
  min -= pad; max += pad;
  if (percent) { min = Math.max(0, min); max = Math.min(100, max); }
  else min = Math.max(0, min);
  if (max <= min) max = min + 1;
  return { min, max };
}

export interface Scale { x: (t: number) => number; y: (v: number) => number }
export function makeScale(t0: number, t1: number, d: Domain, w: number, h: number): Scale {
  const span = Math.max(1, t1 - t0);
  const clampY = (v: number): number => Math.min(h, Math.max(0, h - ((v - d.min) / (d.max - d.min)) * h));
  return { x: (t) => ((t - t0) / span) * w, y: clampY };
}

const f = (n: number): string => (Math.round(n * 100) / 100).toString();

export function polyline(pts: Pt[], sc: Scale, pick: (p: Pt) => number | null = (p) => p.v): string {
  return pts.flatMap((p) => { const v = pick(p); return v == null ? [] : [`${f(sc.x(p.t))},${f(sc.y(v))}`]; }).join(" ");
}

export function bandPolygon(pts: Pt[], sc: Scale): string {
  const b = pts.filter((p) => p.lo != null && p.hi != null);
  if (b.length < 2) return "";
  const top = b.map((p) => `${f(sc.x(p.t))},${f(sc.y(p.hi as number))}`);
  const bottom = [...b].reverse().map((p) => `${f(sc.x(p.t))},${f(sc.y(p.lo as number))}`);
  return [...top, ...bottom].join(" ");
}

/** Index of the point closest in time to `t` (binary search), or -1 when empty. */
export function nearest(pts: Pt[], t: number): number {
  if (!pts.length) return -1;
  let lo = 0, hi = pts.length - 1;
  while (hi - lo > 1) {
    const mid = (lo + hi) >> 1;
    if ((pts[mid] as Pt).t < t) lo = mid; else hi = mid;
  }
  return Math.abs((pts[lo] as Pt).t - t) <= Math.abs((pts[hi] as Pt).t - t) ? lo : hi;
}

/** n evenly spaced time ticks including both ends. */
export function timeTicks(t0: number, t1: number, n = 5): number[] {
  return Array.from({ length: n }, (_, i) => t0 + ((t1 - t0) * i) / (n - 1));
}

/** Round-number y ticks inside the domain (about `n`). */
export function yTicks(d: Domain, n = 4): number[] {
  const raw = (d.max - d.min) / n;
  const mag = 10 ** Math.floor(Math.log10(raw || 1));
  const step = [1, 2, 5, 10].map((m) => m * mag).find((c) => c >= raw) ?? raw;
  const first = Math.ceil(d.min / step) * step;
  const out: number[] = [];
  for (let v = first; v <= d.max + 1e-9; v += step) out.push(Math.round(v * 1e6) / 1e6);
  return out;
}

/** Sparkline polyline in a 100x24 box; a flat series is drawn as a calm midline. */
export function sparkline(values: number[], w = 100, h = 24, pad = 2): string {
  if (values.length === 0) return "";
  const min = Math.min(...values), max = Math.max(...values);
  const flat = max - min < 1e-9;
  return values
    .map((v, i) => {
      const x = values.length === 1 ? w : (i / (values.length - 1)) * w;
      const y = flat ? h / 2 : h - pad - ((v - min) / (max - min)) * (h - 2 * pad);
      return `${f(x)},${f(y)}`;
    })
    .join(" ");
}

/** Does the latest spark value sit clearly above the series' own earlier level? (colour hint only) */
export function trendsUp(values: number[]): boolean {
  if (values.length < 6) return false;
  const half = Math.floor(values.length / 2);
  const mean = (a: number[]): number => a.reduce((x, y) => x + y, 0) / a.length;
  const first = mean(values.slice(0, half));
  const last = mean(values.slice(-half));
  return last - first > Math.max(2, Math.abs(first) * 0.1);
}
