import path from "node:path";
import { expect, test, type Page } from "@playwright/test";
import { findDoc, login, REPO_ROOT, WS } from "./helpers";

/** Real screenshots of the running app for the README and design review (docs/screenshots). */
const OUT = path.join(REPO_ROOT, "docs", "screenshots");
const SIZES = [
  { w: 1440, h: 900 },
  { w: 1280, h: 800 },
  { w: 1024, h: 768 },
  { w: 390, h: 844 },
];

async function shot(page: Page, name: string, w: number, h: number): Promise<void> {
  await page.waitForLoadState("networkidle");
  await page.screenshot({ path: path.join(OUT, `${name}-${w}x${h}.png`) });
}

for (const { w, h } of SIZES) {
  test(`screens at ${w}x${h}`, async ({ page }) => {
    await page.setViewportSize({ width: w, height: h });
    await page.goto("/login");
    await expect(page.getByRole("heading", { name: "Sign in" })).toBeVisible();
    await shot(page, "login", w, h);

    await login(page, "reviewer");
    await expect(page.getByTestId("document-table")).toBeVisible();
    await shot(page, "inbox", w, h);

    const doc = await findDoc(page.request, "inv-halden-0157-mismatch.pdf");
    await page.goto(`/w/${WS}/documents/${doc.id}?field=total`);
    // A field deep link opens the evidence page; on phones the Document tab is shown first.
    await expect(page.getByTestId("evidence-box").first()).toBeVisible();
    await shot(page, "workstation", w, h);

    await page.goto(
      `/w/${WS}/search?q=${encodeURIComponent("How many ergonomic task chairs were ordered?")}&mode=ask`,
    );
    await page.getByRole("button", { name: "Ask", exact: true }).click();
    await expect(page.getByTestId("answer")).toBeVisible();
    await shot(page, "ask", w, h);

    if (w === 1440 || w === 390) {
      await page.goto(`/w/${WS}/search?q=${encodeURIComponent("ergonomic task chair")}&mode=search`);
      await expect(page.getByTestId("search-results")).toBeVisible();
      await shot(page, "search", w, h);

      await page.goto(`/w/${WS}/review`);
      await expect(page.getByTestId("document-table")).toBeVisible();
      await shot(page, "review-queue", w, h);

      await page.goto(`/w/${WS}/templates`);
      await expect(page.getByRole("heading", { name: "Supplier invoice" })).toBeVisible();
      await shot(page, "templates", w, h);

      await page.goto(`/w/${WS}/evaluations`);
      await expect(page.getByTestId("eval-summary")).toBeVisible();
      await shot(page, "evaluations", w, h);

      await page.goto(`/w/${WS}/exports`);
      await expect(page.getByTestId("export-included")).toBeVisible();
      await shot(page, "exports", w, h);

      await page.goto(`/w/${WS}/settings`);
      await expect(page.getByRole("heading", { name: "Processing", exact: true })).toBeVisible();
      await shot(page, "settings", w, h);
    }
  });
}
