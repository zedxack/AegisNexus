// "Today" counting over newest-first API pages (pure, tested).

export function startOfDay(nowMs: number): number {
  const d = new Date(nowMs);
  d.setHours(0, 0, 0, 0);
  return d.getTime();
}

/** "12" or, when the list was cut by the API limit, "12+" (a lower bound, never a guessed total). */
export const countText = (n: number, complete: boolean): string => (complete ? String(n) : `${n}+`);

/** False when a newest-first page of `limit` rows may have cut off rows from `since` onward. */
export function pageCoversSince(rows: { ts: string }[], limit: number, since: number): boolean {
  if (rows.length < limit) return true;
  const oldest = rows[rows.length - 1];
  return oldest !== undefined && Date.parse(oldest.ts) < since;
}

export function median(xs: number[]): number | null {
  if (!xs.length) return null;
  const a = [...xs].sort((x, y) => x - y);
  const m = Math.floor(a.length / 2);
  return a.length % 2 ? (a[m] as number) : ((a[m - 1] as number) + (a[m] as number)) / 2;
}
