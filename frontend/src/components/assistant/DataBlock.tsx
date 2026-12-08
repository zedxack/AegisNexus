import { useState } from "react";
import { parseBlock } from "../../lib/block";
import { s } from "../../strings";

const named = (names: Record<string, string>, key: string): string => names[key] ?? key;

function fieldName(key: string): string {
  const [head = key, dim] = key.split(".");
  const base = named(s.assistant.block.fields, head);
  return dim ? `${base} · ${dim}` : base;
}

/** The data block behind a citation: a readable table, with the original text one button away. */
export function DataBlock({ title, text }: { title: string; text: string }) {
  const [raw, setRaw] = useState(false);
  const view = parseBlock(text);
  return (
    <div className="datablock" role="region" aria-label={title}>
      <div className="row spread">
        <b className="small mono">{title}</b>
        {view && <button type="button" className="btn ghost" aria-pressed={raw} onClick={() => setRaw((v) => !v)}>{s.assistant.block.raw}</button>}
      </div>
      {!view || raw ? <pre className="block" role="region" aria-label={`${title} · ${s.assistant.block.raw}`} tabIndex={0}>{text}</pre> : (
        <>
          <dl>
            {view.fields.map(([k, v]) => <div key={k}><dt>{fieldName(k)}</dt><dd className="mono">{v}</dd></div>)}
          </dl>
          {view.tables.map((t) => {
            const caption = t.kind ? named(s.assistant.block.kinds, t.kind) : s.assistant.block.rows;
            return (
              <div className="scroll" role="region" aria-label={`${title} · ${caption}`} tabIndex={0} key={t.kind}>
                <table>
                  {t.kind && <caption>{caption}</caption>}
                  <thead><tr>{t.columns.map((c) => <th key={c} scope="col">{c}</th>)}</tr></thead>
                  <tbody>{t.rows.map((r, i) => <tr key={i}>{r.map((c, j) => <td key={j} className="mono">{c}</td>)}</tr>)}</tbody>
                </table>
              </div>
            );
          })}
          {view.tables.length === 0 && view.notes.length === 0 && <p className="small mute">{s.assistant.block.empty}</p>}
          {view.notes.map((n, i) => <p key={i} className="tiny dim">{n}</p>)}
        </>
      )}
    </div>
  );
}
