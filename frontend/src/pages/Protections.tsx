import { useProtections } from "../api/hooks";
import { useAuth } from "../auth/auth";
import { KillSwitch } from "../components/KillSwitch";
import { Dymo, Led, Ledger } from "../components/material";
import { Async, usePageTitle } from "../components/ui";
import { clockTime, duration } from "../lib/format";
import { s } from "../strings";

export function Protections() {
  usePageTitle(s.protections.title);
  const { me } = useAuth();
  const q = useProtections();
  return (
    <>
      <section className="pagehead" aria-label={s.protections.title}><div><h1>{s.protections.titleA} <em>{s.protections.titleB}</em></h1><p>{s.protections.sub}</p></div></section>
      <Async q={q} rows={3}>
        {(p) => (
          <>
            <div className="row" style={{ alignItems: "stretch" }}>
              <div style={{ flex: "1 1 340px", minWidth: 0 }}><KillSwitch state={p.autoremediation} role={me?.role} /></div>
              <section className="paper" aria-label={s.protections.layers} style={{ flex: "1 1 340px" }}>
                <h2 style={{ fontSize: 20 }}>{s.protections.layers}</h2>
                <div className="lamprow"><Led state={p.autoremediation.env_enabled ? "on" : "red"} /><span className="nm"><span>{s.protections.env}</span></span><span className={`st ${p.autoremediation.env_enabled ? "tone-ok" : "tone-crit"}`}>{p.autoremediation.env_enabled ? s.protections.on : s.protections.off}</span></div>
                <div className="lamprow"><Led state={p.autoremediation.db_enabled ? "on" : "amber"} /><span className="nm"><span>{s.protections.db}</span></span><span className={`st ${p.autoremediation.db_enabled ? "tone-ok" : "tone-warn"}`}>{p.autoremediation.db_enabled ? s.protections.on : s.protections.off}</span></div>
                <div className="lamprow"><Led state={p.autoremediation.effective ? "on" : "red"} /><span className="nm"><span>{s.protections.effective}</span></span><span className={`st ${p.autoremediation.effective ? "tone-ok" : "tone-crit"}`}>{p.autoremediation.effective ? s.protections.on : s.protections.off}</span></div>
                {!p.autoremediation.env_enabled && <div className="alertbox" role="note">{s.protections.envForcedOff}</div>}
              </section>
            </div>

            <Ledger title={s.protections.serversTitle}>
              <div className="scroll" role="region" aria-label={s.protections.serversTitle} tabIndex={0}>
                <table style={{ minWidth: 560 }}>
                  <thead><tr><th>{s.protections.serverCol}</th><th>{s.protections.breaker}</th><th>{s.protections.cooldown}</th></tr></thead>
                  <tbody>
                    {p.servers.map((x) => (
                      <tr key={x.hostname}>
                        <td>{x.hostname}</td>
                        <td className={x.paused ? "tone-warn" : ""}>{x.paused ? <>{s.protections.breakerOpen}{x.reason ? ` · ${x.reason}` : ""}{x.paused_at ? ` · ${clockTime(x.paused_at)}` : ""}</> : s.protections.breakerClosed(p.circuit_breaker_threshold)}</td>
                        <td>{x.cooldown_remaining_s > 0 ? s.protections.cooldownLeft(duration(x.cooldown_remaining_s)) : s.protections.cooldownNone}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <p className="small muted" style={{ lineHeight: "36px" }}>{s.protections.breakerThreshold(p.circuit_breaker_threshold)} · {s.protections.resumeHint}</p>
            </Ledger>

            <section className="paper" aria-label={s.protections.commandTypesTitle}>
              <h2 style={{ fontSize: 20 }}>{s.protections.commandTypesTitle} · {s.protections.commandTypes(p.backend_command_types.length)}</h2>
              <div style={{ display: "flex", flexWrap: "wrap", gap: 10 }}>{p.backend_command_types.map((t) => <Dymo key={t}>{t}</Dymo>)}</div>
              <p className="small muted">{s.protections.commandTypesNote}</p>
            </section>
          </>
        )}
      </Async>
    </>
  );
}
