import { useProtections } from "../api/hooks";
import { useAuth } from "../auth/auth";
import { KillSwitch } from "../components/KillSwitch";
import { LiveBar } from "../components/Layout";
import { Async, usePageTitle } from "../components/ui";
import { clockTime, duration } from "../lib/format";
import { s } from "../strings";

export function Protections() {
  usePageTitle(s.protections.title);
  const { me } = useAuth();
  const q = useProtections();
  return (
    <>
      <header className="pagehead"><div style={{ display: "grid", gap: 6 }}><LiveBar /><h1>{s.protections.title}</h1></div></header>
      <Async q={q} rows={3}>
        {(p) => (
          <>
            <section className="card" aria-label={s.protections.killSwitch}>
              <h2>{s.protections.killSwitch}</h2>
              <div className="row2">
                <div className="a" style={{ display: "grid", gap: 10, alignContent: "start" }}>
                  <div className="pair"><span className="muted">{s.protections.env}</span><span className={p.autoremediation.env_enabled ? "tone-ok" : "tone-crit"}>{p.autoremediation.env_enabled ? s.protections.on : s.protections.off}</span></div>
                  <div className="pair"><span className="muted">{s.protections.db}</span><span className={p.autoremediation.db_enabled ? "tone-ok" : "tone-warn"}>{p.autoremediation.db_enabled ? s.protections.on : s.protections.off}</span></div>
                  <div className="pair"><span className="muted">{s.protections.effective}</span><span className={p.autoremediation.effective ? "tone-ok" : "tone-warn"}>{p.autoremediation.effective ? s.protections.on : s.protections.off}</span></div>
                  {!p.autoremediation.env_enabled && <div className="alertbox" role="note">{s.protections.envForcedOff}</div>}
                </div>
                <div className="b"><KillSwitch state={p.autoremediation} role={me?.role} variant="full" /></div>
              </div>
            </section>

            <section className="card" aria-label={s.protections.serversTitle}>
              <h2>{s.protections.serversTitle}</h2>
              <div className="tablewrap">
                <table>
                  <thead><tr><th>{s.protections.serverCol}</th><th>{s.protections.breaker}</th><th>{s.protections.cooldown}</th></tr></thead>
                  <tbody>
                    {p.servers.map((x) => (
                      <tr key={x.hostname}>
                        <td>{x.hostname}</td>
                        <td className={x.paused ? "tone-warn" : ""}>
                          {x.paused ? <>{s.protections.breakerOpen}{x.reason ? ` · ${x.reason}` : ""}{x.paused_at ? ` · ${clockTime(x.paused_at)}` : ""}</> : s.protections.breakerClosed(p.circuit_breaker_threshold)}
                        </td>
                        <td className="mono">{x.cooldown_remaining_s > 0 ? s.protections.cooldownLeft(duration(x.cooldown_remaining_s)) : s.protections.cooldownNone}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <p className="small muted">{s.protections.breakerThreshold(p.circuit_breaker_threshold)} · {s.protections.resumeHint}</p>
            </section>

            <section className="card" aria-label={s.protections.commandTypesTitle}>
              <h2>{s.protections.commandTypesTitle} · {s.protections.commandTypes(p.backend_command_types.length)}</h2>
              <ul style={{ margin: 0, paddingLeft: 20, display: "grid", gap: 4 }}>
                {p.backend_command_types.map((t) => <li key={t} className="mono">{t}</li>)}
              </ul>
              <p className="small muted">{s.protections.commandTypesNote}</p>
            </section>
          </>
        )}
      </Async>
    </>
  );
}
