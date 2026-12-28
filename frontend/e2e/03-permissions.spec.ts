import { expect, test } from "@playwright/test";
import { apiLogin, baseOrigin, findDoc, login, WS } from "./helpers";

test.describe("roles and tenant isolation", () => {
  test("viewer sees read-only states and the API refuses review actions", async ({ page }) => {
    await login(page, "viewer");
    await expect(page.getByText(/Uploading is not available\. Requires the Reviewer role/)).toBeVisible();

    const doc = await findDoc(page.request, "po-kestrel-0377.pdf");
    await page.goto(`/w/${WS}/documents/${doc.id}`);
    await expect(page.getByText(/Read-only: Requires the Reviewer role/)).toBeVisible();
    await expect(page.getByTestId("approve-button")).toBeDisabled();

    await page.goto(`/w/${WS}/exports`);
    await expect(page.getByText("Not available for your role")).toBeVisible();

    // The UI hides the actions, but the server is what enforces them.
    const csrf = await apiLogin(page.request, "viewer");
    const detail = await (await page.request.get(`/api/w/${WS}/documents/${doc.id}`)).json();
    const res = await page.request.post(`/api/w/${WS}/documents/${doc.id}/approve`, {
      data: { expected_revision: detail.revision, accept_remaining: true },
      headers: { "X-CSRF-Token": csrf, Origin: baseOrigin() },
    });
    expect(res.status()).toBe(403);
    expect((await res.json()).error.code).toBe("permission_denied");
  });

  test("unsafe request without CSRF token is refused", async ({ page }) => {
    await login(page, "reviewer");
    const doc = await findDoc(page.request, "po-kestrel-0377.pdf");
    const res = await page.request.post(`/api/w/${WS}/documents/${doc.id}/comments`, {
      data: { body: "no token" },
      headers: { Origin: baseOrigin() },
    });
    expect(res.status()).toBe(403);
    expect((await res.json()).error.code).toBe("csrf_failed");
  });

  test("another tenant cannot see, fetch or retrieve Kestrel documents", async ({ page }) => {
    await login(page, "reviewer");
    const doc = await findDoc(page.request, "po-kestrel-0377.pdf");

    await page.context().clearCookies();
    await login(page, "otherTenant");
    await expect(page).toHaveURL(/\/w\/pinecrest\//);

    await page.goto(`/w/${WS}/documents/${doc.id}`);
    await expect(page.getByRole("heading", { name: "Workspace not found" })).toBeVisible();

    expect((await page.request.get(`/api/w/${WS}/documents/${doc.id}`)).status()).toBe(404);
    expect((await page.request.get(`/api/w/${WS}/documents/${doc.id}/pages/1/image`)).status()).toBe(404);
    // Same document id through the other tenant's own workspace path is not found either.
    expect((await page.request.get(`/api/w/pinecrest/documents/${doc.id}`)).status()).toBe(404);

    const search = await page.request.get(
      `/api/w/pinecrest/search?q=${encodeURIComponent("ergonomic task chair")}`,
    );
    expect(search.ok()).toBeTruthy();
    const hits = (await search.json()) as { results: { document_id: string }[] };
    expect(hits.results.map((r) => r.document_id)).not.toContain(doc.id);
  });
});
