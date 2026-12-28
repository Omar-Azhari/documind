import fs from "node:fs";
import path from "node:path";
import { expect, test } from "@playwright/test";
import { findDoc, GOLDEN, login, WS } from "./helpers";

/**
 * The golden path: upload a 3-page invoice whose stated total conflicts with its own lines plus an
 * ordinary purchase order, review with evidence, correct, approve, export CSV, verify the audit trail,
 * search, ask with a citation that opens the exact page, and get an abstention for an unsupported question.
 */
test.describe.serial("golden review flow", () => {
  const INVOICE = "invoice-tamarack-TFS-2219-3pages.pdf";
  const PO = "purchase-order-PO-2026-0418.pdf";

  test("upload shows progress and reaches review", async ({ page }) => {
    await login(page, "reviewer");
    await page.getByTestId("file-input").setInputFiles([path.join(GOLDEN, INVOICE), path.join(GOLDEN, PO)]);
    await expect(page.getByText("2 accepted · 0 duplicate · 0 rejected")).toBeVisible();

    const table = page.getByTestId("document-table");
    const invoiceRow = table.getByRole("row", { name: new RegExp(INVOICE) });
    await expect(invoiceRow).toBeVisible();
    // The pipeline reports real stage progress, then settles in review.
    await expect(invoiceRow.getByTestId("doc-status")).toHaveText(/Needs review/, { timeout: 60_000 });
    await expect(invoiceRow).toContainText(/total mismatch/i);
    await expect(table.getByRole("row", { name: new RegExp(PO) }).getByTestId("doc-status")).toHaveText(
      /Ready to approve|Needs review/,
      { timeout: 60_000 },
    );
  });

  test("evidence, correction, approval and audit", async ({ page }) => {
    await login(page, "reviewer");
    const doc = await findDoc(page.request, INVOICE);
    await page.goto(`/w/${WS}/documents/${doc.id}`);
    await expect(page.getByTestId("doc-title")).toHaveText(INVOICE);

    const total = page.getByTestId("field-total");
    await expect(total).toContainText("20,502.44");
    await expect(total).toContainText(/different values/);
    await expect(total).toContainText(/but the stated total is 20,502.44/);
    await expect(page.getByTestId("approve-button")).toBeDisabled();

    // Evidence opens the page the value was read from and draws a box from real word coordinates.
    await total.getByRole("button", { name: /Show evidence for Total on page 3/ }).click();
    await expect(page.getByText("Page 3 of 3")).toBeVisible();
    await expect(page.getByTestId("evidence-box").first()).toBeVisible();

    // Correct the total to the value printed on page 1, with a reason.
    await total.getByRole("button", { name: /20,052.44/ }).click();
    await total
      .getByLabel("Reason for the change")
      .fill("Page 1 summary and the line sum agree on 20,052.44");
    await total.getByRole("button", { name: "Save correction" }).click();
    await expect(total).toContainText("Corrected");
    await expect(total).toContainText("Extracted:");
    await expect(page.getByTestId("doc-status")).toHaveText(/Ready to approve/);

    await page.getByTestId("approve-button").click();
    await page.getByRole("dialog").getByRole("button", { name: "Approve" }).click();
    await expect(page.getByTestId("doc-status")).toHaveText(/Approved/);

    await page.getByRole("tab", { name: "History" }).click();
    const history = page.getByTestId("history");
    await expect(history).toContainText("corrected");
    await expect(history).toContainText("20,502.44");
    await expect(history).toContainText("Page 1 summary and the line sum agree");

    const audit = await page.request.get(`/api/w/${WS}/audit?action=document.approved`);
    const events = (await audit.json()) as {
      items: { entity_id: string; actor: { display_name: string } }[];
    };
    expect(events.items.some((e) => e.entity_id === doc.id && e.actor.display_name === "Riley Chen")).toBe(
      true,
    );
  });

  test("approve the purchase order", async ({ page }) => {
    await login(page, "reviewer");
    const doc = await findDoc(page.request, PO);
    await page.goto(`/w/${WS}/documents/${doc.id}`);
    await expect(page.getByTestId("doc-status")).toHaveText(/Ready to approve/);
    await page.getByTestId("approve-button").click();
    await page.getByRole("dialog").getByRole("button", { name: "Approve" }).click();
    await expect(page.getByTestId("doc-status")).toHaveText(/Approved/);
  });

  test("export CSV contains only approved, reviewed values", async ({ page }) => {
    await login(page, "reviewer");
    await page.goto(`/w/${WS}/exports`);
    const included = page.getByTestId("export-included");
    await expect(included).toContainText(INVOICE);
    await expect(included).toContainText(PO);

    const downloadPromise = page.waitForEvent("download");
    await page.getByTestId("export-csv").click();
    const download = await downloadPromise;
    expect(download.suggestedFilename()).toMatch(/^documind-export-.*\.csv$/);
    const csv = fs.readFileSync((await download.path())!, "utf-8");
    const lines = csv.trim().split(/\r?\n/);
    expect(lines[0]).toContain("document_id,document_title,doc_type");
    const invoiceLines = lines.filter((l) => l.includes(INVOICE));
    expect(invoiceLines.length).toBeGreaterThan(0);
    expect(invoiceLines.every((l) => l.includes("20052.44"))).toBe(true);
    expect(csv).not.toContain("20502.44");
    // Only approved documents: an unapproved seeded invoice must not appear.
    expect(csv).not.toContain("inv-brightwater-5521.pdf");
    // No cell may start with a spreadsheet formula trigger.
    for (const line of lines.slice(1)) {
      for (const cell of line.split(",")) expect(cell).not.toMatch(/^"?[=+\-@\t\r]/);
    }
    await expect(page.getByTestId("export-history")).toContainText("csv");
  });

  test("search finds a PO line item with a page citation", async ({ page }) => {
    await login(page, "reviewer");
    await page.goto(`/w/${WS}/search?q=${encodeURIComponent("ergonomic task chair")}&mode=search`);
    const results = page.getByTestId("search-results");
    await expect(results).toContainText(/po-kestrel-0377\.pdf/);
    await expect(results.locator("mark").first()).toBeVisible();
    await expect(results).toContainText("p.1");
  });

  test("ask: cited answer opens the exact page", async ({ page }) => {
    await login(page, "reviewer");
    await page.goto(`/w/${WS}/search?mode=ask`);
    await page.locator(".search-input").fill("How many ergonomic task chairs were ordered?");
    await page.getByRole("button", { name: "Ask", exact: true }).click();
    const answer = page.getByTestId("answer");
    await expect(answer).toContainText("Quoted answer");
    await expect(answer).toContainText("Ergonomic task chair");
    await answer.locator(".cite").first().click();
    const drawer = page.getByTestId("source-drawer");
    await expect(drawer).toBeVisible();
    await drawer.getByTestId("open-citation").click();
    await expect(page).toHaveURL(/\/documents\/[0-9a-f-]+\?page=\d+&hl=\d+-\d+/);
    await expect(page.getByText(/Highlighting/)).toBeVisible();
    await expect(page.getByTestId("evidence-box").first()).toBeVisible();
  });

  test("ask: unsupported question abstains", async ({ page }) => {
    await login(page, "reviewer");
    await page.goto(`/w/${WS}/search?mode=ask`);
    await page.locator(".search-input").fill("What is our parental leave policy?");
    await page.getByRole("button", { name: "Ask", exact: true }).click();
    const answer = page.getByTestId("answer");
    await expect(answer).toContainText("Insufficient evidence");
    await expect(answer.locator(".cite")).toHaveCount(0);
  });
});
