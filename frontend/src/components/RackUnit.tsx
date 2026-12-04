import { Link } from "react-router";
import type { Health, ServerRow } from "../api/types";
import { trendsUp } from "../lib/chart";
import { bytesPerSec, percent, roleName } from "../lib/format";
import { s } from "../strings";
import { Dymo, Led, type LedState } from "./material";
import { HealthChip } from "./ui";

/** A server is "talking" when its last sample is newer than two agent intervals (15 s each) + slack. */
export const TALKING_S = 45;

export function alertLed(health: Health, firing: number): LedState {
  if (firing === 0) return "off";
  return health === "critical" || health === "offline" ? "red" : "amber";
}

export function lcdLines(srv: ServerRow): string {
  const m = srv.metrics;
  const up = (k: "cpu" | "mem" | "disk" | "net"): string => (srv.health !== "healthy" && trendsUp(m[k].spark) ? "▲" : " ");
  const cell = (label: string, v: string, k: "cpu" | "mem" | "disk" | "net"): string => `${label} ${v}${up(k)}`.padEnd(13, " ");
  return `${cell("CPU", percent(m.cpu.value), "cpu")} ${cell("RAM", percent(m.mem.value), "mem")}\n${cell("DSK", percent(m.disk.value), "disk")} ${cell("NET", bytesPerSec(m.net.value), "net")}`;
}

/** One 1U unit in the overview rack: real LEDs (power = online, net = recent sample, alarm = firing alerts). */
export function RackUnit({ srv, now }: { srv: ServerRow; now: number }) {
  const online = srv.status === "online";
  const talking = srv.last_seen_at != null && now - Date.parse(srv.last_seen_at) < TALKING_S * 1000;
  const alr = alertLed(srv.health, srv.firing_alerts);
  return (
    // No aria-label: the visible text (host, role, health) is the link's name (WCAG 2.5.3 label in name).
    <Link className="unit" to={`/servers/${encodeURIComponent(srv.hostname)}`}>
      <span className="ears" aria-hidden="true"><i /><i /></span>
      <span className="leds" aria-hidden="true">
        <span className="ledrow"><Led state={online ? "on" : "off"} />PWR</span>
        <span className="ledrow"><Led state={talking ? "on" : "off"} pulse={talking} />NET</span>
        <span className="ledrow"><Led state={alr} pulse={alr !== "off"} />ALR</span>
      </span>
      <span className="name"><Dymo>{srv.hostname}</Dymo><span>{srv.display_name ?? roleName(srv.role)}</span></span>
      <span className="vents" aria-hidden="true" />
      <span className="lcd" aria-hidden="true">{lcdLines(srv)}</span>
      <HealthChip health={srv.health} />
      {srv.firing_alerts > 0 && <span className="sr-only">{s.rack.firing(srv.firing_alerts)}</span>}
    </Link>
  );
}
