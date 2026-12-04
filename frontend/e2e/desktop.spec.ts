import { expect, test } from "@playwright/test";
import { expectAccessible, login, logout, OPERATOR, PASSWORD, shot, VIEWER, waitPending, watchConsole, type Pending } from "./helpers";

test.describe.configure({ mode: "serial" });
let pending: Pending;

test("login screen: wrong password is refused with a clear message", async ({ page }) => {
  const con = watchConsole(page);
  await page.goto("/login");
  await expect(page.getByRole("heading", { name: "Tizimga kirish" })).toBeVisible();
  await expectAccessible(page);
  await shot(page, "01-login-desktop");
  await page.getByLabel("Foydalanuvchi nomi").fill(VIEWER());
  await page.getByLabel("Parol").fill(`${PASSWORD()}-wrong`);
  await page.getByRole("button", { name: "Kirish" }).click();
  await expect(page.getByRole("alert")).toContainText("notoʻgʻri");
  con.check();
});

test("viewer: sees the real pending L3 action but is offered no decision", async ({ page }) => {
  await login(page, VIEWER());
  pending = await waitPending(page, "kill_mem_hog");
  await page.goto(`/incidents/${pending.incident_id}`);
  await expect(page.getByRole("region", { name: "Tavsiya etilgan amal" })).toContainText("operator yoki administrator kerak");
  await expect(page.getByRole("button", { name: /Tasdiqlash/ })).toHaveCount(0);
  await expect(page.getByText("Faqat administrator oʻzgartira oladi.").first()).toBeVisible(); // kill switch locked by role
  await logout(page);
});

test("operator: overview -> open incident -> approve a real pending L3 action (keyboard)", async ({ page }) => {
  const con = watchConsole(page);
  await login(page, OPERATOR());
  await expect(page.getByRole("heading", { level: 1 })).toContainText("serverdan");
  const card = page.getByRole("region", { name: "Faol hodisa" });
  await expect(card).toBeVisible();
  await expect(page.getByText("Jonli ·")).toBeVisible(); // SSE connected
  await expectAccessible(page);
  await shot(page, "02-overview-desktop");

  await card.getByRole("link", { name: "Hodisani ochish →" }).click();
  await expect(page).toHaveURL(new RegExp(`/incidents/${pending.incident_id}$`));
  const approve = page.getByRole("button", { name: "Tasdiqlash va bajarish" });
  await expect(approve).toBeEnabled();
  await expect(page.getByText("Avtomatik xulosa")).toBeVisible();
  await expect(page.getByText("sunʼiy intellekt emas")).toBeVisible();
  await expect(page.getByRole("region", { name: "Tavsiya etilgan amal" })).toContainText("Muvaffaqiyatli"); // real dry-run
  await expectAccessible(page);
  await shot(page, "03-incident-desktop-pending");

  // Keyboard only: Tab until the approve button has focus, then Enter.
  for (let i = 0; i < 80 && !(await approve.evaluate((el) => el === document.activeElement)); i++) await page.keyboard.press("Tab");
  await expect(approve).toBeFocused();
  const outline = await approve.evaluate((el) => getComputedStyle(el).outlineStyle);
  expect(outline).not.toBe("none"); // visible focus
  await page.keyboard.press("Enter");

  await expect(page.getByRole("status").filter({ hasText: "Tasdiqlandi" })).toBeVisible();
  const a = await (await page.request.get(`/api/v1/actions/${pending.id}`)).json();
  expect(a.status).not.toBe("pending_approval");
  expect(a.decided_by).toContain(OPERATOR());
  await expect(page.getByRole("region", { name: "Xronologiya" })).toContainText("Operator tasdiqladi");
  await shot(page, "04-incident-desktop-approved");
  con.check();
});

test("operator: every other screen renders real data, accessibly", async ({ page }) => {
  const con = watchConsole(page);
  await login(page, OPERATOR());
  const screens: [string, string, RegExp | string][] = [
    [`/servers/${pending.hostname}?metric=mem.percent&label=&range=1h`, "05-server-desktop", "joriy baza boʻyicha"],
    ["/incidents", "06-incidents-desktop", pending.hostname],
    ["/actions", "07-actions-desktop", "kill_mem_hog"],
    [`/actions/${pending.id}`, "08-action-detail-desktop", "Dry-run natijasi"],
    ["/playbooks", "09-playbooks-desktop", "kill_cpu_hog"],
    ["/protections", "10-protections-desktop", "Backend soʻray oladigan amal turlari"],
    ["/experiments", "11-experiments-desktop", "baseline-detection"],
  ];
  for (const [path, name, expectText] of screens) {
    await page.goto(path);
    await expect(page.locator("main")).toContainText(expectText);
    await expect(page.locator('[role="status"] .skel')).toHaveCount(0);
    if (name.startsWith("11-")) {
      await page.getByRole("button", { name: "Xulosani koʻrsatish" }).first().click();
      await expect(page.locator(".mdbody").first()).toBeVisible();
    }
    await expectAccessible(page);
    await shot(page, name);
  }
  con.check();
});
