import { usePlaybooks } from "../api/hooks";
import type { Playbook } from "../api/types";
import { PageHead } from "../components/PageHead";
import { Async, Chip, EmptyState, RiskChip, usePageTitle } from "../components/ui";
import { duration } from "../lib/format";
import { s } from "../strings";

const stepText = (st: { type: string; params?: Record<string, unknown> }): string => {
  const p = Object.entries(st.params ?? {}).map(([k, v]) => `${k}=${String(v)}`).join(", ");
  return p ? `${st.type} (${p})` : st.type;
};

function Entry({ p }: { p: Playbook }) {
  const d = p.definition;
  return (
    <article className="card" aria-label={p.key}>
      <div className="cardhead">
        <h2><span className="mono">{p.key}</span><span className="dim tiny">{s.playbooks.version(p.version)}</span></h2>
        <span className="row"><RiskChip level={p.risk_level} /><Chip tone={p.enabled ? "ok" : ""}>{p.enabled ? s.playbooks.enabled : s.playbooks.disabled}</Chip></span>
      </div>
      <p>{p.name}</p>
      {p.description && <p className="small mute">{p.description}</p>}
      <div className="kv">
        <div><span>{s.playbooks.rules}</span><span className="mono">{(d.trigger?.rule_keys ?? []).join(", ") || s.none}{d.trigger?.label_glob ? ` · ${d.trigger.label_glob}` : ""}</span></div>
        <div><span>{s.playbooks.roles}</span><span>{(d.applies_to_roles ?? []).join(", ") || s.none}</span></div>
        <div><span>{s.playbooks.steps}</span><span className="mono">{(d.steps ?? []).map(stepText).join("; ") || s.none}</span></div>
        <div><span>{s.playbooks.postCheck}</span><span>{d.post_check?.within_seconds ? s.approval.postCheckText(duration(d.post_check.within_seconds)) : s.none}</span></div>
        <div><span>{s.playbooks.cooldown}</span><span className="mono">{d.cooldown_seconds != null ? duration(d.cooldown_seconds) : s.none}</span></div>
        <div><span>{s.playbooks.maxRuns}</span><span className="mono">{d.max_runs_per_hour ?? s.none}</span></div>
        {d.approval_timeout_seconds != null && <div><span>{s.playbooks.approvalTimeout}</span><span className="mono">{duration(d.approval_timeout_seconds)}</span></div>}
      </div>
      <p className="tiny dim">{s.playbooks.runs24(p.runs_24h, p.succeeded_24h)}</p>
    </article>
  );
}

export function Playbooks() {
  usePageTitle(s.playbooks.title);
  const q = usePlaybooks();
  return (
    <>
      <PageHead title={s.playbooks.title} sub={s.playbooks.readOnly} />
      <Async q={q} rows={3} isEmpty={(d) => d.length === 0} empty={<EmptyState title={s.playbooks.empty} />}>
        {(rows) => <div className="grid2">{rows.map((p) => <Entry key={p.key} p={p} />)}</div>}
      </Async>
    </>
  );
}
