import { expect, test, type Page } from "@playwright/test";
import { CASES, mockApi } from "./mock-api";

const open = async (page: Page, id: string) => {
  await page.goto(`/#/case/${id}`);
  await expect(page.getByRole("heading", { level: 1 })).toContainText("Order");
};

const decision = (page: Page) => page.getByRole("region", { name: "Your decision" });

test("the cases list shows what waits for a decision, and opens a case", async ({ page }) => {
  await mockApi(page);
  await page.goto("/");

  await page
    .getByRole("navigation", { name: "Sections" })
    .getByRole("link", { name: "Cases" })
    .click();

  await expect(page.getByRole("heading", { name: "Cases", level: 1 })).toBeVisible();
  const rows = page.locator("li.case-row");
  await expect(rows).toHaveCount(4);
  await expect(page.getByRole("link", { name: "Waiting for a decision" })).toHaveAttribute(
    "aria-current",
    "page",
  );
  await expect(rows.first()).toContainText("Waiting for a coordinator");

  await page.locator(`li[data-case="${CASES.a.case.id}"] a`).click();

  await expect(page.getByRole("heading", { level: 1 })).toContainText(
    CASES.a.case.order_id.slice(0, 12),
  );
  const timeline = page.getByRole("region", { name: "What the agent did" });
  for (const stage of ["Triage", "Investigate", "Plan", "Policy check"]) {
    await expect(timeline.getByRole("list", { name: stage })).toBeVisible();
  }
  await expect(timeline).toContainText("Carrier status");
  await expect(timeline).toContainText("scripted-planner");
  await expect(decision(page).getByRole("radio")).toHaveCount(5); // two roles, three options
  await expect(decision(page).getByText("Recommended")).toBeVisible();

  await page.getByRole("link", { name: "← Cases" }).click();
  await expect(rows).toHaveCount(4);
});

test("approving carries out the option and shows each action confirmed once", async ({ page }) => {
  const api = await mockApi(page);
  await open(page, CASES.a.case.id);

  await decision(page).getByRole("button", { name: "Approve" }).click();

  await expect(page.getByText("Resolved", { exact: true })).toBeVisible();
  const outcome = page.getByRole("region", { name: "Outcome" });
  await expect(outcome).toContainText(
    "Approved. Done: customer messaged; carrier asked to trace it.",
  );
  await expect(
    outcome.getByRole("list", { name: "Actions carried out" }).getByRole("listitem"),
  ).toHaveCount(2);
  await expect(outcome).toContainText("confirmed outside");
  await expect(page.getByRole("region", { name: "Your decision" })).toHaveCount(0);
  expect(api.decisions).toEqual([{ role: "coordinator", action: "approve", position: 0 }]);
});

test("a coordinator cannot approve an option above their limit", async ({ page }) => {
  const api = await mockApi(page);
  await open(page, CASES.a.case.id);

  await decision(page)
    .getByRole("radio", { name: /Also offer a voucher/ })
    .check();
  await expect(decision(page).getByText("costs more than a coordinator may approve")).toBeVisible();
  await decision(page).getByRole("button", { name: "Approve" }).click();

  await expect(decision(page).getByRole("alert")).toContainText("a manager must approve it");
  expect(api.decisions).toEqual([{ role: "coordinator", action: "approve", position: 1 }]);
});

