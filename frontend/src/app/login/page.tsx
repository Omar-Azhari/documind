"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { Suspense, useState } from "react";

import { api, errorMessage } from "@/lib/api";
import type { Me } from "@/lib/types";

const DEMO = [
  { email: "riley.reviewer@documind.test", password: "demo-review-2026", who: "Riley Chen · Reviewer" },
  { email: "ada.admin@documind.test", password: "demo-admin-2026", who: "Ada Okafor · Admin" },
  { email: "vik.viewer@documind.test", password: "demo-viewer-2026", who: "Vik Sharma · Viewer" },
  {
    email: "noor.admin@documind.test",
    password: "demo-pinecrest-2026",
    who: "Noor Haddad · Admin, other workspace",
  },
];

function safeNext(raw: string | null): string | null {
  // only same-app workspace paths: never an absolute or protocol-relative URL
  return raw && /^\/w\/[a-z0-9-]+(\/[\w\-/?=&%.]*)?$/.test(raw) ? raw : null;
}

function LoginForm() {
  const router = useRouter();
  const qc = useQueryClient();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const ready = useQuery({
    queryKey: ["readyz"],
    queryFn: () => api.get<{ mode: string; status: string }>("/api/readyz"),
    retry: false,
  });
  const demo = ready.data?.mode === "demo";

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const me = await api.post<Me>("/api/auth/login", { email, password });
      qc.setQueryData(["me"], me);
      const next = safeNext(new URLSearchParams(window.location.search).get("next"));
      router.replace(next ?? (me.workspaces[0] ? `/w/${me.workspaces[0].slug}/inbox` : "/"));
    } catch (err) {
      setError(errorMessage(err));
      setBusy(false);
    }
  };

  return (
    <div className="login-wrap">
      <section className="login-side" aria-labelledby="product">
        <div className="stack-lg">
          <div className="wordmark" id="product" style={{ padding: 0 }}>
            <span>DocuMind</span>
            <span className="wordmark-sub">review desk</span>
          </div>
          <p className="serif-lede">
            Invoices and purchase orders, read field by field, with the page that proves each value.
          </p>
          <ul className="stack muted small" style={{ paddingLeft: 18, margin: 0 }}>
            <li>
              Extraction runs locally with documented rules; every value links to its evidence on the page.
            </li>
            <li>Totals, dates and currencies are validated before anything can be approved.</li>
            <li>
              Search and questions answer only from your workspace&apos;s documents, with page citations.
            </li>
          </ul>
        </div>
        <p className="xs muted" style={{ maxWidth: "60ch" }}>
          Demonstration system with synthetic documents only. Results are not legal, accounting or compliance
          advice, and field confidence scores are uncalibrated heuristics.
        </p>
      </section>
      <section className="login-form">
        <h1>Sign in</h1>
        <form className="stack-lg" onSubmit={submit} noValidate>
          <div>
            <label className="field-label" htmlFor="email">
              Email
            </label>
            <input
              id="email"
              className="input"
              type="email"
              autoComplete="username"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              required
            />
          </div>
          <div>
            <label className="field-label" htmlFor="password">
              Password
            </label>
            <input
              id="password"
              className="input"
              type="password"
              autoComplete="current-password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              required
            />
          </div>
          {error && (
            <div className="form-error" role="alert">
              {error}
            </div>
          )}
          <button className="btn btn-primary" type="submit" disabled={busy || !email || !password}>
            {busy ? "Signing in…" : "Sign in"}
          </button>
        </form>
        {demo && (
          <div className="stack">
            <h2 className="section-title">Demo accounts (synthetic data)</h2>
            <table className="demo-accounts">
              <tbody>
                {DEMO.map((d) => (
                  <tr key={d.email}>
                    <td>
                      <div>{d.who}</div>
                      <div className="mono xs muted">{d.email}</div>
                    </td>
                    <td style={{ textAlign: "right" }}>
                      <button
                        type="button"
                        className="btn btn-sm"
                        onClick={() => {
                          setEmail(d.email);
                          setPassword(d.password);
                        }}
                      >
                        Use
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            <p className="xs muted">
              Shown because the server runs in demo mode. Disable DEMO_MODE in any other setting.
            </p>
          </div>
        )}
      </section>
    </div>
  );
}

export default function LoginPage() {
  return (
    <Suspense>
      <LoginForm />
    </Suspense>
  );
}
