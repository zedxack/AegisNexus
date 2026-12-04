import { useQueries } from "@tanstack/react-query";
import { Link } from "react-router";
import { getJson } from "../api/client";
import type { Series, ServerDetail, ServerRow } from "../api/types";
import { clockHM, duration, num, percent } from "../lib/format";
import { s } from "../strings";
import { SeriesChart } from "./SeriesChart";
import { LoadingState } from "./ui";

const MAX_SERVERS = 6;
const isRealMount = (label: string): boolean => label !== "" && !label.startsWith("/etc/");

export interface DiskCandidate { host: string; label: string; series: Series }

/** Prefer a disk with a qualifying forecast (soonest ETA); otherwise the fullest disk. */
export function pickDisk(items: DiskCandidate[]): { best: DiskCandidate | null; qualifying: boolean } {
  const q = items.filter((i) => i.series.forecast?.qualifies && i.series.forecast.eta_seconds != null);
  if (q.length) return { best: q.reduce((a, b) => ((a.series.forecast?.eta_seconds ?? 0) <= (b.series.forecast?.eta_seconds ?? 0) ? a : b)), qualifying: true };
  const level = (i: DiskCandidate): number => i.series.forecast?.level ?? i.series.points[i.series.points.length - 1]?.value ?? 0;
  const sorted = [...items].sort((a, b) => level(b) - level(a));
  return { best: sorted[0] ?? null, qualifying: false };
}

/** Disk forecast across the fleet: server details give the mount labels, series give the Theil–Sen ETA. */
export function ForecastCard({ servers }: { servers: ServerRow[] }) {
  const hosts = servers.slice(0, MAX_SERVERS).map((x) => x.hostname);
  const details = useQueries({ queries: hosts.map((h) => ({ queryKey: ["server", h], queryFn: ({ signal }: { signal: AbortSignal }) => getJson<ServerDetail>(`/servers/${encodeURIComponent(h)}`, signal) })) });
  const pairs = details.flatMap((d, i) => (d.data?.latest ?? []).filter((m) => m.metric === "disk.used_percent" && isRealMount(m.label)).map((m) => ({ host: hosts[i] as string, label: m.label })));
  const series = useQueries({ queries: pairs.map((p) => ({ queryKey: ["series", p.host, "disk.used_percent", p.label, "1h"], queryFn: ({ signal }: { signal: AbortSignal }) => getJson<Series>(`/servers/${encodeURIComponent(p.host)}/series?metric=disk.used_percent&label=${encodeURIComponent(p.label)}&range=1h`, signal), refetchInterval: 30_000 })) });

  const loading = details.some((d) => d.isPending) || series.some((q) => q.isPending);
  const items: DiskCandidate[] = series.flatMap((q, i) => (q.data ? [{ ...(pairs[i] as { host: string; label: string }), series: q.data }] : []));
  const { best, qualifying } = pickDisk(items);
  const fc = best?.series.forecast ?? null;
  const level = fc?.level ?? best?.series.points[best.series.points.length - 1]?.value ?? 0;
  const limit = fc?.limit_percent ?? 95;
  const C = 2 * Math.PI * 44;
  const eta = qualifying && fc?.eta_seconds != null ? fc.eta_seconds : null;

  return (
    <section className="card" aria-label={s.overview.forecastTitle}>
      <h2>{s.overview.forecastTitle}{best ? ` · ${best.host}` : ""}</h2>
      {loading ? <LoadingState rows={2} /> : !best ? <p className="sub">{s.overview.forecastNone}</p> : (
        <>
          <div style={{ display: "flex", alignItems: "center", gap: 18 }}>
            <svg width="104" height="104" viewBox="0 0 104 104" role="img"
              aria-label={eta != null ? `${best.host} ${best.label}: ${duration(eta)} ${limit}%` : `${best.host} ${best.label}: ${percent(level)}`}>
              <circle cx="52" cy="52" r="44" fill="none" stroke="var(--line)" strokeWidth="8" />
              <circle cx="52" cy="52" r="44" fill="none" stroke={eta != null ? "var(--amber)" : "var(--accent)"} strokeWidth="8" strokeLinecap="round"
                strokeDasharray={`${Math.min(1, level / limit) * C} ${C}`} transform="rotate(-90 52 52)" />
              <text x="52" y={eta != null ? 54 : 58} textAnchor="middle" fontFamily="JetBrains Mono" fontSize={eta != null ? 18 : 22} fill="var(--text)">
                {eta != null ? duration(eta).split(" ").slice(0, 2).join(" ") : percent(level)}
              </text>
            </svg>
            <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
              <span className="muted small">{s.overview.mountNow(best.label)}</span>
              <span className="mono" style={{ fontSize: 22 }}>{percent(level, 1)}</span>
              <span className="muted small">
                {eta != null && fc?.eta_at ? s.server.forecastEta(limit, clockHM(fc.eta_at), duration(eta)) : s.overview.forecastNoneNote}
              </span>
            </div>
          </div>
          <SeriesChart series={best.series} title={`${s.metric.disk} ${best.label}`} height={90} compact forecast={fc} />
          <p className="sub">
            {fc ? s.server.forecastBasis(num(fc.slope_pph, 1), fc.n, duration(fc.window_seconds)) : ""}
          </p>
          <p className="sub">
            <Link to={`/servers/${encodeURIComponent(best.host)}?metric=disk.used_percent&label=${encodeURIComponent(best.label)}`}>{best.host} →</Link>
          </p>
        </>
      )}
    </section>
  );
}
