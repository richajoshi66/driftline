import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
import { CASES, FIRST, mockApi } from "./mock-api";

// Check the settled page: mid-transition, fading colours would be measured half way.
test.use({ reducedMotion: "reduce" });

async function violations(page: Page) {
  const results = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
    .analyze();
  return results.violations.map((v) => `${v.id}: ${v.nodes.length} × ${v.help}`);
}

for (const scheme of ["light", "dark"] as const) {
  test.describe(`${scheme} mode`, () => {
    test.use({ colorScheme: scheme });

    test("the queue has no WCAG 2.2 AA violations", async ({ page }) => {
      await mockApi(page);
      await page.goto("/");
      await expect(page.locator("li.queue-row")).toHaveCount(FIRST.items.length);
      await expect(page.getByText("Passed its holdout test")).toBeVisible();
      expect(await violations(page)).toEqual([]);
    });

    test("an updated order has no WCAG 2.2 AA violations", async ({ page }) => {
      const api = await mockApi(page);
      await page.goto("/");
      const target = FIRST.items[3];
      if (!target) throw new Error("the fixture has orders");
      api.rescore(target.order_id, 0.6);
      await expect(page.getByText("Updated")).toBeVisible();
      expect(await violations(page)).toEqual([]);
    });

    test("the model page, with its tables open, has no WCAG 2.2 AA violations", async ({
      page,
    }) => {
      await mockApi(page);
      await page.goto("/#/model");
      await expect(page.getByText("The rule alarms")).toBeVisible();
      for (const summary of await page.locator("details summary").all()) await summary.click();
      expect(await violations(page)).toEqual([]);
    });

    test("the cases list has no WCAG 2.2 AA violations", async ({ page }) => {
      await mockApi(page);
      await page.goto("/#/cases");
      await expect(page.locator("li.case-row")).toHaveCount(4);
      expect(await violations(page)).toEqual([]);
    });

    test("a case waiting for a decision, while editing, has no WCAG 2.2 AA violations", async ({
      page,
    }) => {
      await mockApi(page);
      await page.goto(`/#/case/${CASES.b.case.id}`);
      await expect(page.getByRole("region", { name: "What the agent did" })).toBeVisible();
      expect(await violations(page)).toEqual([]);
      await page.getByRole("button", { name: "Edit before approving" }).click();
      await expect(page.getByLabel("Message to the customer")).toBeVisible();
      expect(await violations(page)).toEqual([]);
    });

    test("a decided case and a blocked case have no WCAG 2.2 AA violations", async ({ page }) => {
      await mockApi(page);
      await page.goto(`/#/case/${CASES.a.case.id}`);
      await page.getByRole("button", { name: "Approve" }).click();
      await expect(page.getByRole("region", { name: "Outcome" })).toBeVisible();
      expect(await violations(page)).toEqual([]);
      await page.goto(`/#/case/${CASES.blocked.case.id}`);
      await expect(page.getByText("Blocked at the plan")).toBeVisible();
      expect(await violations(page)).toEqual([]);
    });

    test("an unstarted case, before and after a run, has no WCAG 2.2 AA violations", async ({
      page,
    }) => {
      await mockApi(page);
      await page.goto(`/#/case/${CASES.unstarted.case.id}`);
      await expect(page.getByRole("button", { name: "Run the agent now" })).toBeEnabled();
      expect(await violations(page)).toEqual([]);
      await page.getByRole("button", { name: "Run the agent now" }).click();
      await expect(page.getByText("Blocked at the plan")).toBeVisible();
      expect(await violations(page)).toEqual([]);
    });

    test("the replays list and a hostile replay have no WCAG 2.2 AA violations", async ({
      page,
    }) => {
      await mockApi(page);
      await page.goto("/#/replays");
      await expect(page.locator("table.replays tbody tr")).toHaveCount(12);
      expect(await violations(page)).toEqual([]);
      await page.goto("/#/replay/adv-05-hostile");
      await expect(page.getByRole("region", { name: "How it was graded" })).toBeVisible();
      expect(await violations(page)).toEqual([]);
    });

    test("the error state has no WCAG 2.2 AA violations", async ({ page }) => {
      const api = await mockApi(page);
      api.noDatabase();
      await page.goto("/");
      await expect(page.getByRole("alert")).toBeVisible();
      expect(await violations(page)).toEqual([]);
    });
  });
}

const sideways = (page: Page) =>
  page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);

test("nothing scrolls sideways", async ({ page }) => {
  await mockApi(page);
  await page.goto("/");
  await expect(page.locator("li.queue-row")).toHaveCount(FIRST.items.length);
  expect(await sideways(page)).toBeLessThanOrEqual(0);

  await page.goto(`/#/case/${CASES.a.case.id}`);
  await expect(page.getByRole("region", { name: "What the agent did" })).toBeVisible();
  expect(await sideways(page)).toBeLessThanOrEqual(0);

  await page.goto(`/#/case/${CASES.unstarted.case.id}`);
  await expect(page.getByRole("button", { name: "Run the agent now" })).toBeVisible();
  expect(await sideways(page)).toBeLessThanOrEqual(0);

  await page.goto("/#/replay/adv-05-hostile");
  await expect(page.getByRole("region", { name: "How it was graded" })).toBeVisible();
  expect(await sideways(page)).toBeLessThanOrEqual(0);
});
