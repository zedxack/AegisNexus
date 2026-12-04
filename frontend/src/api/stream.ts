import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { getJson } from "./client";
import type { Me } from "./types";

type Kind = "alert" | "incident" | "action";
const AFFECTED: Record<Kind, string[]> = {
  alert: ["overview", "servers", "server", "series", "incident"],
  incident: ["overview", "servers", "server", "incidents", "incident"],
  action: ["overview", "actions", "action", "incident", "protections"],
};

/** SSE -> TanStack Query invalidation. The event only says "something changed"; data is refetched
 *  through the normal read API (so permissions and shapes stay in one place). */
export function useLiveStream(enabled: boolean, onSessionLost: () => void): boolean {
  const qc = useQueryClient();
  const [connected, setConnected] = useState(false);

  useEffect(() => {
    if (!enabled) return;
    let es: EventSource | null = null;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let retry: ReturnType<typeof setTimeout> | undefined;
    let pending = new Set<string>();
    let stopped = false;

    const flush = (): void => {
      const keys = pending;
      pending = new Set();
      timer = undefined;
      for (const k of keys) void qc.invalidateQueries({ queryKey: [k] });
    };
    const note = (kind: Kind) => (): void => {
      for (const k of AFFECTED[kind]) pending.add(k);
      timer ??= setTimeout(flush, 250); // coalesce bursts
    };
    const reopen = (): void => { if (!stopped) retry = setTimeout(open, 3000); };
    const open = (): void => {
      if (stopped) return;
      es = new EventSource("/api/v1/stream");
      es.onopen = () => setConnected(true);
      for (const kind of ["alert", "incident", "action"] as const) es.addEventListener(kind, note(kind));
      es.onerror = () => {
        setConnected(false);
        // EventSource retries by itself, but gives up (CLOSED) on a 401: check the session.
        if (es?.readyState === EventSource.CLOSED && !stopped) {
          getJson<Me>("/auth/me").then(
            reopen,
            (e: { status?: number }) => { if (e.status === 401) onSessionLost(); else reopen(); },
          );
        }
      };
    };
    open();
    return () => { stopped = true; es?.close(); clearTimeout(timer); clearTimeout(retry); setConnected(false); };
  }, [enabled, qc, onSessionLost]);

  return connected;
}
