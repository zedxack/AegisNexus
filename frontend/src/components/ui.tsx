import type { UseQueryResult } from "@tanstack/react-query";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { ApiError } from "../api/client";
import type { Health, RiskLevel, Severity } from "../api/types";
import { healthTone, type Tone } from "../lib/status";
import { s } from "../strings";

export const useNow = (everyMs = 1000): number => {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => { const id = setInterval(() => setNow(Date.now()), everyMs); return () => clearInterval(id); }, [everyMs]);
  return now;
};

export function usePageTitle(title: string): void {
  useEffect(() => { document.title = `${title} · ${s.appName}`; }, [title]);
}

export const Chip = ({ tone, children }: { tone: Tone | "accent"; children: ReactNode }) => <span className={`chip ${tone}`}>{children}</span>;
export const HealthChip = ({ health }: { health: Health }) => <Chip tone={healthTone(health)}>{s.health[health] ?? health}</Chip>;
export const SeverityChip = ({ severity }: { severity: Severity }) => <Chip tone={healthTone(severity)}>{s.severity[severity] ?? severity}</Chip>;
export const RiskChip = ({ level }: { level: RiskLevel }) => <Chip tone={level === "L3" ? "warn" : ""}>{level}</Chip>;
export const Dot = ({ tone }: { tone: Tone }) => <span className={`dot ${tone}`} aria-hidden="true" />;
export const Pill = ({ tone, children }: { tone: Tone; children: ReactNode }) => <span className="pill"><Dot tone={tone} />{children}</span>;

/** Card with a titled head; the title also names the region for screen readers. */
export function Card({ title, link, className = "", children, label }: { title?: ReactNode; link?: ReactNode; className?: string; children: ReactNode; label?: string }) {
  const name = label ?? (typeof title === "string" ? title : undefined);
  return (
    <section className={`card ${className}`} aria-label={name}>
      {(title || link) && <div className="cardhead">{title ? <h2>{title}</h2> : <span />}{link}</div>}
      {children}
    </section>
  );
}

export function Skeleton({ h = 80 }: { h?: number }) {
  return <div className="skel" style={{ height: h }} aria-hidden="true" />;
}

export function LoadingState({ rows = 3, label = s.loading, h = 72 }: { rows?: number; label?: string; h?: number }) {
  return (
    <div role="status" aria-live="polite" className="stack">
      <span className="sr-only">{label}</span>
      {Array.from({ length: rows }, (_, i) => <Skeleton key={i} h={h} />)}
    </div>
  );
}

export function ErrorState({ error, onRetry }: { error: unknown; onRetry?: () => void }) {
  const forbidden = error instanceof ApiError && error.status === 403;
  return (
    <div className="empty" role="alert">
      <h3>{forbidden ? s.states.forbidden : s.states.errorTitle}</h3>
      {!forbidden && <span>{s.states.errorBody}</span>}
      {error instanceof Error && !forbidden && <span className="small mono">{error.message}</span>}
      {onRetry && <button type="button" className="btn" onClick={onRetry}>{s.retry}</button>}
    </div>
  );
}

export function EmptyState({ title, hint }: { title: string; hint?: string }) {
  return (
    <div className="empty">
      <h2>{title}</h2>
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

/** Modal confirmation on the native <dialog>: focus is trapped and Esc cancels. */
export function ConfirmDialog({ title, text, confirm, cancel, danger, busy, onConfirm, onCancel }: {
  title: string; text: string; confirm: string; cancel: string; danger?: boolean; busy?: boolean; onConfirm: () => void; onCancel: () => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const d = ref.current;
    const opener = document.activeElement;
    d?.showModal();
    // by now React has removed the dialog, so the browser cannot return focus by itself
    return () => { d?.close(); if (opener instanceof HTMLElement) opener.focus(); };
  }, []);
  return (
    <dialog ref={ref} aria-labelledby="confirm-title" aria-describedby="confirm-text" onCancel={(e) => { e.preventDefault(); onCancel(); }}>
      <h2 id="confirm-title">{title}</h2>
      <p id="confirm-text" className="mute">{text}</p>
      <div className="row" style={{ justifyContent: "flex-end" }}>
        <button type="button" className="btn ghost" onClick={onCancel}>{cancel}</button>
        <button type="button" className={`btn ${danger ? "danger" : "primary"}`} disabled={busy} onClick={onConfirm}>{confirm}</button>
      </div>
    </dialog>
  );
}
