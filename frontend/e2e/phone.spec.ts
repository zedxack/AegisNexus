import { expect, test } from "@playwright/test";
import { expectAccessible, login, OPERATOR, settled, shot, waitPending, watchConsole } from "./helpers";

test.describe.configure({ mode: "serial" });

const SCREENS = [
  ["/", "22-overview-phone"], ["/servers", "22b-servers-phone"], ["/incidents", "23-incidents-phone"], ["/actions", "24-actions-phone"],
  ["/protections", "25-protections-phone"], ["/experiments", "26-experiments-phone"], ["/playbooks", "27-playbooks-phone"], ["/assistant", "28b-assistant-off-phone"],
] as const;

test("phone 390 px: screens fit the width, bottom menu reaches every page", async ({ page }) => {
  await page.goto("/login");
  await shot(page, "21-login-phone", false);
  await login(page, OPERATOR());
  for (const [path, name] of SCREENS) {
    await page.goto(path);
    await expect(page.locator("main h1")).toBeVisible();
    await settled(page);
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    expect(overflow, `${path} must not scroll sideways`).toBeLessThanOrEqual(0);
    await expectAccessible(page);
    await shot(page, name);
  }
  await page.getByRole("button", { name: "Yana" }).click();
  await expect(page.locator("#phone-menu").getByRole("link", { name: "Eksperimentlar" })).toBeVisible();
  await expect(page.locator("#phone-menu").getByRole("button", { name: "Chiqish" })).toBeVisible();
  await shot(page, "28-menu-phone", false);
});

test("phone 390 px: the whole L3 decision is on the first screen", async ({ page }) => {
  const con = watchConsole(page);
  await login(page, OPERATOR());
  const pending = await waitPending(page, "kill_cpu_hog");
  await page.goto(`/incidents/${pending.incident_id}`);

  const panel = page.getByRole("region", { name: "Tavsiya etilgan amal" });
  const box = panel.getByRole("checkbox");
  const approve = panel.getByRole("button", { name: "Tasdiqlash", exact: true });
  const reject = panel.getByRole("button", { name: "Rad etish", exact: true });
  await expect(approve).toBeDisabled();
  await expect(panel.getByRole("button", { name: "Faqat kuzatish" })).toBeVisible();
  await settled(page);
  // above the fixed bottom bar, thumb-sized targets, no sideways scroll
  const barTop = (await page.locator("nav.bottombar").boundingBox())?.y ?? 844;
  for (const b of [approve, reject]) {
    const r = await b.boundingBox();
    expect(r && r.y + r.height).toBeLessThanOrEqual(barTop);
    expect(r?.height).toBeGreaterThanOrEqual(44);
  }
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  await expectAccessible(page);
  await shot(page, "29-incident-phone-pending", false);

  await box.tap();
  await expect(approve).toBeEnabled();
  await shot(page, "29b-incident-phone-checked", false);
  await approve.tap();
  await expect(page.getByRole("status").filter({ hasText: "Tasdiqlandi" })).toBeVisible();
  const a = await (await page.request.get(`/api/v1/actions/${pending.id}`)).json();
  expect(a.status).not.toBe("pending_approval");
  expect(a.decided_by).toContain(OPERATOR());
  await shot(page, "30-incident-phone-approved", false);

  await page.goto(`/servers/${pending.hostname}?metric=cpu.percent&label=&range=1h`);
  await expect(page.locator("main")).toContainText("joriy baza boʻyicha");
  await settled(page);
  await shot(page, "31-server-phone");
  con.check();
});
