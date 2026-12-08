import type { ReactNode } from "react";
import { Pill } from "./ui";
import { useLive } from "./live";
import { s } from "../strings";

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
        {children}
      </div>
    </header>
  );
}
