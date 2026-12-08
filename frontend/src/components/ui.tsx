import type { UseQueryResult } from "@tanstack/react-query";
import { useEffect, useState, useSyncExternalStore, type ReactNode } from "react";
import { ApiError } from "../api/client";
import type { Health, RiskLevel, Severity } from "../api/types";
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
      {error instanceof Error && !forbidden && <span className="small type">{error.message}</span>}
      {onRetry && <button type="button" className="key" onClick={onRetry}>{s.retry}</button>}
    </div>
  );
}

export function EmptyState({ title, hint }: { title: string; hint?: string }) {
  return (
    <div className="state">
      <h3>{title}</h3>
      {hint && <span className="small">{hint}</span>}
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
