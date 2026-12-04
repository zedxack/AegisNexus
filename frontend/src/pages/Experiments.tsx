import { Fragment, useState } from "react";
import { useExperimentSummary, useExperiments } from "../api/hooks";
import type { Experiment } from "../api/types";
import { Async, EmptyState, LoadingState, ErrorState, usePageTitle } from "../components/ui";
import { num } from "../lib/format";
import { parseMarkdown, type Block, type Inline } from "../lib/markdown";
import { s } from "../strings";

const Inl = ({ parts }: { parts: Inline[] }) => (
  <>{parts.map((p, i) => (p.t === "code" ? <code key={i}>{p.v}</code> : p.t === "bold" ? <strong key={i}>{p.v}</strong> : <Fragment key={i}>{p.v}</Fragment>))}</>
);

function Md({ blocks }: { blocks: Block[] }) {
  return (
    <div className="mdbody">
      {blocks.map((b, i) => {
        if (b.k === "h") return <h3 key={i}><Inl parts={b.text} /></h3>;
        if (b.k === "p") return <p key={i}><Inl parts={b.text} /></p>;
        if (b.k === "ul") return <ul key={i}>{b.items.map((it, j) => <li key={j}><Inl parts={it} /></li>)}</ul>;
        return (
          <div className="tablewrap" key={i}>
            <table>
              <thead><tr>{b.head.map((h, j) => <th key={j}><Inl parts={h} /></th>)}</tr></thead>
              <tbody>{b.rows.map((r, j) => <tr key={j}>{r.map((c, k) => <td key={k}><Inl parts={c} /></td>)}</tr>)}</tbody>
            </table>
          </div>
        );
      })}
    </div>
  );
}

function Summary({ name }: { name: string }) {
  const q = useExperimentSummary(name, true);
  if (q.isPending) return <LoadingState rows={1} />;
  if (q.isError) return <ErrorState error={q.error} onRetry={() => void q.refetch()} />;
  return <Md blocks={parseMarkdown(q.data)} />;
}

function Card({ e }: { e: Experiment }) {
  const [open, setOpen] = useState(false);
  const m = e.metrics;
  const id = `sum-${e.name}`;
  return (
    <article className="card" aria-label={e.name}>
      <div style={{ display: "grid", gap: 4 }}>
        <h2 className="mono" style={{ fontSize: 16 }}>{e.name}</h2>
        {m?.injections != null && <span className="small muted">{s.experiments.injections(m.injections)}{m.mode ? ` · ${s.experiments.mode(m.mode)}` : ""}</span>}
      </div>
      {m && (m.obvious || m.mttd_median_s != null || m.alerts_by_detector) && (
        <div className="grid g-kpi">
          {m.obvious && <div className="kpi"><span className="small muted">{s.experiments.obvious}</span><span className="v">{m.obvious.detected}<small>/{m.obvious.n}</small></span></div>}
          {m.subtle && m.subtle.n > 0 && <div className="kpi"><span className="small muted">{s.experiments.subtle}</span><span className="v">{m.subtle.detected}<small>/{m.subtle.n}</small></span></div>}
          {m.mttd_median_s != null && <div className="kpi"><span className="small muted">{s.experiments.mttd}</span><span className="v">{num(m.mttd_median_s, 0)}<small> {s.units.s}</small></span></div>}
          {m.mttr_median_s != null && <div className="kpi"><span className="small muted">{s.experiments.mttr}</span><span className="v">{num(m.mttr_median_s, 0)}<small> {s.units.s}</small></span></div>}
          {m.alerts_by_detector && Object.entries(m.alerts_by_detector).map(([k, v]) => (
            <div className="kpi" key={k}><span className="small muted">{s.experiments.detectors}: {k}</span><span className="v">{v}</span></div>
          ))}
        </div>
      )}
      <p className="small muted mono" style={{ overflowWrap: "anywhere" }}>{s.experiments.files}: {e.files.join(", ")}</p>
      {e.has_summary ? (
        <>
          <button type="button" className="btn" style={{ alignSelf: "flex-start" }} aria-expanded={open} aria-controls={id} onClick={() => setOpen((v) => !v)}>
            {open ? s.experiments.hideSummary : s.experiments.openSummary}
          </button>
          {open && <div id={id}><Summary name={e.name} /></div>}
        </>
      ) : <p className="small muted">{s.experiments.noSummary}</p>}
    </article>
  );
}

const PRIORITY = ["baseline-", "holdout-", "stage8-", "ml-sanity", "verification-", "tuning-"];
/** Thesis runs first (baseline, holdout, stage 8), then checks and tuning records; newest first inside a group. */
export function orderExperiments(rows: Experiment[]): Experiment[] {
  const rank = (n: string): number => { const i = PRIORITY.findIndex((p) => n.startsWith(p)); return i < 0 ? PRIORITY.length : i; };
  return [...rows].sort((a, b) => rank(a.name) - rank(b.name) || b.name.localeCompare(a.name));
}

export function Experiments() {
  usePageTitle(s.experiments.title);
  const q = useExperiments();
  return (
    <>
      <header className="pagehead"><div style={{ display: "grid", gap: 6 }}><h1>{s.experiments.title}</h1><p className="soft small">{s.experiments.intro}</p></div></header>
      <Async q={q} rows={3} isEmpty={(d) => d.length === 0} empty={<EmptyState title={s.experiments.empty} />}>
        {(rows) => <div style={{ display: "grid", gap: 16 }}><p className="small muted">{s.experiments.thesisFirst}</p>{orderExperiments(rows).map((e) => <Card key={e.name} e={e} />)}</div>}
      </Async>
    </>
  );
}
