import { usePlaybooks } from "../api/hooks";
import type { Playbook } from "../api/types";
import { Dymo, Stamp } from "../components/material";
import { Async, EmptyState, RiskChip, usePageTitle } from "../components/ui";
import { duration } from "../lib/format";
import { s } from "../strings";

const stepText = (st: { type: string; params?: Record<string, unknown> }): string => {
  const p = Object.entries(st.params ?? {}).map(([k, v]) => `${k}=${String(v)}`).join(", ");
  return p ? `${st.type} (${p})` : st.type;
};

function Card({ p }: { p: Playbook }) {
  const d = p.definition;
  return (
    <article className="paper" aria-label={p.key}>
      <div className="spread" style={{ alignItems: "center" }}>
        <div style={{ display: "flex", gap: 10, alignItems: "center", flexWrap: "wrap" }}><Dymo>{p.key}</Dymo><span className="type small muted">{s.playbooks.version(p.version)}</span></div>
        <div style={{ display: "flex", gap: 10, alignItems: "center" }}><RiskChip level={p.risk_level} /><Stamp ink={p.enabled ? "ok" : "mute"} small>{p.enabled ? s.playbooks.enabled : s.playbooks.disabled}</Stamp></div>
      </div>
      <h2>{p.name}</h2>
      {p.description && <p className="small muted">{p.description}</p>}
      <div className="kv">
        <div><span>{s.playbooks.rules}</span><span className="type">{(d.trigger?.rule_keys ?? []).join(", ") || s.none}{d.trigger?.label_glob ? ` · ${d.trigger.label_glob}` : ""}</span></div>
        <div><span>{s.playbooks.roles}</span><span>{(d.applies_to_roles ?? []).join(", ") || s.none}</span></div>
        <div><span>{s.playbooks.steps}</span><span className="type">{(d.steps ?? []).map(stepText).join("; ") || s.none}</span></div>
        <div><span>{s.playbooks.postCheck}</span><span>{d.post_check?.within_seconds ? s.approval.postCheckText(duration(d.post_check.within_seconds)) : s.none}</span></div>
        <div><span>{s.playbooks.cooldown}</span><span className="type">{d.cooldown_seconds != null ? duration(d.cooldown_seconds) : s.none}</span></div>
        <div><span>{s.playbooks.maxRuns}</span><span className="type">{d.max_runs_per_hour ?? s.none}</span></div>
        {d.approval_timeout_seconds != null && <div><span>{s.playbooks.approvalTimeout}</span><span className="type">{duration(d.approval_timeout_seconds)}</span></div>}
      </div>
      <p className="hand" style={{ fontSize: 20, color: "var(--muted)" }}>{s.playbooks.runs24(p.runs_24h, p.succeeded_24h)}</p>
    </article>
  );
}

export function Playbooks() {
  usePageTitle(s.playbooks.title);
  const q = usePlaybooks();
  return (
    <>
      <section className="pagehead" aria-label={s.playbooks.title}><div><h1>{s.playbooks.titleA} <em>{s.playbooks.titleB}</em></h1><p>{s.playbooks.readOnly}</p></div></section>
      <Async q={q} rows={3} isEmpty={(d) => d.length === 0} empty={<EmptyState title={s.playbooks.empty} />}>
        {(rows) => <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(min(100%, 420px), 1fr))", gap: 20 }}>{rows.map((p) => <Card key={p.key} p={p} />)}</div>}
      </Async>
    </>
  );
}
