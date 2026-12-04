import { Fragment, useState } from "react";
import { useExperimentSummary, useExperiments } from "../api/hooks";
import type { Experiment } from "../api/types";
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
  const k = Object.keys(s.notebook.kinds).find((p) => name.startsWith(p));
  return k ? (s.notebook.kinds[k] as string) : name;
}

function Bar({ label, d, n, green }: { label: string; d: number; n: number; green?: boolean }) {
  const w = n > 0 ? (d / n) * 100 : 0;
  return (
    <div className={`nb-bar ${green ? "green" : ""}`}>
      <span>{label}</span>
      <span className="bar" role="img" aria-label={s.notebook.barAria(label, d, n)}><i style={{ width: `${w}%` }} /></span>
      <span>{d}/{n}</span>
    </div>
  );
}

function Entry({ e, no }: { e: Experiment; no: number }) {
  const [open, setOpen] = useState(false);
  const m = e.metrics;
  const id = `sum-${e.name}`;
  const rid = runId(e.name);
  return (
    <article className="nb-entry" aria-label={e.name}>
      <div style={{ display: "flex", alignItems: "baseline", gap: 12 }}><span className="no">{no}.</span><h2>{entryTitle(e.name)}</h2></div>
      <span className="src">{rid ? s.notebook.source(rid, e.name) : s.notebook.sourceNoId(e.name)}</span>
      {m?.injections != null && <p className="nb-hand">{s.experiments.injections(m.injections)}{m.mode ? ` · ${s.experiments.mode(m.mode)}` : ""}</p>}
      {m?.obvious && <Bar label={s.experiments.obvious} d={m.obvious.detected} n={m.obvious.n} green />}
      {m?.subtle && m.subtle.n > 0 && <Bar label={s.experiments.subtle} d={m.subtle.detected} n={m.subtle.n} />}
      {m && (m.mttd_median_s != null || m.mttr_median_s != null || m.alerts_by_detector) && (
        <div className="nb-facts">
          {m.mttd_median_s != null && <span>{s.experiments.mttd}: {num(m.mttd_median_s, 1)} {s.units.s}</span>}
          {m.mttr_median_s != null && <span>{s.experiments.mttr}: {num(m.mttr_median_s, 1)} {s.units.s}{m.mttr_n != null ? ` (n=${m.mttr_n})` : ""}</span>}
          {m.alerts_by_detector && <span>{s.experiments.detectors}: {Object.entries(m.alerts_by_detector).map(([k, v]) => `${s.explain.detector[k] ?? k} ${v}`).join(" · ")}</span>}
        </div>
      )}
      {!m && <p className="nb-hand">{s.notebook.noCsv}</p>}
      <span className="src">{s.experiments.files}: {e.files.join(", ")}</span>
      {e.has_summary ? (
        <>
          <button type="button" className="key nb-btn" aria-expanded={open} aria-controls={id} onClick={() => setOpen((v) => !v)}>
            {open ? s.experiments.hideSummary : s.experiments.openSummary}
          </button>
          {open && <div id={id}><Summary name={e.name} /></div>}
        </>
      ) : <p className="src">{s.experiments.noSummary}</p>}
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
      <section className="pagehead" aria-label={s.experiments.title}>
        <div><h1>{s.notebook.titleA} <em>{s.notebook.titleB}</em></h1><p>{s.notebook.sub}</p></div>
      </section>
      <Async q={q} rows={3} isEmpty={(d) => d.length === 0} empty={<EmptyState title={s.experiments.empty} />}>
        {(rows) => (
          <section className="notebook" aria-label={s.notebook.label}>
            <div className="nb-main">
              <div className="spread"><span className="hand" style={{ fontSize: 26, color: "var(--blue-soft)" }}>{s.notebook.heading}</span><span className="hand" style={{ fontSize: 22, color: "var(--blue-soft)" }}>{s.notebook.count(rows.length)}</span></div>
              {orderExperiments(rows).map((e, i) => <Entry key={e.name} e={e} no={i + 1} />)}
            </div>
            <aside className="nb-aside">
              <div className="sticky yellow" style={{ transform: "rotate(1.5deg)" }}><span className="tag">{s.notebook.noteTag}</span><p className="b" style={{ margin: "6px 0 0" }}>{s.experiments.intro}</p></div>
              <div className="sticky blue" style={{ transform: "rotate(-1.2deg)" }}><span className="tag">{s.notebook.orderTag}</span><p className="b" style={{ margin: "6px 0 0" }}>{s.experiments.thesisFirst}</p></div>
            </aside>
          </section>
        )}
      </Async>
    </>
  );
}
