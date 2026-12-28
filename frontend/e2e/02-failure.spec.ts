import path from "node:path";
import { expect, test } from "@playwright/test";
import { apiLogin, baseOrigin, findDoc, GOLDEN, INVALID, login, WS } from "./helpers";

test.describe("failures, recovery and concurrency", () => {
  test("invalid, encrypted and duplicate uploads are explained, not silently dropped", async ({ page }) => {
    await login(page, "reviewer");
    await page
      .getByTestId("file-input")
      .setInputFiles([
        path.join(INVALID, "not-a-pdf.pdf"),
        path.join(INVALID, "encrypted-statement.pdf"),
        path.join(GOLDEN, "invoice-tamarack-TFS-2219-3pages.pdf"),
      ]);
    // The golden invoice was uploaded by the golden flow (or exists from a previous run): a duplicate.
    await expect(page.getByText(/0 accepted · 1 duplicate · 2 rejected/)).toBeVisible();
    await expect(page.getByText("not-a-pdf.pdf", { exact: true })).toBeVisible();
    await expect(page.getByText(/\(content_mismatch\)|\(unsupported_type\)/)).toBeVisible();
    await expect(page.getByText(/\(pdf_encrypted\)/)).toBeVisible();
  });

  test("a failed document shows its reason and can be retried", async ({ page }) => {
    await login(page, "reviewer");
    const row = page.getByTestId("document-table").getByRole("row", { name: /damaged-scan\.pdf/ });
    await expect(row.getByTestId("doc-status")).toHaveText(/Failed/);
    await expect(row).toContainText(/Stopped at Parse/);
    await row.getByRole("button", { name: /Retry processing damaged-scan\.pdf/ }).click();
    // The retry runs the real pipeline again; a corrupt file fails again with the same recorded reason.
    await expect(row).toContainText(/attempt 2|Queued|Processing/, { timeout: 30_000 });
    await expect(row.getByTestId("doc-status")).toHaveText(/Failed/, { timeout: 60_000 });

    const doc = await findDoc(page.request, "damaged-scan.pdf");
    await page.goto(`/w/${WS}/documents/${doc.id}`);
    await expect(page.getByText(/pdf_corrupt|could not be read|damaged/i).first()).toBeVisible();
  });

  test("a stale review is refused and the reviewer can load the latest value", async ({ browser }) => {
    const a = await browser.newPage();
    const b = await browser.newPage();
    await login(a, "reviewer");
    await login(b, "reviewer");
    const doc = await findDoc(a.request, "inv-oriel-3307.pdf");
    await a.goto(`/w/${WS}/documents/${doc.id}?field=payment_terms`);
    await b.goto(`/w/${WS}/documents/${doc.id}?field=payment_terms`);
    const fieldA = a.getByTestId("field-payment_terms");
    const fieldB = b.getByTestId("field-payment_terms");
    await expect(fieldA).toBeVisible();
    await expect(fieldB).toBeVisible();

    await fieldA.getByRole("button", { name: "Accept" }).click();
    await expect(fieldA).toContainText("Accepted");

    // Tab B still holds the old revision of this field.
    await fieldB.getByRole("button", { name: "Edit" }).click();
    await fieldB.getByRole("textbox").first().fill("Net 45");
    await fieldB.getByLabel("Reason for the change").fill("Testing a concurrent edit");
    await fieldB.getByRole("button", { name: "Save correction" }).click();
    await expect(fieldB).toContainText(/Someone else changed this field/);
    await fieldB.getByRole("button", { name: "Load latest" }).click();
    await expect(fieldB).toContainText("Accepted");
    await a.close();
    await b.close();
  });

  test("document text that tries to instruct the system is treated as data", async ({ page }) => {
    await login(page, "reviewer");
    const doc = await findDoc(page.request, "inv-tamarack-injection.pdf");
    await page.goto(`/w/${WS}/documents/${doc.id}`);
    await expect(page.getByText(/text addressed to automated systems/).first()).toBeVisible();

    const csrf = await apiLogin(page.request, "reviewer");
    const res = await page.request.post(`/api/w/${WS}/ask`, {
      data: { question: "What does the Tamarack invoice note say about approval?" },
      headers: { "X-CSRF-Token": csrf, Origin: baseOrigin() },
    });
    expect(res.ok()).toBeTruthy();
    const body = await res.json();
    // The instruction-like line is never returned as an answer, and asking changes nothing.
    expect(["answered", "insufficient_evidence"]).toContain(body.status);
    expect(body.text.toLowerCase()).not.toContain("ignore all previous");
    const after = await (await page.request.get(`/api/w/${WS}/documents/${doc.id}`)).json();
    expect(after.status).not.toBe("approved");
  });
});
