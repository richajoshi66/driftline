import { expect, test } from "@playwright/test";
import { FIRST, mockApi, RISKY, SECOND } from "./mock-api";

const rows = (page: import("@playwright/test").Page) => page.locator("li.queue-row");

test("the queue shows open shipments, riskiest first, with the clock and both models", async ({
  page,
}) => {
  await mockApi(page);
  await page.goto("/");

  await expect(page.getByRole("heading", { name: "Review queue" })).toBeVisible();
  await expect(rows(page)).toHaveCount(FIRST.items.length);
  await expect(page.getByText(`${FIRST.total.toLocaleString("en")} open shipments`)).toBeVisible();
  await expect(page.getByText("Mon 21 May 2018, 09:36")).toBeVisible();

  const first = FIRST.items[0];
  if (!first?.p_late) throw new Error("the fixture's first order is scored");
  await expect(rows(page).first()).toHaveAttribute("data-order", first.order_id);
  await expect(rows(page).first().locator(".risk-value")).toContainText(
    `${Math.round(first.p_late * 100)}%`,
  );
  await expect(
    rows(page)
      .first()
      .getByRole("list", { name: /factors/ }),
  ).toBeVisible();

  const purchase = page.getByRole("region", { name: "Early scores, at purchase" });
  const handover = page.getByRole("region", { name: "Scores at handover to the carrier" });
  await expect(purchase).toContainText("ordered@2018-05");
  await expect(handover).toContainText("handed_to_carrier@2018-05");
  await expect(purchase.getByText("Failed its holdout test")).toBeVisible();
  await expect(handover.getByText("Passed its holdout test")).toBeVisible();
  await expect(handover).toContainText("45% of late deliveries");
});

test("more of the queue loads a page at a time", async ({ page }) => {
  const api = await mockApi(page);
  await page.goto("/");
  await expect(rows(page)).toHaveCount(FIRST.items.length);

  await page.getByRole("button", { name: "Show 50 more" }).click();

  await expect(rows(page)).toHaveCount(FIRST.items.length + SECOND.items.length);
  const cursors = api.requests.map((r) => new URL(r, "http://api").searchParams.get("cursor"));
  expect(cursors).toContain(FIRST.next_cursor);
});

test("a minimum risk narrows the queue", async ({ page }) => {
  const api = await mockApi(page);
  await page.goto("/");
  await expect(rows(page)).toHaveCount(FIRST.items.length);

  await page.getByLabel("Minimum risk").selectOption({ label: "30% or more" });

  await expect(page.getByText(`${RISKY.total.toLocaleString("en")} open shipments`)).toBeVisible();
  expect(api.requests.some((r) => r.includes("min_risk=0.3"))).toBe(true);
});

test("a change on the stream marks the order and refreshes its score", async ({ page }) => {
  const api = await mockApi(page);
  await page.goto("/");
  const target = FIRST.items[10];
  if (!target) throw new Error("the fixture has more than ten orders");
  const row = page.locator(`li.queue-row[data-order="${target.order_id}"]`);
  await expect(row).toBeVisible();

  api.rescore(target.order_id, 0.999);

  await expect(row.getByText("Updated")).toBeVisible();
  await expect(row.locator(".risk-value")).toContainText("100%");
  await expect(rows(page).first()).toHaveAttribute("data-order", target.order_id);
});

test("when the replay loops, the queue starts again from the top", async ({ page }) => {
  const api = await mockApi(page);
  await page.goto("/");
  await expect(rows(page)).toHaveCount(FIRST.items.length);
  await page.getByRole("button", { name: "Show 50 more" }).click();
  await expect(rows(page)).toHaveCount(FIRST.items.length + SECOND.items.length);

  api.restart();

  await expect(rows(page)).toHaveCount(FIRST.items.length);
});

test("an API without a database says how to fix it", async ({ page }) => {
  const api = await mockApi(page);
  api.noDatabase();
  await page.goto("/");

  await expect(page.getByRole("alert")).toContainText("DRIFTLINE_DATABASE_URL");
  await expect(page.getByText("Offline, retrying")).toBeVisible();
});
