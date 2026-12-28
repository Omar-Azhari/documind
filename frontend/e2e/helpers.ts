import path from "node:path";
import { expect, type APIRequestContext, type Page } from "@playwright/test";

export const REPO_ROOT = path.resolve(__dirname, "..", "..");
export const GOLDEN = path.join(REPO_ROOT, "fixtures", "golden");
export const INVALID = path.join(REPO_ROOT, "fixtures", "invalid");
export const WS = "kestrel-ops";

/** Synthetic demo accounts created by `python -m app.cli seed`. */
export const USERS = {
  admin: { email: "ada.admin@documind.test", password: "demo-admin-2026" },
  reviewer: { email: "riley.reviewer@documind.test", password: "demo-review-2026" },
  viewer: { email: "vik.viewer@documind.test", password: "demo-viewer-2026" },
  otherTenant: { email: "noor.admin@documind.test", password: "demo-pinecrest-2026" },
} as const;

export type Role = keyof typeof USERS;

// The API allows 10 sign-ins per minute per IP. A full run signs in more often than that, so the helpers
// wait out the window instead of the tests depending on a relaxed limit.
const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

export async function login(page: Page, role: Role): Promise<void> {
  const u = USERS[role];
  for (let attempt = 0; attempt < 4; attempt++) {
    await page.goto("/login");
    await page.getByLabel("Email").fill(u.email);
    await page.getByLabel("Password").fill(u.password);
    await page.getByRole("button", { name: "Sign in", exact: true }).click();
    const outcome = await Promise.race([
      page.waitForURL(/\/w\/[a-z-]+\/inbox/, { timeout: 20_000 }).then(
        () => "ok",
        () => "timeout",
      ),
      page
        .getByText(/Too many requests/)
        .waitFor({ timeout: 20_000 })
        .then(
          () => "limited",
          () => "timeout",
        ),
    ]);
    if (outcome === "ok") return;
    if (outcome !== "limited") break;
    await sleep(20_000);
  }
  await expect(page).toHaveURL(/\/w\/[a-z-]+\/inbox/);
}

/** Logs an API request context in and returns the CSRF token for unsafe calls. */
export async function apiLogin(request: APIRequestContext, role: Role): Promise<string> {
  const u = USERS[role];
  let res = await request.post("/api/auth/login", {
    data: { email: u.email, password: u.password },
    headers: { Origin: baseOrigin() },
  });
  for (let attempt = 0; res.status() === 429 && attempt < 3; attempt++) {
    const body = (await res.json()) as { error?: { details?: { retry_after?: number } } };
    await sleep(((body.error?.details?.retry_after ?? 20) + 1) * 1000);
    res = await request.post("/api/auth/login", {
      data: { email: u.email, password: u.password },
      headers: { Origin: baseOrigin() },
    });
  }
  expect(res.status(), await res.text()).toBe(200);
  const state = await request.storageState();
  const csrf = state.cookies.find((c) => c.name === "dm_csrf")?.value;
  if (!csrf) throw new Error("no dm_csrf cookie after login");
  return csrf;
}

export function baseOrigin(): string {
  return new URL(process.env.E2E_BASE_URL ?? "http://localhost:3100").origin;
}

type DocRow = { id: string; title: string; status: string };

/** Polls the documents API until no document is queued or processing. */
export async function waitForIdle(request: APIRequestContext, timeoutMs = 90_000): Promise<void> {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    const res = await request.get(`/api/w/${WS}/documents?status=queued&status=processing&page_size=1`);
    const body = (await res.json()) as { total: number };
    if (res.ok() && body.total === 0) return;
    await new Promise((r) => setTimeout(r, 1000));
  }
  throw new Error("documents still processing after timeout");
}

export async function findDoc(request: APIRequestContext, title: string): Promise<DocRow> {
  const res = await request.get(`/api/w/${WS}/documents?q=${encodeURIComponent(title)}&page_size=10`);
  expect(res.ok()).toBeTruthy();
  const body = (await res.json()) as { items: DocRow[] };
  const doc = body.items.find((d) => d.title === title);
  if (!doc) throw new Error(`document ${title} not found`);
  return doc;
}
