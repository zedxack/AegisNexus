import type { ReactNode } from "react";
import { Link, useLocation } from "react-router";
import { useOverview } from "../api/hooks";
import { Pill } from "./ui";
import { useLive } from "./live";
import { s } from "../strings";

/** A waiting L3 decision is announced on every page (the overview has its banner instead). */
function PendingApprovals() {
  const { pathname } = useLocation();
  const waiting = (useOverview().data?.pending_approvals ?? [])
    .filter((a) => a.phase === "approval" && a.incident_id)
    .sort((a, b) => Date.parse(a.approval_expires_at ?? "") - Date.parse(b.approval_expires_at ?? ""));
  const to = `/incidents/${waiting[0]?.incident_id ?? ""}`;
  if (!waiting.length || pathname === "/" || pathname === to) return null;
  return <Link to={to}><Pill tone="warn">{s.nav.pendingApprovals(waiting.length)}</Pill></Link>;
}

/** Title row of every page. The "live updates lost" pill appears here, on every page. */
export function PageHead({ title, crumb, sub, children }: { title: ReactNode; crumb?: ReactNode; sub?: ReactNode; children?: ReactNode }) {
  const live = useLive();
  return (
    <header className="pagehead">
      <div>
        {crumb && <div className="crumb">{crumb}</div>}
        <h1>{title}</h1>
        {sub && <div className="sub">{sub}</div>}
      </div>
      <div className="actions">
        <span role="status">{!live && <Pill tone="warn">{s.live.disconnected}</Pill>}</span>
        <PendingApprovals />
        {children}
      </div>
    </header>
  );
}
