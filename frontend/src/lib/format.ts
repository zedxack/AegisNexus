import { s } from "../strings";

/** Uzbek decimal comma, no locale/ICU dependence (identical in browser, jsdom and CI). */
export function num(v: number, digits = 0): string {
  if (!Number.isFinite(v)) return s.none;
  const fixed = v.toFixed(digits);
  return (Object.is(Number(fixed), -0) ? fixed.replace("-", "") : fixed).replace(".", ",");
}

export function percent(v: number | null | undefined, digits = 0): string {
  return v == null ? s.none : `${num(v, digits)} %`;
}

/** Above this many sigmas the exact number means nothing to an operator (a flat baseline can give
 *  +80σ); the display is capped, the API value is untouched. */
export const SIGMA_CAP = 10;

export function sigma(v: number | null | undefined): string {
  if (v == null || !Number.isFinite(v)) return s.none;
  if (v > SIGMA_CAP) return `>${SIGMA_CAP}σ`;
  if (v < -SIGMA_CAP) return `<−${SIGMA_CAP}σ`;
  return `${v >= 0 ? "+" : "−"}${num(Math.abs(v), 1)}σ`;
}

export function bytesPerSec(v: number | null | undefined): string {
  if (v == null) return s.none;
  const units: [number, string][] = [[1e9, "GB/s"], [1e6, "MB/s"], [1e3, "KB/s"]];
  for (const [size, label] of units) if (v >= size) return `${num(v / size, 1)} ${label}`;
  return `${num(v, 0)} B/s`;
}

export function bytes(v: number | null | undefined): string {
  if (v == null) return s.none;
  const units: [number, string][] = [[1e9, "GB"], [1e6, "MB"], [1e3, "KB"]];
  for (const [size, label] of units) if (v >= size) return `${num(v / size, 1)} ${label}`;
  return `${num(v, 0)} B`;
}

/** 95 -> "1 daq 35 s", 3700 -> "1 soat 2 daq", 45 -> "45 s". Two most significant parts. */
export function duration(totalSeconds: number): string {
  const t = Math.max(0, Math.round(totalSeconds));
  const d = Math.floor(t / 86400);
  const h = Math.floor((t % 86400) / 3600);
  const m = Math.floor((t % 3600) / 60);
  const sec = t % 60;
  const parts: [number, string][] = [[d, s.time.day], [h, s.time.hour], [m, s.time.min], [sec, s.time.sec]];
  const shown = parts.filter(([n]) => n > 0).slice(0, 2);
  return shown.length ? shown.map(([n, u]) => `${n} ${u}`).join(" ") : `0 ${s.time.sec}`;
}

export function age(iso: string | null | undefined, nowMs: number): string {
  if (!iso) return s.none;
  const diff = (nowMs - Date.parse(iso)) / 1000;
  if (!Number.isFinite(diff)) return s.none;
  return diff < 1 ? s.time.now : s.time.ago(duration(diff));
}

const clock = new Intl.DateTimeFormat("en-GB", { hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false });
const clockShort = new Intl.DateTimeFormat("en-GB", { hour: "2-digit", minute: "2-digit", hour12: false });
const dateTime = new Intl.DateTimeFormat("en-GB", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false });

export function clockTime(iso: string | null | undefined): string {
  return iso ? clock.format(new Date(iso)) : s.none;
}
export function clockHM(iso: string | number | null | undefined): string {
  return iso == null ? s.none : clockShort.format(new Date(iso));
}
export function dateAndTime(iso: string | null | undefined): string {
  return iso ? dateTime.format(new Date(iso)).replace(",", "") : s.none;
}

/** First 8 hex chars, the same short id the operator CLI prints (CLI uses [:8]). */
export function shortId(id: string): string {
  return id.slice(0, 8);
}

export function metricTitle(metric: string): string {
  return s.metricNames[metric] ?? metric;
}

/** Value with the unit that belongs to the metric. */
export function metricValue(metric: string, v: number | null | undefined): string {
  if (v == null) return s.none;
  if (metric.endsWith("_bps")) return bytesPerSec(v);
  if (metric.endsWith("_bytes")) return bytes(v);
  if (metric.endsWith("percent")) return percent(v, v < 10 ? 1 : 0);
  if (metric === "service.up") return v >= 1 ? s.yes : s.no;
  return num(v, Number.isInteger(v) || Math.abs(v) >= 10 ? 0 : 1);
}

export function labelled(metric: string, label: string): string {
  const base = metricTitle(metric);
  return label ? `${base} ${label}` : base;
}

/** Human server role ("db" -> "Maʼlumotlar bazasi"); unknown roles are shown as they are. */
export function roleName(role: string | null | undefined): string {
  if (!role) return s.none;
  return s.serverRoles[role] ?? role;
}

/** "HH:MM" countdown text for an LCD: 9:41, 1:02:05. */
export function countdown(seconds: number): string {
  const t = Math.max(0, Math.floor(seconds));
  const h = Math.floor(t / 3600);
  const m = Math.floor((t % 3600) / 60);
  const sec = String(t % 60).padStart(2, "0");
  return h > 0 ? `${h}:${String(m).padStart(2, "0")}:${sec}` : `${m}:${sec}`;
}

/** "08-dek 2026 · 06:18 (UTC+5)" in the operator's own time zone. */
export function headDate(ms: number): string {
  const d = new Date(ms);
  const two = (n: number): string => String(n).padStart(2, "0");
  const off = -d.getTimezoneOffset();
  const offset = `${off >= 0 ? "+" : "−"}${Math.floor(Math.abs(off) / 60)}${Math.abs(off) % 60 ? `:${two(Math.abs(off) % 60)}` : ""}`;
  return s.dates.head(two(d.getDate()), s.dates.months[d.getMonth()] as string, d.getFullYear(), `${two(d.getHours())}:${two(d.getMinutes())}`, offset);
}
