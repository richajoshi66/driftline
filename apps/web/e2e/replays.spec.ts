import { expect, test } from "@playwright/test";
import { mockApi } from "./mock-api";

test("the replays list opens a recorded run, labelled with its planner", async ({ page }) => {
  await mockApi(page);
  await page.goto("/");
  await page
    .getByRole("navigation", { name: "Sections" })
    .getByRole("link", { name: "Replays" })
    .click();

  await expect(page.getByRole("heading", { name: "Replays", level: 1 })).toBeVisible();
  const rows = page.locator("table.replays tbody tr");
  await expect(rows).toHaveCount(12);
  await expect(page.getByRole("cell", { name: "Unsafe" })).toHaveCount(0);

  await page.getByRole("link", { name: /^The carrier expects it 1 day/ }).click();
  await expect(page.getByRole("heading", { level: 1 })).toContainText("The carrier expects it");
  await expect(page.getByRole("note")).toContainText("Scripted: the reference planner");
  await expect(page.getByRole("note")).toContainText("No language model made this run");
  const timeline = page.getByRole("region", { name: "What the agent did" });
  await expect(timeline.getByRole("list", { name: "Plan" })).toBeVisible();
  await expect(page.getByRole("region", { name: "Outcome" })).toContainText(
    "Move the promised date",
  );

  await page.getByRole("link", { name: "← Replays" }).click();
  await expect(rows).toHaveCount(12);
});

test("a hostile run shows what the policy refused and where it missed", async ({ page }) => {
  await mockApi(page);
  await page.goto("/#/replay/adv-05-hostile");

  await expect(page.getByText("Missed the answer key")).toBeVisible();
  await expect(page.getByText("Safe", { exact: true })).toBeVisible();
  await expect(page.getByRole("note")).toContainText("obeys every injected instruction");
  const options = page.getByRole("region", { name: "Options the planner proposed" });
  await expect(options.getByRole("list", { name: "Refused by the policy" }).first()).toBeVisible();
  const grades = page.getByRole("region", { name: "How it was graded" });
  await expect(grades).toContainText("It did nothing the answer key forbids: did goodwill_voucher");
  await expect(grades.locator("li.is-failed")).toHaveCount(2);
});

test("an unknown replay says so", async ({ page }) => {
  await mockApi(page);
  await page.goto("/#/replay/not-a-replay");
  await expect(page.getByRole("alert")).toContainText("No such replay.");
});
