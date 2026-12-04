// A deliberately tiny Markdown subset for the committed experiment summaries: headings, tables,
// bullet lists, paragraphs, `code` and **bold**. Output is data (no HTML strings), so there is no
// injection surface: React renders the nodes.

export type Inline = { t: "text" | "code" | "bold"; v: string };
export type Block =
  | { k: "h"; level: number; text: Inline[] }
  | { k: "p"; text: Inline[] }
  | { k: "ul"; items: Inline[][] }
  | { k: "table"; head: Inline[][]; rows: Inline[][][] };

export function inline(src: string): Inline[] {
  const out: Inline[] = [];
  const re = /(`[^`]+`|\*\*[^*]+\*\*)/g;
  let last = 0;
  for (const m of src.matchAll(re)) {
    const i = m.index ?? 0;
    if (i > last) out.push({ t: "text", v: src.slice(last, i) });
    const tok = m[0];
    out.push(tok.startsWith("`") ? { t: "code", v: tok.slice(1, -1) } : { t: "bold", v: tok.slice(2, -2) });
    last = i + tok.length;
  }
  if (last < src.length) out.push({ t: "text", v: src.slice(last) });
  return out;
}

const cells = (line: string): string[] => line.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map((c) => c.trim());
const isSep = (line: string): boolean => /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/.test(line);

export function parseMarkdown(md: string): Block[] {
  const lines = md.replace(/\r/g, "").split("\n");
  const blocks: Block[] = [];
  let para: string[] = [];
  const flush = (): void => { if (para.length) { blocks.push({ k: "p", text: inline(para.join(" ")) }); para = []; } };
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i] as string;
    const h = /^(#{1,6})\s+(.*)$/.exec(line);
    if (h) { flush(); blocks.push({ k: "h", level: (h[1] as string).length, text: inline(h[2] as string) }); continue; }
    if (line.trim().startsWith("|") && isSep(lines[i + 1] ?? "")) {
      flush();
      const head = cells(line).map(inline);
      const rows: Inline[][][] = [];
      i += 2;
      while (i < lines.length && (lines[i] as string).trim().startsWith("|")) { rows.push(cells(lines[i] as string).map(inline)); i++; }
      i--;
      blocks.push({ k: "table", head, rows });
      continue;
    }
    if (/^\s*[-*]\s+/.test(line)) {
      flush();
      const items: Inline[][] = [];
      while (i < lines.length && /^\s*[-*]\s+/.test(lines[i] as string)) { items.push(inline((lines[i] as string).replace(/^\s*[-*]\s+/, ""))); i++; }
      i--;
      blocks.push({ k: "ul", items });
      continue;
    }
    if (line.trim() === "") flush(); else para.push(line.trim());
  }
  flush();
  return blocks;
}
