import { expect, test } from "@playwright/test";
import { expectAccessible, login, OPERATOR, shot, waitPending, watchConsole } from "./helpers";

test.describe.configure({ mode: "serial" });

test("phone 390 px: screens fit the width", async ({ page }) => {
  await page.goto("/login");
  await shot(page, "21-login-phone", false);
  await login(page, OPERATOR());
  for (const [path, name] of [["/", "22-overview-phone"], ["/servers", "22b-servers-phone"], ["/incidents", "23-incidents-phone"], ["/actions", "24-actions-phone"], ["/protections", "25-protections-phone"], ["/experiments", "26-experiments-phone"], ["/playbooks", "27-playbooks-phone"]] as const) {
    await page.goto(path);
    await expect(page.locator('[role="status"] .skel')).toHaveCount(0);
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    expect(overflow, `${path} must not scroll sideways`).toBeLessThanOrEqual(0);
    await shot(page, name);
  }
  await page.getByRole("button", { name: "Menyu" }).click();
  await expect(page.locator("#phone-menu").getByRole("link", { name: "Hodisalar" })).toBeVisible();
  await shot(page, "28-menu-phone", false);
});

test("phone 390 px: pager approval flow (docs/design/v2/DeskPager.dc.html)", async ({ page }) => {
  const con = watchConsole(page);
  await login(page, OPERATOR());
  const pending = await waitPending(page, "kill_cpu_hog");
  await page.goto(`/incidents/${pending.incident_id}`);

  const cover = page.getByRole("button", { name: "Himoya qopqogʻini ochish" });
  const approve = page.getByRole("button", { name: "Tasdiqlash", exact: true });
  await expect(approve).toBeDisabled(); // under the cover
  await expect(page.getByRole("button", { name: "Kuzatish", exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Rad etish", exact: true })).toBeVisible();
  await expect(page.getByRole("region", { name: "Hodisa qisqacha" })).toContainText("Tasdiq kutilmoqda");
  // DeskPager: the whole decision is on the first screen, thumb-sized targets, no sideways scroll.
  for (const b of [cover, approve, page.getByRole("button", { name: "Rad etish", exact: true })]) {
    const box = await b.boundingBox();
    expect(box && box.y + box.height).toBeLessThanOrEqual(844);
    expect(box?.height).toBeGreaterThanOrEqual(44);
  }
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  await expect(page.getByRole("region", { name: "Xronologiya" })).toBeHidden(); // collapsed like the design
  await expectAccessible(page);
  await shot(page, "29-incident-phone-pending", false);

  await page.getByRole("button", { name: "Toʻliq hodisani ochish" }).click();
  await expect(page.getByRole("region", { name: "Xronologiya" })).toBeVisible();
  await page.getByRole("button", { name: "Qisqartirish" }).click();

  await cover.tap();
  await expect(approve).toBeEnabled();
  await shot(page, "29b-incident-phone-cover-open", false);
  await approve.tap();
  await expect(page.getByRole("status").filter({ hasText: "Tasdiqlandi" })).toBeVisible();
  const a = await (await page.request.get(`/api/v1/actions/${pending.id}`)).json();
  expect(a.status).not.toBe("pending_approval");
  expect(a.decided_by).toContain(OPERATOR());
  await shot(page, "30-incident-phone-approved", false);

  await page.goto(`/servers/${pending.hostname}?metric=cpu.percent&label=&range=1h`);
  await expect(page.locator("main")).toContainText("joriy baza boʻyicha");
  await shot(page, "31-server-phone");
  con.check();
});
