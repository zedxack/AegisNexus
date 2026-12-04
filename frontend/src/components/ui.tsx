import type { UseQueryResult } from "@tanstack/react-query";
import { useEffect, useState, useSyncExternalStore, type ReactNode } from "react";
import { ApiError } from "../api/client";
import type { Health, RiskLevel, Severity } from "../api/types";
import { sparkline } from "../lib/chart";
import { s } from "../strings";

export const useNow = (everyMs = 1000): number => {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => { const id = setInterval(() => setNow(Date.now()), everyMs); return () => clearInterval(id); }, [everyMs]);
  return now;
};

export function useMedia(query: string): boolean {
  return useSyncExternalStore(
    (cb) => { const m = window.matchMedia(query); m.addEventListener("change", cb); return () => m.removeEventListener("change", cb); },
    () => window.matchMedia(query).matches,
    () => false,
  );
}

export function usePageTitle(title: string): void {
  useEffect(() => { document.title = `${title} · ${s.appName}`; }, [title]);
}

const tone = (h: Health | Severity | string): "ok" | "warn" | "crit" | "" =>
  h === "healthy" ? "ok" : h === "warning" || h === "info" || h === "maintenance" ? "warn" : h === "critical" || h === "offline" ? "crit" : "";

export const HealthChip = ({ health }: { health: Health }) => <span className={`chip ${tone(health)}`}>{s.health[health] ?? health}</span>;
export const SeverityChip = ({ severity }: { severity: Severity }) => <span className={`chip ${tone(severity)}`}>{s.severity[severity] ?? severity}</span>;
export const RiskChip = ({ level }: { level: RiskLevel }) => <span className="risk">{level}</span>;

export function Skeleton({ h = 80 }: { h?: number }) {
  return <div className="skel" style={{ height: h }} aria-hidden="true" />;
}

export function LoadingState({ rows = 3, label = s.loading }: { rows?: number; label?: string }) {
  return (
    <div role="status" aria-live="polite" style={{ display: "grid", gap: 12 }}>
      <span className="sr-only">{label}</span>
      {Array.from({ length: rows }, (_, i) => <Skeleton key={i} h={72} />)}
    </div>
  );
}

export function ErrorState({ error, onRetry }: { error: unknown; onRetry?: () => void }) {
  const forbidden = error instanceof ApiError && error.status === 403;
  return (
    <div className="state" role="alert">
      <h3>{forbidden ? s.states.forbidden : s.states.errorTitle}</h3>
      {!forbidden && <span>{s.states.errorBody}</span>}
      {error instanceof Error && !forbidden && <span className="small mono muted">{error.message}</span>}
      {onRetry && <button type="button" className="btn" onClick={onRetry}>{s.retry}</button>}
    </div>
  );
}

export function EmptyState({ title, hint }: { title: string; hint?: string }) {
  return (
    <div className="state">
      <h3>{title}</h3>
      {hint && <span>{hint}</span>}
    </div>
  );
}

/** One place for loading / error / data. An empty-array check is the caller's (`isEmpty`). */
export function Async<T>({ q, children, rows, isEmpty, empty }: {
  q: UseQueryResult<T>; children: (data: T) => ReactNode; rows?: number;
  isEmpty?: (d: T) => boolean; empty?: ReactNode;
}) {
  if (q.isPending) return <LoadingState rows={rows} />;
  if (q.isError) return <ErrorState error={q.error} onRetry={() => void q.refetch()} />;
  if (isEmpty?.(q.data)) return <>{empty}</>;
  return <>{children(q.data)}</>;
}

export function Spark({ values, tone: t = "" }: { values: number[]; tone?: "warn" | "crit" | "" }) {
  const color = t === "warn" ? "var(--amber)" : t === "crit" ? "var(--red)" : "var(--text)";
  return (
    <svg viewBox="0 0 100 24" preserveAspectRatio="none" aria-hidden="true">
      <polyline points={sparkline(values)} fill="none" stroke={color} strokeWidth="1.5" vectorEffect="non-scaling-stroke" />
    </svg>
  );
}

export function Logo({ size = 28 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 28 28" aria-hidden="true">
      <path d="M14 2 25 7v7c0 6.5-4.6 10.8-11 12-6.4-1.2-11-5.5-11-12V7z" fill="none" stroke="var(--accent)" strokeWidth="2" />
      <path d="M8 15h3l2-5 3 9 2-4h2" fill="none" stroke="var(--accent)" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}
