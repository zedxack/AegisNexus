// A data block (backend/app/assistant/format.py) as tables:
//   <data id="d1">
//   {"tool":…, "ustunlar":"id|qoida|…", "hammasida":{…}, "qatorlar":3, …}
//   pipe rows, optionally a truncation note
//   </data>
// "ustunlar" may hold several row kinds ("I|id|…; A|id|…"). Anything unexpected -> null or a note:
// the raw text is always available next to this view.

export interface BlockTable { kind: string; columns: string[]; rows: string[][] }
export interface DataView { fields: [string, string][]; tables: BlockTable[]; notes: string[] }

const SKIP = new Set(["tool", "ustunlar", "hammasida"]);

const record = (v: unknown): Record<string, unknown> | null =>
  typeof v === "object" && v !== null && !Array.isArray(v) ? (v as Record<string, unknown>) : null;

/** Header values; grouped counts become one field per dimension ("guruhlar.host"). */
function fields(header: Record<string, unknown>): [string, string][] {
  const out: [string, string][] = [];
  for (const [key, value] of Object.entries(header)) {
    if (SKIP.has(key) || value === null || value === "") continue;
    const nested = record(value);
    if (!nested) out.push([key, String(value)]);
    else for (const [dim, counts] of Object.entries(nested)) {
      const inner = record(counts);
      out.push([`${key}.${dim}`, inner ? Object.entries(inner).map(([k, n]) => `${k}: ${String(n)}`).join(", ") : String(counts)]);
    }
  }
  return out;
}

export function parseBlock(text: string): DataView | null {
  const lines = text.split("\n");
  if (!lines[0]?.startsWith("<data ")) return null;
  let header: Record<string, unknown> | null;
  try {
    header = record(JSON.parse(lines[1] ?? ""));
  } catch {
    return null;
  }
  if (!header || typeof header.ustunlar !== "string") return null;
  const body = lines.slice(2).filter((l) => l !== "</data>" && l !== "");
  const sections = header.ustunlar.split("; ");
  const typed = sections.every((x) => /^[A-Z]\|/.test(x));
  const notes: string[] = [];

  if (typed) {
    const tables = sections.map((x) => {
      const [kind = "", ...columns] = x.replace(/ \([^)]*\)$/, "").split("|");
      return { kind, columns, rows: [] as string[][] };
    });
    for (const line of body) {
      const [kind, ...cells] = line.split("|");
      const table = tables.find((t) => t.kind === kind);
      if (table && cells.length === table.columns.length) table.rows.push(cells);
      else notes.push(line);
    }
    return { fields: fields(header), tables: tables.filter((t) => t.rows.length > 0), notes };
  }

  const columns = header.ustunlar.split("|");
  // values shared by every row are written once in the header: put them back as columns
  const common = Object.entries(record(header.hammasida) ?? {});
  const rows: string[][] = [];
  for (const line of body) {
    const cells = line.split("|");
    if (cells.length === columns.length) rows.push([...cells, ...common.map(([, v]) => String(v))]);
    else notes.push(line);
  }
  const tables = rows.length ? [{ kind: "", columns: [...columns, ...common.map(([k]) => k)], rows }] : [];
  return { fields: fields(header), tables, notes };
}
