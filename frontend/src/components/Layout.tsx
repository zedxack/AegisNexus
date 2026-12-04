import { createContext, useContext, useState } from "react";
import { NavLink, Outlet, useLocation } from "react-router";
import { useOverview, useProtections } from "../api/hooks";
import { useLiveStream } from "../api/stream";
import { useAuth } from "../auth/auth";
import { age } from "../lib/format";
import { s } from "../strings";
import { KillSwitch } from "./KillSwitch";
import { Logo, useNow } from "./ui";

const LiveCtx = createContext(false);
export const useLive = (): boolean => useContext(LiveCtx);

const NAV: { to: string; label: string; end?: boolean; badge?: "incidents" }[] = [
  { to: "/", label: s.nav.overview, end: true },
  { to: "/incidents", label: s.nav.incidents, badge: "incidents" },
  { to: "/actions", label: s.nav.actions },
  { to: "/playbooks", label: s.nav.playbooks },
  { to: "/protections", label: s.nav.protections },
  { to: "/experiments", label: s.nav.experiments },
];

function NavItems({ onPick }: { onPick?: () => void }) {
  const overview = useOverview();
  const active = overview.data?.active_incidents.length ?? 0;
  return (
    <nav aria-label={s.nav.label} className="navlist">
      {NAV.map((n) => (
        <NavLink key={n.to} to={n.to} end={n.end} className="navlink" onClick={onPick}>
          {n.label}
          {n.badge === "incidents" && active > 0 && <span className="badge" aria-label={`${active}`}>{active}</span>}
        </NavLink>
      ))}
    </nav>
  );
}

function SideFooter() {
  const { me, logout } = useAuth();
  const prot = useProtections();
  return (
    <div className="sidefoot">
      {prot.data && <KillSwitch state={prot.data.autoremediation} role={me?.role} />}
      <div className="userbox">
        <span>{me ? s.nav.signedInAs(me.username, s.roles[me.role] ?? me.role) : ""}</span>
        <button type="button" className="linkbtn" onClick={() => void logout()}>{s.nav.logout}</button>
      </div>
    </div>
  );
}

export function Layout() {
  const { sessionLost } = useAuth();
  const live = useLiveStream(true, sessionLost);
  const [open, setOpen] = useState(false);
  const loc = useLocation();
  const [lastPath, setLastPath] = useState(loc.pathname);
  if (lastPath !== loc.pathname) { setLastPath(loc.pathname); setOpen(false); } // close the phone menu on navigation
  const incidentId = /^\/incidents\/([^/]+)$/.exec(loc.pathname)?.[1];

  return (
    <LiveCtx.Provider value={live}>
      <a className="skip" href="#main">{s.skipToContent}</a>
      <div className="shell">
        <aside className="side">
          <div className="side-inner">
            <div className="brand"><Logo /><span>{s.appName}</span></div>
            <NavItems />
            <SideFooter />
          </div>
        </aside>
        <div className="topbar">
          <div className="brand"><Logo size={22} /><span>{s.appName}</span></div>
          <div className="topbar-right">
            {incidentId && <span className="mono small muted">#{incidentId.slice(0, 8)}</span>}
            <button type="button" className="menu-btn" aria-expanded={open} aria-controls="phone-menu" aria-label={s.nav.menu} onClick={() => setOpen((v) => !v)}>☰</button>
          </div>
        </div>
        {open && (
          <div className="menu-panel" id="phone-menu">
            <NavItems onPick={() => setOpen(false)} />
            <SideFooter />
          </div>
        )}
        <main className="main" id="main" tabIndex={-1}>
          <Outlet />
        </main>
      </div>
    </LiveCtx.Provider>
  );
}

/** "Jonli · oxirgi maʼlumot 12 s oldin" line used in page headers. */
export function LiveBar() {
  const live = useLive();
  const now = useNow();
  const overview = useOverview();
  const lastMs = overview.data?.last_data_age_s != null && overview.dataUpdatedAt ? overview.dataUpdatedAt - overview.data.last_data_age_s * 1000 : null;
  return (
    <div className="livebar" role="status">
      <span className={`dot ${live ? "" : "off"}`} aria-hidden="true" />
      <span>{live ? s.live.connected : s.live.reconnecting} · {lastMs ? s.live.lastData(age(new Date(lastMs).toISOString(), now)) : s.live.noData}</span>
    </div>
  );
}
