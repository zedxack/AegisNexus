import { Fragment, useState } from "react";
import { useExperimentSummary, useExperiments } from "../api/hooks";
import type { Experiment } from "../api/types";
import { PageHead } from "../components/PageHead";
import { Async, EmptyState, ErrorState, LoadingState, usePageTitle } from "../components/ui";
import { num } from "../lib/format";
import { parseMarkdown, type Block, type Inline } from "../lib/markdown";
import { s } from "../strings";

const Inl = ({ parts }: { parts: Inline[] }) => (
  <>{parts.map((p, i) => (p.t === "code" ? <code key={i}>{p.v}</code> : p.t === "bold" ? <strong key={i}>{p.v}</strong> : <Fragment key={i}>{p.v}</Fragment>))}</>
);

function Md({ blocks, label }: { blocks: Block[]; label: string }) {
  return (
    <div className="mdbody">
      {blocks.map((b, i) => {
        if (b.k === "h") return <h3 key={i}><Inl parts={b.text} /></h3>;
        if (b.k === "p") return <p key={i}><Inl parts={b.text} /></p>;
        if (b.k === "ul") return <ul key={i}>{b.items.map((it, j) => <li key={j}><Inl parts={it} /></li>)}</ul>;
        return (
          <div className="scroll" key={i} role="region" aria-label={`${label} · ${i + 1}`} tabIndex={0}>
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
  return <Md blocks={parseMarkdown(q.data)} label={name} />;
}

/** "baseline-detection-01a22a70" -> run id "01a22a70" (the committed directory name carries it). */
export function runId(name: string): string | null {
  return /-([0-9a-f]{8})(?:-v\d+)?$/.exec(name)?.[1] ?? null;
}

function entryTitle(name: string): string {
  const k = Object.keys(s.experiments.kinds).find((p) => name.startsWith(p));
  return k ? (s.experiments.kinds[k] as string) : name;
}

function Bar({ label, d, n }: { label: string; d: number; n: number }) {
  const w = n > 0 ? (d / n) * 100 : 0;
  return (
    <div className="exp-bar">
      <span>{label}</span>
      <span className="bar" role="img" aria-label={s.experiments.barAria(label, d, n)}><i style={{ width: `${w}%` }} /></span>
      <span className="mono">{d}/{n}</span>
    </div>
  );
}

function Entry({ e }: { e: Experiment }) {
  const [open, setOpen] = useState(false);
  const m = e.metrics;
  const id = `sum-${e.name}`;
  const rid = runId(e.name);
  return (
    <article className="card" aria-label={e.name}>
      <div className="cardhead"><h2>{entryTitle(e.name)}</h2></div>
      <p className="mono tiny dim">{rid ? s.experiments.source(rid, e.name) : s.experiments.sourceNoId(e.name)}</p>
      {m?.injections != null && <p className="small mute">{s.experiments.injections(m.injections)}{m.mode ? ` · ${s.experiments.mode(m.mode)}` : ""}</p>}
      {m?.obvious && <Bar label={s.experiments.obvious} d={m.obvious.detected} n={m.obvious.n} />}
      {m?.subtle && m.subtle.n > 0 && <Bar label={s.experiments.subtle} d={m.subtle.detected} n={m.subtle.n} />}
      {m && (m.mttd_median_s != null || m.mttr_median_s != null || m.alerts_by_detector) && (
        <div className="kv">
          {m.mttd_median_s != null && <div><span>{s.experiments.mttd}</span><span className="mono">{num(m.mttd_median_s, 1)} {s.units.s}</span></div>}
          {m.mttr_median_s != null && <div><span>{s.experiments.mttr}</span><span className="mono">{num(m.mttr_median_s, 1)} {s.units.s}{m.mttr_n != null ? ` (n=${m.mttr_n})` : ""}</span></div>}
          {m.alerts_by_detector && <div><span>{s.experiments.detectors}</span><span>{Object.entries(m.alerts_by_detector).map(([k, v]) => `${s.explain.detector[k] ?? k} ${v}`).join(" · ")}</span></div>}
        </div>
      )}
      {!m && <p className="small mute">{s.experiments.noCsv}</p>}
      <p className="tiny dim">{s.experiments.files}: {e.files.join(", ")}</p>
      {e.has_summary ? (
        <>
          <button type="button" className="btn ghost" aria-expanded={open} aria-controls={id} onClick={() => setOpen((v) => !v)}>
            {open ? s.experiments.hideSummary : s.experiments.openSummary}
          </button>
          {open && <div id={id}><Summary name={e.name} /></div>}
        </>
      ) : <p className="tiny dim">{s.experiments.noSummary}</p>}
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
      <PageHead title={s.experiments.title} sub={s.experiments.intro}>
        {q.data && <span className="st">{s.experiments.count(q.data.length)}</span>}
      </PageHead>
      <Async q={q} rows={3} isEmpty={(d) => d.length === 0} empty={<EmptyState title={s.experiments.empty} />}>
        {(rows) => (
          <>
            <p className="small mute">{s.experiments.thesisFirst}</p>
            <div className="stack">{orderExperiments(rows).map((e) => <Entry key={e.name} e={e} />)}</div>
          </>
        )}
      </Async>
    </>
  );
}
