import { expect, test } from "@playwright/test";
import { login, WS } from "./helpers";

test("admin runs the evaluation and inspects a failed case", async ({ page }) => {
  test.setTimeout(300_000);
  await login(page, "admin");
  await page.goto(`/w/${WS}/evaluations`);
  await page.getByTestId("run-eval").click();
  await expect(page.getByText(/Evaluation queued/)).toBeVisible();

  // The worker uploads every corpus file through the real pipeline; this takes a minute or two.
  const summary = page.getByTestId("eval-summary");
  await expect(summary).toBeVisible({ timeout: 240_000 });
  await expect(summary).toContainText("Classification accuracy");
  await expect(summary).toContainText(/\(\d+\/22\)/);
  await expect(page.getByText(/succeeded · user:Ada Okafor/).first()).toBeVisible();

  // Failures only is the default: the noisy scans fail because OCR is not installed here.
  const items = page.getByTestId("eval-items");
  await expect(items).toContainText("ocr unavailable");
  await expect(items).toContainText(/missed|wrong/);
});

test("viewer can read results but cannot start a run", async ({ page }) => {
  await login(page, "viewer");
  await page.goto(`/w/${WS}/evaluations`);
  await expect(page.getByTestId("run-eval")).toBeDisabled();
});
