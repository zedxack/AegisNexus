import { Link } from "react-router";
import type { ServerRow } from "../api/types";
import { bytesPerSec, percent } from "../lib/format";
import { trendsUp } from "../lib/chart";
import { s } from "../strings";
import { HealthChip, Spark } from "./ui";

const KINDS = ["cpu", "mem", "disk", "net"] as const;

export function ServerCard({ srv }: { srv: ServerRow }) {
  const tone = srv.health === "healthy" ? "" : srv.health === "critical" || srv.health === "offline" ? "crit" : "warn";
  return (
    <article className={`srv ${tone}`} aria-label={srv.hostname}>
      <div className="srv-top">
        <div style={{ display: "flex", flexDirection: "column", gap: 2 }}>
          <Link className="srv-name" to={`/servers/${encodeURIComponent(srv.hostname)}`}>{srv.hostname}</Link>
          <span className="small muted">{srv.display_name ?? srv.role ?? s.none}</span>
        </div>
        <HealthChip health={srv.health} />
      </div>
      <div className="metrics">
        {KINDS.map((k) => {
          const m = srv.metrics[k];
          const hot = srv.health !== "healthy" && trendsUp(m.spark);
          return (
            <div className="metric" key={k}>
              <div className="mh">
                <span className="muted">{s.metric[k]}</span>
                <span className={`mono ${hot ? "tone-warn" : ""}`}>{k === "net" ? bytesPerSec(m.value) : percent(m.value)}</span>
              </div>
              <Spark values={m.spark} tone={hot ? "warn" : ""} />
            </div>
          );
        })}
      </div>
      {srv.note && <p className="note">{srv.note}</p>}
      {srv.auto_remediation_paused && <p className="note tone-warn">{s.server.paused}</p>}
    </article>
  );
}
