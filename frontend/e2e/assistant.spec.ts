// `make e2e-assistant`: the REAL local model answers (CPU only: tens of seconds per question).
// The model's wording is not asserted; what the UI does with a real stream is.
import { expect, test, type Page } from "@playwright/test";
import { expectAccessible, login, logout, OPERATOR, settled, shot, VIEWER, waitPending, watchConsole } from "./helpers";

test.skip(process.env.E2E_ASSISTANT !== "1", "needs the real local model: run `make e2e-assistant`");
test.describe.configure({ mode: "serial" });
// The headless browser shares two cores with the model: trace screencasting and the spinner animation
// (software rendered) slowed an answer from ~40 s (CLI) to past the 180 s limit.
test.use({ trace: "off", contextOptions: { reducedMotion: "reduce" } });

const ANSWER = 200_000;

async function ask(page: Page, name: string, question: string): Promise<void> {
  const input = page.getByRole("textbox", { name: `${name}ga savol` });
  await input.fill(question);
  await input.press("Enter");
}

const lastAnswer = (page: Page, name: string) => page.getByRole("article", { name }).last();

test("operator: steps stream, provisional becomes final, citations open, feedback is stored", async ({ page }) => {
  const con = watchConsole(page);
  await login(page, OPERATOR());
  await waitPending(page, "kill_mem_hog");
  const { name, state, model_up } = await (await page.request.get("/api/v1/assistant-status")).json();
  expect([state, model_up]).toEqual(["ready", true]);
  await page.goto("/assistant");
  await expect(page.getByRole("heading", { level: 1 })).toContainText("EKSPERIMENTAL");
  await ask(page, name, "web-01 serverida hozir qanday faol alertlar bor?");
  const answer = lastAnswer(page, name);
  await expect(answer).toHaveAttribute("aria-busy", "true");
  await expect(answer.locator(".steps li").first()).toBeVisible({ timeout: ANSWER });
  await shot(page, "01-assistant-streaming-desktop", false);
  await expect(answer).toHaveAttribute("aria-busy", "false", { timeout: ANSWER });
  await expect(page).toHaveURL(/\/assistant\?s=/);
  await expect(answer.locator(".text")).not.toHaveClass(/provisional/);
  const cite = answer.locator("button.cite").first();
  await expect(cite).toBeVisible();
  await cite.click();
  await expect(answer.locator(".datablock table")).toContainText("qiymat");
  await answer.getByRole("button", { name: "Xom maʼlumot" }).click();
  await expect(answer.locator("pre.block")).toContainText('<data id="d1">');
  await answer.getByRole("button", { name: "Xom maʼlumot" }).click();
  await answer.getByRole("button", { name: "Foydali" }).click();
  await expect(answer.getByText("Bahoingiz saqlandi.")).toBeVisible();
  await settled(page);
  await expectAccessible(page);
  await shot(page, "02-assistant-answer-desktop");

  await page.goto("/");
  await expect(page.getByRole("region", { name })).toContainText("web-01 serverida hozir");
  await settled(page);
  await shot(page, "03-overview-assistant-card-desktop");

  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/assistant");
  await page.getByRole("button", { name: /web-01 serverida hozir/ }).click();
  await expect(lastAnswer(page, name)).toBeVisible();
  await settled(page);
  expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
  await expectAccessible(page);
  await shot(page, "04-assistant-answer-phone");
  con.check();
});

test("operator: a proposal is accepted through the responder path (never an approval)", async ({ page }) => {
  await login(page, OPERATOR());
  const pending = await waitPending(page, "kill_mem_hog");
  const { name } = await (await page.request.get("/api/v1/assistant-status")).json();
  await page.goto("/assistant");
  await ask(page, name, "web-01 da xotira yuqori. kill_mem_hog playbookini taklif qil.");
  const answer = lastAnswer(page, name);
  await expect(answer).toHaveAttribute("aria-busy", "false", { timeout: ANSWER });
  await expect(page).toHaveURL(/\/assistant\?s=/);
  await settled(page);
  const accept = answer.getByRole("button", { name: "Qabul qilish" });
  // whether the model calls propose_action is the model's choice: without it there is no card
  test.skip((await accept.count()) === 0, "the model answered without proposing an action");
  await shot(page, "05-assistant-proposal-desktop");
  await accept.click();
  await expect(answer).toContainText("amal allaqachon mavjud");
  await expect(answer.getByRole("link", { name: "Insidentga oʻtish →" })).toHaveAttribute("href", `/incidents/${pending.incident_id}`);
  const a = await (await page.request.get(`/api/v1/actions/${pending.id}`)).json();
  expect(a.status).toBe("pending_approval"); // accepting a proposal approves nothing
  await shot(page, "06-assistant-proposal-accepted-desktop");
});

test("viewer: asks, but is offered no proposal button", async ({ page }) => {
  await login(page, VIEWER());
  const { name } = await (await page.request.get("/api/v1/assistant-status")).json();
  await page.goto("/assistant");
  await ask(page, name, "web-01 da kill_mem_hog playbookini taklif qil.");
  await expect(lastAnswer(page, name)).toHaveAttribute("aria-busy", "false", { timeout: ANSWER });
  await expect(page.getByRole("button", { name: "Qabul qilish" })).toHaveCount(0);
  await settled(page);
  await shot(page, "07-assistant-viewer-desktop");
  await logout(page);
});
