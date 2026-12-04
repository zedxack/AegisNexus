// Incident titles come from the analyzer's message templates ("CPU yuklanishi yuqori: 100% (> 90%,
// 60 s)"). The sheet shows a short human title and moves the numbers to the subtitle. Pure: the
// text is only split, never rewritten with invented facts.

import { s } from "../strings";

export interface ShortTitle { title: string; detail: string }

const FORECAST = /^(Disk \S+) taxminan (.+? to'ladi) \((.*)\)$/;

export function shortTitle(raw: string): ShortTitle {
  const t = raw.trim();
  const fc = FORECAST.exec(t);
  if (fc) return { title: s.titles.diskFilling(fc[1] as string), detail: `taxminan ${fc[2] as string} · ${fc[3] as string}` };
  const colon = t.indexOf(": ");
  if (colon > 0) return { title: t.slice(0, colon), detail: t.slice(colon + 2) };
  const paren = /^(.*?) \((.*)\)$/.exec(t);
  if (paren && paren[1]) return { title: paren[1], detail: paren[2] as string };
  return { title: t, detail: "" };
}
