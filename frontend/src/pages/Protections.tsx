import { useProtections } from "../api/hooks";
import { useAuth } from "../auth/auth";
import { KillSwitch } from "../components/KillSwitch";
import { PageHead } from "../components/PageHead";
import { Async, Card, Chip, usePageTitle } from "../components/ui";
import { clockTime, duration } from "../lib/format";
import { s } from "../strings";

export function Protections() {
  usePageTitle(s.protections.title);
  const { me } = useAuth();
  const q = useProtections();
  const layer = (label: string, on: boolean) => <div><span>{label}</span><span><Chip tone={on ? "ok" : "crit"}>{on ? s.protections.on : s.protections.off}</Chip></span></div>;
  return (
    <>
      <PageHead title={s.protections.title} sub={s.protections.sub} />
      <Async q={q} rows={3}>
        {(p) => (
          <>
            <div className="grid2">
              <KillSwitch state={p.autoremediation} role={me?.role} />
              <Card title={s.protections.layers}>
                <div className="kv">
                  {layer(s.protections.env, p.autoremediation.env_enabled)}
                  {layer(s.protections.db, p.autoremediation.db_enabled)}
                  {layer(s.protections.effective, p.autoremediation.effective)}
                </div>
              </Card>
            </div>

            <Card title={s.protections.serversTitle}>
              <div className="scroll" role="region" aria-label={s.protections.serversTitle} tabIndex={0}>
                <table style={{ minWidth: 560 }}>
                  <thead><tr><th>{s.protections.serverCol}</th><th>{s.protections.breaker}</th><th>{s.protections.cooldown}</th></tr></thead>
                  <tbody>
                    {p.servers.map((x) => (
                      <tr key={x.hostname}>
                        <td className="mono">{x.hostname}</td>
                        <td className={x.paused ? "tone-warn" : ""}>{x.paused ? <>{s.protections.breakerOpen}{x.reason ? ` · ${x.reason}` : ""}{x.paused_at ? ` · ${clockTime(x.paused_at)}` : ""}</> : s.protections.breakerClosed(p.circuit_breaker_threshold)}</td>
                        <td>{x.cooldown_remaining_s > 0 ? s.protections.cooldownLeft(duration(x.cooldown_remaining_s)) : s.protections.cooldownNone}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <p className="small mute">{s.protections.breakerThreshold(p.circuit_breaker_threshold)} · {s.protections.resumeHint}</p>
            </Card>

            <Card title={`${s.protections.commandTypesTitle} · ${s.protections.commandTypes(p.backend_command_types.length)}`} label={s.protections.commandTypesTitle}>
              <div className="row">{p.backend_command_types.map((t) => <span className="st mono" key={t}>{t}</span>)}</div>
              <p className="small mute">{s.protections.commandTypesNote}</p>
            </Card>
          </>
        )}
      </Async>
    </>
  );
}
