import { readFileSync } from "node:fs";
import { expect, test } from "@playwright/test";
import { CASES, mockApi } from "./mock-api";

const recorded = (name: string) =>
  JSON.parse(readFileSync(new URL(`./fixtures/${name}`, import.meta.url), "utf8")) as Record<
    string,
    unknown
  >;

test("the model page shows the live watch, the holdout and the drift study", async ({ page }) => {
  const api = await mockApi(page);
  const drift = recorded("model-drift-handed.json");
  await page.goto("/");

  await page
    .getByRole("navigation", { name: "Sections" })
    .getByRole("link", { name: "Model" })
    .click();

  await expect(page.getByRole("heading", { name: "Model", level: 1 })).toBeVisible();
  const live = page.getByRole("region", { name: "Live drift watch" });
  await expect(live).toContainText(`Observed over predicted${String(drift.ratio)}`);
  await expect(live).toContainText("The rule alarms");
  // The alarm is read against what the study found it worth.
  await expect(live).toContainText("so on its own it does not tell a drifting model");

  const calibration = page.getByRole("region", { name: "Calibration on the holdout" });
  await expect(calibration.getByRole("img")).toBeVisible();
  await calibration.getByText("Show the bins as a table").click();
  await expect(calibration.locator("details tbody tr")).toHaveCount(15);

  const study = page.getByRole("region", { name: "Drift study" });
  await expect(study).toContainText("Retraining lowered the Brier score in 2 of 4 months");
  expect(api.requests).toContain("/api/v1/models/report?moment=handed_to_carrier");

  await page.getByRole("link", { name: "At purchase" }).click();
  await expect(page).toHaveURL(/#\/model\/ordered$/);
  await expect(page.getByRole("link", { name: "At purchase" })).toHaveAttribute(
    "aria-current",
    "page",
  );
  expect(api.requests).toContain("/api/v1/models/drift?moment=ordered");
});

test("the cases list says what the agent cost and how its proposals were received", async ({
  page,
}) => {
  await mockApi(page);
  const metrics = recorded("case-metrics.json");
  await page.goto("/#/cases");

  const panel = page.getByRole("region", { name: "Cost and quality" });
  await expect(panel).toContainText("Approved as proposed33%");
  await expect(panel).toContainText(`0 of ${String(metrics.provider_calls_per_day)}`);
  await expect(panel).toContainText("answered from recordings cost nothing");
});

test("each timeline names the trace it ran under", async ({ page }) => {
  await mockApi(page);
  const steps = CASES.a.steps as { trace_id: string }[];
  await page.goto(`/#/case/${CASES.a.case.id}`);

  const timeline = page.getByRole("region", { name: "What the agent did" });
  await expect(timeline).toContainText(`Trace: ${steps[0]?.trace_id ?? "missing"}`);
  await expect(timeline).toContainText("prompt plan-v1 · from a recording");
});
