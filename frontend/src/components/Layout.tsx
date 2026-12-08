import { createContext, useContext, useState, type JSX } from "react";
import { Link, NavLink, Outlet, useLocation } from "react-router";
import { useOverview } from "../api/hooks";
import { useLiveStream } from "../api/stream";
import { useAuth } from "../auth/auth";
import { age, shortId } from "../lib/format";
import { s } from "../strings";
import { Icon, Logo } from "./icons";
import { Led } from "./material";
import { useNow } from "./ui";

const LiveCtx = createContext(false);
export const useLive = (): boolean => useContext(LiveCtx);

type NavItem = { to: string; label: string; icon: () => JSX.Element; end?: boolean; extra?: "servers" | "incidents" };
const DESK: NavItem[] = [
  { to: "/", label: s.nav.overview, icon: Icon.overview, end: true },
  { to: "/servers", label: s.nav.servers, icon: Icon.servers, extra: "servers" },
  { to: "/incidents", label: s.nav.incidents, icon: Icon.bell, extra: "incidents" },
  { to: "/actions", label: s.nav.actions, icon: Icon.bolt },
];
const ADMIN: NavItem[] = [
  { to: "/playbooks", label: s.nav.playbooks, icon: Icon.clipboard },
  { to: "/protections", label: s.nav.protections, icon: Icon.shield },
  { to: "/experiments", label: s.nav.experiments, icon: Icon.flask },
];

function NavItems({ onPick }: { onPick?: () => void }) {
  const overview = useOverview();
  const active = overview.data?.active_incidents.length ?? 0;
  const total = overview.data?.fleet.total;
  const item = (n: NavItem) => (
    <NavLink key={n.to} to={n.to} end={n.end} className="navlink" onClick={onPick}>
      <n.icon />{n.label}
      {n.extra === "servers" && total != null && <span className="count">{total}</span>}
      {n.extra === "incidents" && active > 0 && <span className="redbadge" aria-label={s.nav.activeBadge(active)}>{active}</span>}
    </NavLink>
  );
  return (
    <nav aria-label={s.nav.label} className="stack" style={{ gap: 22 }}>
      <div className="navgroup"><span className="navhead">{s.nav.deskGroup}</span>{DESK.map(item)}</div>
      <div className="navgroup"><span className="navhead">{s.nav.adminGroup}</span>{ADMIN.map(item)}</div>
    </nav>
  );
}

function UserBox() {
  const { me, logout } = useAuth();
  if (!me) return null;
  return (
    <div className="userbox">
      <span className="avatar" aria-hidden="true">{me.username.slice(0, 1).toUpperCase()}</span>
      <span className="who"><span>{me.username}</span><span>{s.roles[me.role] ?? me.role}</span></span>
      <button type="button" className="linkbtn" onClick={() => void logout()}>{s.nav.logout}</button>
    </div>
  );
}


/** Brushed-steel bar: live LED (SSE + age of the newest sample), the clock, pending approvals. */
function TopBar() {
  const live = useLive();
  const now = useNow(1000);
  const overview = useOverview();
  const lastMs = overview.data?.last_data_age_s != null && overview.dataUpdatedAt ? overview.dataUpdatedAt - overview.data.last_data_age_s * 1000 : null;
  const pending = overview.data?.pending_approvals.filter((a) => a.incident_id) ?? [];
  const d = new Date(now);
  const hm = `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
  return (
    <header className="topbar brushed">
      <div className={`live ${live ? "" : "off"}`} role="status">
        <Led state={live ? "on" : "amber"} pulse={live} />
        <span>{live ? s.live.connected : s.live.reconnecting} · {lastMs ? s.live.lastData(age(new Date(lastMs).toISOString(), now)) : s.live.noData}</span>
      </div>
      <div className="clock"><b>{s.topbar.weekdays[d.getDay()]}</b><span className="tiny muted">{s.topbar.date(d.getDate(), s.topbar.months[d.getMonth()] as string, hm)}</span></div>
      {pending.length > 0 ? (
        <Link className="brass-round press" to={`/incidents/${pending[0]?.incident_id as string}`} aria-label={s.topbar.pending(pending.length)}>
          <Icon.bell /><span className="dot" aria-hidden="true">{pending.length}</span>
        </Link>
      ) : (
        <span className="brass-round" role="img" aria-label={s.topbar.noPending}><Icon.bell /></span>
      )}
    </header>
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
      <div className="phonebar leather on-dark">
        <Link to="/" className="brand"><span className="coin" aria-hidden="true"><Logo size={18} /></span><span className="brand-name">{s.appName}</span></Link>
        <div className="right">
          {incidentId && <span>№{shortId(incidentId)}</span>}
          <button type="button" className="menu-btn" aria-expanded={open} aria-controls="phone-menu" aria-label={s.nav.menu} onClick={() => setOpen((v) => !v)}><Icon.menu /></button>
        </div>
      </div>
      {open && (
        <div className="menu-panel leather on-dark" id="phone-menu">
          <NavItems onPick={() => setOpen(false)} />
          <UserBox />
        </div>
      )}
      <div className="desk">
        <aside className="side leather stitch on-dark">
          <Link to="/" className="brand">
            <span className="coin" aria-hidden="true"><Logo /></span>
            <span className="stack" style={{ gap: 0 }}><span className="brand-name">{s.appName}</span><span className="brand-sub">{s.brandSub}</span></span>
          </Link>
          <NavItems />
          <UserBox />
        </aside>
        <main className="main" id="main" tabIndex={-1}>
          <TopBar />
          <Outlet />
        </main>
      </div>
    </LiveCtx.Provider>
  );
}
