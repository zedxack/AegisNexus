import { expect, test, type Locator, type Page } from "@playwright/test";
import { ADMIN, expectAccessible, login, logout, OPERATOR, PASSWORD, settled, shot, VIEWER, waitPending, watchConsole, type Pending } from "./helpers";

test.describe.configure({ mode: "serial" });
let pending: Pending;

const panel = (page: Page): Locator => page.getByRole("region", { name: "Tavsiya etilgan amal" });

async function tabTo(page: Page, target: Locator): Promise<void> {
  for (let i = 0; i < 80 && !(await target.evaluate((el) => el === document.activeElement)); i++) await page.keyboard.press("Tab");
  await expect(target).toBeFocused();
  expect(await target.evaluate((el) => getComputedStyle(el).outlineStyle), "visible focus ring").not.toBe("none");
}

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
  await expect(panel(page)).toContainText("operator yoki administrator kerak");
  await expect(panel(page).getByRole("button")).toHaveCount(0);
  await expect(panel(page).getByRole("checkbox")).toHaveCount(0);
  await page.goto("/");
  await expect(page.getByRole("button", { name: "Kill switch" })).toHaveCount(0);
  await page.goto("/protections");
  await expect(page.getByText("Faqat administrator oʻzgartira oladi.")).toBeVisible();
  await logout(page);
});

test("admin: the kill switch asks first, and cancelling changes nothing", async ({ page }) => {
  await login(page, ADMIN());
  await settled(page);
  const before = await (await page.request.get("/api/v1/protections")).json();
  await page.getByRole("button", { name: "Kill switch" }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog).toContainText("Avtomatik javob");
  await expectAccessible(page);
  await shot(page, "02b-killswitch-confirm-desktop", false);
  await page.keyboard.press("Escape");
  await expect(dialog).toHaveCount(0);
  const after = await (await page.request.get("/api/v1/protections")).json();
  expect(after.autoremediation).toEqual(before.autoremediation);
  await logout(page);
});

test("operator: overview banner -> incident -> two-step approval of a real pending L3 action (keyboard)", async ({ page }) => {
  const con = watchConsole(page);
  await login(page, OPERATOR());
  const banner = page.getByRole("region", { name: "tasdiq kutilmoqda" });
  await expect(banner).toContainText(pending.hostname);
  await expect(page.getByText("yangilanish jonli")).toBeVisible(); // SSE connected
  await expect(page.getByRole("region", { name: "Serverlar" })).toContainText(pending.hostname);
  await settled(page);
  await expectAccessible(page);
  await shot(page, "02-overview-desktop");

  await banner.getByRole("link", { name: "Koʻrib chiqish va qaror qilish" }).click();
  await expect(page).toHaveURL(new RegExp(`/incidents/${pending.incident_id}$`));
  const box = panel(page).getByRole("checkbox");
  const approve = panel(page).getByRole("button", { name: "Tasdiqlash", exact: true });
  await expect(approve).toBeDisabled(); // step 1 is not done yet
  await expect(panel(page).getByRole("button", { name: "Rad etish" })).toBeEnabled();
  await expect(page.getByText("Avtomatik xulosa")).toBeVisible();
  await expect(page.getByText("sunʼiy intellekt emas")).toBeVisible();
  await expect(panel(page)).toContainText("Muvaffaqiyatli"); // real dry-run
  await settled(page);
  await expectAccessible(page);
  await shot(page, "03-incident-desktop-pending");

  // Keyboard only: Tab to the box, Space, Tab to the button, Enter.
  await tabTo(page, box);
  await page.keyboard.press("Space");
  await expect(box).toBeChecked();
  await expect(approve).toBeEnabled();
  await shot(page, "03b-incident-desktop-checked", false);
  await page.keyboard.press("Tab");
  await expect(approve).toBeFocused();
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
    ["/servers", "05b-servers-redirect-desktop", "Server maʼlumoti"],
    ["/incidents", "06-incidents-desktop", pending.hostname],
    ["/actions", "07-actions-desktop", "kill_mem_hog"],
    [`/actions/${pending.id}`, "08-action-detail-desktop", "Dry-run natijasi"],
    ["/playbooks", "09-playbooks-desktop", "kill_cpu_hog"],
    ["/protections", "10-protections-desktop", "Backend soʻray oladigan amal turlari"],
    ["/experiments", "11-experiments-desktop", "baseline-detection"],
    ["/assistant", "12-assistant-off-desktop", "oʻchiq"], // the default: ASSISTANT_ENABLED=false
  ];
  for (const [path, name, expectText] of screens) {
    await page.goto(path);
    await expect(page.locator("main")).toContainText(expectText);
    await settled(page);
    if (name.startsWith("11-")) {
      await page.getByRole("button", { name: "Xulosani koʻrsatish" }).first().click();
      await expect(page.locator(".mdbody").first()).toBeVisible();
    }
    await expectAccessible(page);
    await shot(page, name);
  }
  con.check();
});

test("1024 px: the menu is icons only and keeps its accessible names", async ({ page }) => {
  await page.setViewportSize({ width: 1024, height: 800 });
  await login(page, OPERATOR());
  await settled(page);
  expect((await page.locator("aside.side").boundingBox())?.width).toBe(64);
  await expect(page.getByRole("navigation", { name: "Asosiy menyu" }).getByRole("link", { name: /Insidentlar/ })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
  await expectAccessible(page);
  await shot(page, "13-overview-tablet", false);
});
