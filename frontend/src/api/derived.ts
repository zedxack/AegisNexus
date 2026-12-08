import { useQueries } from "@tanstack/react-query";
import { getJson } from "./client";
import type { Series, ServerDetail, ServerRow } from "./types";

const MAX_SERVERS = 6;
export const isRealMount = (label: string): boolean => label !== "" && !label.startsWith("/etc/");
/** Loopback traffic is not the server's network: never pick `lo` for a network chart. */
export const isRealIface = (label: string): boolean => label !== "" && label !== "lo";

export interface DiskCandidate { host: string; label: string; series: Series }

/** Prefer a disk with a qualifying forecast (soonest ETA); otherwise the fullest disk. */
export function pickDisk(items: DiskCandidate[]): { best: DiskCandidate | null; qualifying: boolean } {
  const q = items.filter((i) => i.series.forecast?.qualifies && i.series.forecast.eta_seconds != null);
  if (q.length) return { best: q.reduce((a, b) => ((a.series.forecast?.eta_seconds ?? 0) <= (b.series.forecast?.eta_seconds ?? 0) ? a : b)), qualifying: true };
  const level = (i: DiskCandidate): number => i.series.forecast?.level ?? i.series.points[i.series.points.length - 1]?.value ?? 0;
  return { best: [...items].sort((a, b) => level(b) - level(a))[0] ?? null, qualifying: false };
}

/** Every real disk mount of the fleet with its 1 h series (Theil–Sen forecast included). */
export function useDiskSeries(servers: ServerRow[]): { items: DiskCandidate[]; loading: boolean } {
  const hosts = servers.slice(0, MAX_SERVERS).map((x) => x.hostname);
  const details = useQueries({ queries: hosts.map((h) => ({ queryKey: ["server", h], queryFn: ({ signal }: { signal: AbortSignal }) => getJson<ServerDetail>(`/servers/${encodeURIComponent(h)}`, signal), refetchInterval: 60_000 })) });
  const pairs = details.flatMap((d, i) => (d.data?.latest ?? []).filter((m) => m.metric === "disk.used_percent" && isRealMount(m.label)).map((m) => ({ host: hosts[i] as string, label: m.label })));
  const series = useQueries({ queries: pairs.map((p) => ({ queryKey: ["series", p.host, "disk.used_percent", p.label, "1h"], queryFn: ({ signal }: { signal: AbortSignal }) => getJson<Series>(`/servers/${encodeURIComponent(p.host)}/series?metric=disk.used_percent&label=${encodeURIComponent(p.label)}&range=1h`, signal), refetchInterval: 30_000 })) });
  const items = series.flatMap((q, i) => (q.data ? [{ ...(pairs[i] as { host: string; label: string }), series: q.data }] : []));
  return { items, loading: details.some((d) => d.isPending) || series.some((q) => q.isPending) };
}
