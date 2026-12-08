import { useEffect, useRef, useState, type JSX } from "react";
import { Link, NavLink, Outlet, useLocation } from "react-router";
import { useAssistantStatus } from "../api/assistant";
import { useOverview } from "../api/hooks";
import { useLiveStream } from "../api/stream";
import { useAuth } from "../auth/auth";
import { s } from "../strings";
import { AssistantProvider } from "./assistant/AssistantProvider";
import { Icon } from "./icons";
import { LiveCtx } from "./live";

type NavItem = { to: string; label: string; icon: () => JSX.Element; end?: boolean };

/** Menu of DESIGN.md s.4. The assistant's entry carries the configured name from the API. */
function useNavItems(): NavItem[] {
  const assistant = useAssistantStatus();
  return [
    { to: "/", label: s.nav.overview, icon: Icon.overview, end: true },
    { to: "/servers", label: s.nav.servers, icon: Icon.servers },
    { to: "/incidents", label: s.nav.incidents, icon: Icon.incidents },
    { to: "/actions", label: s.nav.actions, icon: Icon.actions },
    { to: "/playbooks", label: s.nav.playbooks, icon: Icon.playbooks },
    { to: "/protections", label: s.nav.protections, icon: Icon.protections },
    { to: "/experiments", label: s.nav.experiments, icon: Icon.experiments },
    ...(assistant.data ? [{ to: "/assistant", label: assistant.data.name, icon: Icon.chat }] : []),
  ];
}

function Item({ n, badge, onPick }: { n: NavItem; badge: number; onPick?: () => void }) {
  return (
    <NavLink to={n.to} end={n.end} className="navlink" onClick={onPick} title={n.label}>
      <n.icon />
      <span className="label">{n.label}</span>
      {n.to === "/incidents" && badge > 0 && <><span className="badge" aria-hidden="true">{badge}</span><span className="sr-only">{s.nav.activeBadge(badge)}</span></>}
    </NavLink>
  );
}

const PHONE_MAIN = ["/", "/servers", "/incidents", "/assistant"];

export function Layout() {
  const { me, logout, sessionLost } = useAuth();
  const live = useLiveStream(true, sessionLost);
  const items = useNavItems();
  const active = useOverview().data?.active_incidents.length ?? 0;
  const [more, setMore] = useState(false);
  const moreButton = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (!more) return;
    const onKey = (e: globalThis.KeyboardEvent): void => { if (e.key === "Escape") { setMore(false); moreButton.current?.focus(); } };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [more]);
  const loc = useLocation();
  const [lastPath, setLastPath] = useState(loc.pathname);
  if (lastPath !== loc.pathname) { setLastPath(loc.pathname); setMore(false); } // close the phone menu on navigation

  const foot = me && (
    <div className="side-foot">
      <span>{me.username} · <b>{s.roles[me.role] ?? me.role}</b></span>
      <span className="mono dim">{s.nav.version(__APP_VERSION__)}</span>
      <button type="button" className="linkbtn" onClick={() => void logout()} aria-label={s.nav.logout} title={s.nav.logout}><Icon.logout /> <span className="label">{s.nav.logout}</span></button>
    </div>
  );
  const brand = (
    <Link to="/" className="brand">
      <span className="logo" aria-hidden="true" /><span className="brand-name">{s.appName}</span>
    </Link>
  );

  return (
    <LiveCtx.Provider value={live}>
      <AssistantProvider>
        <a className="skip" href="#main">{s.skipToContent}</a>
        <div className="app">
          <aside className="side">
            {brand}
            <nav className="nav" aria-label={s.nav.label}>{items.map((n) => <Item key={n.to} n={n} badge={active} />)}</nav>
            {foot}
          </aside>
          <main className="main" id="main" tabIndex={-1}><Outlet /></main>
        </div>
        {more && (
          <div className="card sheet-menu" id="phone-menu">
            <nav className="nav" aria-label={s.nav.more}>{items.filter((n) => !PHONE_MAIN.includes(n.to)).map((n) => <Item key={n.to} n={n} badge={0} onPick={() => setMore(false)} />)}</nav>
            {foot}
          </div>
        )}
        <nav className="bottombar" aria-label={s.nav.label}>
          {items.filter((n) => PHONE_MAIN.includes(n.to)).map((n) => <Item key={n.to} n={n} badge={active} />)}
          <button ref={moreButton} type="button" className="navlink" aria-expanded={more} aria-controls="phone-menu" onClick={() => setMore((v) => !v)}><Icon.more /><span>{s.nav.more}</span></button>
        </nav>
      </AssistantProvider>
    </LiveCtx.Provider>
  );
}
