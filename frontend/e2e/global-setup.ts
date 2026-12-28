import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { request, type FullConfig } from "@playwright/test";
import { apiLogin, REPO_ROOT, waitForIdle } from "./helpers";

/**
 * Resets the demo database to the seed state and waits for the worker to finish processing it.
 * Set E2E_SKIP_RESET=1 to keep existing data, or E2E_RESET_CMD to run the reset another way
 * (for example `docker compose exec -T api python -m app.cli reset --yes`).
 */
export default async function globalSetup(config: FullConfig): Promise<void> {
  const baseURL = config.projects[0]?.use.baseURL ?? "http://localhost:3100";
  if (!process.env.E2E_SKIP_RESET) {
    if (process.env.E2E_RESET_CMD) {
      execFileSync(process.env.E2E_RESET_CMD, { shell: true, stdio: "inherit", cwd: REPO_ROOT });
    } else {
      const venv = path.join(REPO_ROOT, ".venv");
      const python =
        process.env.DOCUMIND_PYTHON ??
        [path.join(venv, "Scripts", "python.exe"), path.join(venv, "bin", "python")].find((p) =>
          fs.existsSync(p),
        ) ??
        "python";
      execFileSync(python, ["-m", "app.cli", "reset", "--yes"], {
        cwd: path.join(REPO_ROOT, "backend"),
        stdio: "inherit",
      });
    }
  }
  const ctx = await request.newContext({ baseURL });
  await apiLogin(ctx, "reviewer");
  await waitForIdle(ctx, 120_000);
  await ctx.dispose();
}
