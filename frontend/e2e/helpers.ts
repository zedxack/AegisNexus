import AxeBuilder from "@axe-core/playwright";
import { expect, type Page } from "@playwright/test";
import { mkdirSync } from "node:fs";
import { join } from "node:path";

export const env = (k: string): string => {
  const v = process.env[k];
  if (!v) throw new Error(`${k} is not set (run scripts/e2e-frontend.sh)`);
  return v;
};
export const OPERATOR = (): string => env("E2E_OPERATOR");
export const VIEWER = (): string => env("E2E_VIEWER");
export const ADMIN = (): string => env("E2E_ADMIN");
export const PASSWORD = (): string => env("E2E_PASSWORD");

export async function login(page: Page, username: string): Promise<void> {
  await page.goto("/login");
  await page.getByLabel("Foydalanuvchi nomi").fill(username);
  await page.getByLabel("Parol").fill(PASSWORD());
  await page.getByRole("button", { name: "Kirish" }).click();
  // <main> exists on every viewport
  await expect(page.locator("main#main")).toBeVisible();
  // Stage 12a: the app is served over HTTPS and the session cookie is Secure + HttpOnly + SameSite=Strict
  if (page.url().startsWith("https://")) {
    const session = (await page.context().cookies()).filter((c) => c.httpOnly);
    expect(session.length).toBeGreaterThan(0);
    for (const c of session) {
      expect(c.secure).toBe(true);
      expect(c.sameSite).toBe("Strict");
    }
  }
}

export async function logout(page: Page): Promise<void> {
  const res = await page.request.post("/api/v1/auth/logout", { headers: { "X-CSRF-Token": await csrf(page) } });
  expect(res.status()).toBe(204);
}

export async function csrf(page: Page): Promise<string> {
  const me = await page.request.get("/api/v1/auth/me");
  return ((await me.json()) as { csrf_token: string }).csrf_token;
}

export interface Pending { id: string; incident_id: string; playbook_key: string; hostname: string }

/** Poll the real API until the responder has a pending L3 action in phase `approval` (dry-run done). */
export async function waitPending(page: Page, playbook: string, timeoutMs = 9 * 60_000): Promise<Pending> {
  const end = Date.now() + timeoutMs;
  let last = "no response yet";
  while (Date.now() < end) {
    // poll below uvicorn's 5 s keep-alive: at exactly 5 s the server may close the idle socket as it is reused
    // (ECONNRESET, seen 2026-12-04 19:26); a transient network error is retried, an HTTP error is not hidden
    const r = await page.request.get("/api/v1/actions?status=pending_approval").catch((e: unknown) => {
      if (e instanceof Error && /ECONNRESET|socket hang up/.test(e.message)) return null;
      throw e;
    });
    last = r ? `HTTP ${r.status()}` : "socket reset";
    if (r && [401, 403].includes(r.status())) throw new Error(`pending-approval poll refused: ${last}`);
    if (r?.ok()) {
      const rows = (await r.json()) as (Pending & { phase: string })[];
      const hit = rows.find((a) => a.playbook_key === playbook && a.phase === "approval" && a.incident_id);
      if (hit) return hit;
    }
    await page.waitForTimeout(3000);
  }
  throw new Error(`no pending ${playbook} action within ${timeoutMs / 1000}s (last poll: ${last}; is the fault running?)`);
}

/** WCAG 2.x A + AA rules, including colour contrast. */
export async function expectAccessible(page: Page): Promise<void> {
  const res = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]).analyze();
  const summary = res.violations.map((v) => `${v.id}: ${v.nodes.length}x ${v.nodes.slice(0, 3).map((n) => n.target.join(" ")).join(" | ")}`);
  expect(summary, "axe WCAG AA violations").toEqual([]);
}

/** Records console errors and CSP violations; call .check() at the end of a test. */
export function watchConsole(page: Page): { check: () => void } {
  const errors: string[] = [];
  page.on("console", (m) => { if (m.type() === "error") errors.push(m.text()); });
  page.on("pageerror", (e) => errors.push(e.message));
  return { check: () => expect(errors.filter((e) => !/Failed to load resource.*(401|409)/.test(e)), "console errors").toEqual([]) };
}

/** Skeletons gone = the data of the screen has arrived. */
export async function settled(page: Page): Promise<void> {
  await expect(page.locator(".skel")).toHaveCount(0);
}

export async function shot(page: Page, name: string, fullPage = true): Promise<void> {
  const dir = process.env.E2E_SHOTS;
  if (!dir) return;
  mkdirSync(dir, { recursive: true });
  await page.evaluate(() => document.fonts.ready);
  // A full-page image has no viewport: the fixed phone menu would be drawn across the middle of it.
  // (Element styles, not an injected stylesheet: the page's CSP refuses the latter.)
  const pin = (value: string) => page.evaluate((v) => document.querySelectorAll<HTMLElement>("nav.bottombar, .banner").forEach((el) => { el.style.position = v; }), value);
  if (fullPage) await pin("static");
  await page.screenshot({ path: join(dir, `${name}.png`), fullPage, animations: "disabled", caret: "hide" });
  if (fullPage) await pin("");
}
