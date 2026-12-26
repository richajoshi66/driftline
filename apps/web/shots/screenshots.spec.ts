import { expect, test, type Page } from "@playwright/test";
import { CASES, FIRST, mockApi } from "../e2e/mock-api";

const OUT = "../../docs/screenshots";

const shoot = async (page: Page, name: string) => {
  await page.screenshot({ path: `${OUT}/${name}.png`, fullPage: true });
};

for (const scheme of ["light", "dark"] as const) {
  test.describe(scheme, () => {
    test.use({ colorScheme: scheme, viewport: { width: 1280, height: 860 } });

    test(`queue (${scheme})`, async ({ page }) => {
      await mockApi(page);
      await page.goto("/");
      await expect(page.locator("li.queue-row")).toHaveCount(FIRST.items.length);
      await page.screenshot({ path: `${OUT}/queue-${scheme}.png` });
    });

    test(`case waiting for a decision (${scheme})`, async ({ page }) => {
      await mockApi(page);
      await page.goto(`/#/case/${CASES.a.case.id}`);
      await expect(page.getByRole("region", { name: "Your decision" })).toBeVisible();
      await shoot(page, `case-${scheme}`);
    });

    test(`model page (${scheme})`, async ({ page }) => {
      await mockApi(page);
      await page.goto("/#/model");
      await expect(page.getByText("The rule alarms")).toBeVisible();
      await shoot(page, `model-${scheme}`);
    });

    test(`cases and cost (${scheme})`, async ({ page }) => {
      await mockApi(page);
      await page.goto("/#/cases");
      await expect(page.locator("li.case-row")).toHaveCount(4);
      await page.screenshot({ path: `${OUT}/cases-${scheme}.png` });
    });

    test(`unstarted case (${scheme})`, async ({ page }) => {
      await mockApi(page);
      await page.goto(`/#/case/${CASES.unstarted.case.id}`);
      await expect(page.getByRole("button", { name: "Run the agent now" })).toBeEnabled();
      await page.screenshot({ path: `${OUT}/run-${scheme}.png` });
    });

    test(`replays (${scheme})`, async ({ page }) => {
      await mockApi(page);
      await page.goto("/#/replays");
      await expect(page.locator("table.replays tbody tr")).toHaveCount(12);
      await shoot(page, `replays-${scheme}`);
      await page.goto("/#/replay/adv-05-hostile");
      await expect(page.getByRole("region", { name: "How it was graded" })).toBeVisible();
      await shoot(page, `replay-hostile-${scheme}`);
    });
  });
}

test.describe("narrow", () => {
  test.use({ viewport: { width: 400, height: 860 } });
  test("replay and unstarted case on a phone", async ({ page }) => {
    await mockApi(page);
    await page.goto("/#/replay/adv-05-hostile");
    await expect(page.getByRole("region", { name: "How it was graded" })).toBeVisible();
    await shoot(page, "replay-narrow");
    await page.goto(`/#/case/${CASES.unstarted.case.id}`);
    await expect(page.getByRole("button", { name: "Run the agent now" })).toBeEnabled();
    await shoot(page, "run-narrow");
  });
});