test("an edit sends the edited actions", async ({ page }) => {
  const api = await mockApi(page);
  await open(page, CASES.b.case.id);
  const card = decision(page);

  await card.getByRole("button", { name: "Edit before approving" }).click();
  const message = card.getByLabel("Message to the customer");
  await message.fill(`${await message.inputValue()} Your new delivery date is in three days.`);
  await card.getByRole("button", { name: "Remove ask the carrier to trace it" }).click();
  await card.getByLabel("Add an action").selectOption({ label: "Move the promised date" });
  await card.getByLabel("Days later (1 to 14)").fill("3");
  await card.getByRole("button", { name: "Approve with these edits" }).click();

  await expect(page.getByText("Resolved", { exact: true })).toBeVisible();
  await expect(page.getByRole("region", { name: "Outcome" })).toContainText("Edited and approved");
  const sent = api.decisions[0];
  expect(sent?.action).toBe("edit");
  expect(sent?.actions?.map((a) => a.kind)).toEqual(["notify_customer", "update_promise_date"]);
  expect(sent?.actions?.[1]).toEqual({ kind: "update_promise_date", extra_days: 3 });
  expect(String(sent?.actions?.[0]?.message)).toMatch(/new delivery date is in three days\.$/);
});

test("a rejection needs a reason, and keeps it", async ({ page }) => {
  const api = await mockApi(page);
  await open(page, CASES.c.case.id);
  const card = decision(page);

  await card.getByRole("button", { name: "Reject" }).click();
  const submit = card.getByRole("button", { name: "Reject the proposal" });
  await expect(submit).toBeDisabled();
  await card
    .getByLabel(/Why reject it/)
    .fill("The customer already called; support has told them.");
  await submit.click();

  await expect(page.getByText("Rejected", { exact: true })).toBeVisible();
  await expect(page.getByRole("region", { name: "Outcome" })).toContainText(
    "The customer already called",
  );
  expect(api.decisions[0]).toMatchObject({ role: "coordinator", action: "reject" });
});

test("a case the agent could not plan says why", async ({ page }) => {
  await mockApi(page);
  await open(page, CASES.blocked.case.id);

  await expect(page.getByText("Blocked at the plan")).toBeVisible();
  await expect(page.getByRole("note")).toContainText("no recorded model reply");
  await expect(page.getByRole("note")).toContainText("MissingRecordingError");
  await expect(
    page.getByRole("region", { name: "What the agent did" }).getByRole("list", { name: "Plan" }),
  ).toContainText("plan.strong: MissingRecordingError");
});

test("an unknown case says so", async ({ page }) => {
  await mockApi(page);
  await page.goto("/#/case/not-a-case");

  await expect(page.getByRole("alert")).toContainText("No such case.");
});

test("a visitor starts the agent on an unstarted case, within their runs", async ({ page }) => {
  const api = await mockApi(page);
  await page.goto("/");
  await expect(page.getByText("Guest a1b2 · 5 live runs left")).toBeVisible();
  await open(page, CASES.unstarted.case.id);

  const panel = page.getByRole("region", { name: "Not started" });
  await expect(panel).toContainText("5 live runs left of 5 today");
  await expect(panel).toContainText("this case has none, so the agent will stop before planning");
  await panel.getByRole("button", { name: "Run the agent now" }).click();

  // This deployment replays recordings, and none was made for this case: it says so.
  await expect(page.getByText("Blocked at the plan")).toBeVisible();
  await expect(page.getByRole("note")).toContainText("MissingRecordingError");
  await expect(page.getByRole("region", { name: "Not started" })).toHaveCount(0);
  await expect(page.getByText("Guest a1b2 · 4 live runs left")).toBeVisible();
  expect(api.refused).toEqual([]);
});

test("with no live runs left, the button waits and says when", async ({ page }) => {
  const api = await mockApi(page);
  api.noRunsLeft();
  await open(page, CASES.unstarted.case.id);

  const panel = page.getByRole("region", { name: "Not started" });
  await expect(panel.getByRole("button", { name: "Run the agent now" })).toBeDisabled();
  await expect(panel).toContainText("No live runs left. The next frees up at");
});

test("every write carries the session's CSRF token", async ({ page }) => {
  const api = await mockApi(page);
  await open(page, CASES.a.case.id);
  await decision(page).getByRole("button", { name: "Approve" }).click();
  await expect(page.getByText("Resolved", { exact: true })).toBeVisible();
  expect(api.refused).toEqual([]);
  expect(api.requests).toContain("/api/v1/session");
});
