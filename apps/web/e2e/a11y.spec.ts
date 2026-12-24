import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
import { FIRST, mockApi } from "./mock-api";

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

    test("the error state has no WCAG 2.2 AA violations", async ({ page }) => {
      const api = await mockApi(page);
      api.noDatabase();
      await page.goto("/");
      await expect(page.getByRole("alert")).toBeVisible();
      expect(await violations(page)).toEqual([]);
    });
  });
}

test("nothing scrolls sideways", async ({ page }) => {
  await mockApi(page);
  await page.goto("/");
  await expect(page.locator("li.queue-row")).toHaveCount(FIRST.items.length);
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow).toBeLessThanOrEqual(0);
});
