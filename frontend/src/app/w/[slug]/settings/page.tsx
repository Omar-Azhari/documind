"use client";

import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, Minus } from "lucide-react";
import { useState } from "react";

import { PageHead } from "@/components/AppShell";
import { ConfirmDialog } from "@/components/Dialog";
import { Empty, ErrorState, PermissionBlocked, Skeleton } from "@/components/States";
import { useToast } from "@/components/Toast";
import { api, errorMessage, qs } from "@/lib/api";
import { formatDateTime } from "@/lib/format";
import type { AuditItem, IntegrationsOut, Member, Role, SettingsOut } from "@/lib/types";
import { roleLabel, useWorkspace } from "@/lib/workspace";

type Section = "workspace" | "members" | "permissions" | "integrations" | "audit";

function WorkspaceSection({ s }: { s: SettingsOut }) {
  const ws = useWorkspace();
  const qc = useQueryClient();
  const { notify } = useToast();
  const canEdit = ws.can("settings.edit");
  const [form, setForm] = useState(s.preferences);
  const [purge, setPurge] = useState<{ documents: number; titles: string[]; cutoff: string } | null>(null);
  const save = useMutation({
    mutationFn: () => api.patch(`${ws.base}/settings`, form),
    onSuccess: () => {
      notify("Settings saved. Recorded in the audit log.");
      qc.invalidateQueries({ queryKey: ["settings", ws.slug] });
    },
    onError: (e) => notify(errorMessage(e), "error"),
  });
  const dry = useMutation({
    mutationFn: () =>
      api.post<{ documents: number; titles: string[]; cutoff: string }>(
        `${ws.base}/retention/purge?dry_run=true`,
      ),
    onSuccess: setPurge,
    onError: (e) => notify(errorMessage(e), "error"),
  });
  const apply = useMutation({
    mutationFn: () => api.post<{ documents: number }>(`${ws.base}/retention/purge?dry_run=false`),
    onSuccess: (r) => {
      setPurge(null);
      notify(`Deleted ${r.documents} document${r.documents === 1 ? "" : "s"} past retention.`);
      qc.invalidateQueries();
    },
  });
  const dirty = JSON.stringify(form) !== JSON.stringify(s.preferences);
  const p = s.providers;

  return (
    <div className="grid-2">
      <section className="panel">
        <div className="panel-head">
          <h2>Workspace preferences</h2>
        </div>
        <form
          className="panel-body stack-lg"
          onSubmit={(e) => {
            e.preventDefault();
            save.mutate();
          }}
        >
          <fieldset className="stack" disabled={!canEdit} style={{ border: 0, padding: 0, margin: 0 }}>
            <div>
              <label className="field-label" htmlFor="date-order">
                Numeric date order
              </label>
              <select
                id="date-order"
                className="select"
                value={form.date_order}
                onChange={(e) => setForm({ ...form, date_order: e.target.value as "DMY" | "MDY" })}
              >
                <option value="DMY">Day first (03/04/2026 = 3 April)</option>
                <option value="MDY">Month first (03/04/2026 = 4 March)</option>
              </select>
              <p className="hint">
                Used only when a date is ambiguous and the template does not fix the order. Ambiguous dates
                are always flagged.
              </p>
            </div>
            <div>
              <label className="field-label" htmlFor="threshold">
                Low-score threshold
              </label>
              <input
                id="threshold"
                className="input"
                type="number"
                min={0.1}
                max={0.95}
                step={0.05}
                value={form.low_confidence_threshold}
                onChange={(e) => setForm({ ...form, low_confidence_threshold: Number(e.target.value) })}
              />
              <p className="hint">
                Fields scoring below this heuristic value are marked for a closer look. Not a probability.
              </p>
            </div>
            <div>
              <label className="field-label" htmlFor="retention">
                Retention (days)
              </label>
              <input
                id="retention"
                className="input"
                type="number"
                min={7}
                max={3650}
                value={form.retention_days}
                onChange={(e) => setForm({ ...form, retention_days: Number(e.target.value) })}
              />
            </div>
          </fieldset>
          {canEdit ? (
            <button
              className="btn btn-primary"
              style={{ alignSelf: "flex-start" }}
              disabled={!dirty || save.isPending}
            >
              Save changes
            </button>
          ) : (
            <p className="hint">{ws.why("settings.edit")}</p>
          )}
        </form>
      </section>
      <div className="stack-lg">
        <section className="panel">
          <div className="panel-head">
            <h2>Processing</h2>
          </div>
          <div className="panel-body">
            <dl className="kv">
              <dt>Extraction</dt>
              <dd>{p.extraction.label}</dd>
              <dt>Embeddings</dt>
              <dd>{p.embeddings.label}</dd>
              <dt>OCR</dt>
              <dd>
                {p.ocr.available
                  ? `${p.ocr.engine} available`
                  : "Not installed: image-only pages are flagged, not read"}
              </dd>
              <dt>Storage</dt>
              <dd>{p.storage}</dd>
              <dt>Queue</dt>
              <dd>{p.queue}</dd>
              <dt>Workers</dt>
              <dd>
                {s.workers.length
                  ? s.workers
                      .map((w) => `${w.worker_id.slice(0, 18)} (${w.status}, ${w.last_seen_seconds}s ago)`)
                      .join(", ")
                  : "No worker heartbeat in the last minute"}
              </dd>
              <dt>Upload limits</dt>
              <dd>
                {s.limits.upload_max_files} files × {s.limits.upload_max_mb} MB, {s.limits.pdf_max_pages}{" "}
                pages, {s.limits.parse_timeout_seconds}s parse timeout
              </dd>
            </dl>
          </div>
        </section>
        <section className="panel">
          <div className="panel-head">
            <h2>Retention</h2>
          </div>
          <div className="panel-body stack">
            <p className="small">
              Documents older than {s.retention.days} days can be purged with their files, pages and index
              entries. {s.retention.documents_past_retention} document
              {s.retention.documents_past_retention === 1 ? " is" : "s are"} past retention now. Purging is
              manual: run a preview first.
            </p>
            <button
              className="btn"
              style={{ alignSelf: "flex-start" }}
              onClick={() => dry.mutate()}
              disabled={!ws.can("retention.purge") || dry.isPending}
              title={ws.can("retention.purge") ? undefined : ws.why("retention.purge")}
            >
              Preview purge
            </button>
          </div>
        </section>
      </div>
      <ConfirmDialog
        open={purge !== null}
        onClose={() => setPurge(null)}
        onConfirm={() => (purge?.documents ? apply.mutate() : setPurge(null))}
        title={
          purge?.documents
            ? `Delete ${purge.documents} document${purge.documents > 1 ? "s" : ""}?`
            : "Nothing to purge"
        }
        body={
          purge?.documents ? (
            <div className="stack">
              <p>
                These were uploaded before {formatDateTime(purge.cutoff)}. Files, pages, extracted values and
                index entries are deleted. This cannot be undone.
              </p>
              <ul className="small">
                {purge.titles.map((t) => (
                  <li key={t}>{t}</li>
                ))}
              </ul>
            </div>
          ) : (
            <p>No document is older than the retention period.</p>
          )
        }
        confirmLabel={purge?.documents ? "Delete permanently" : "Close"}
        destructive={!!purge?.documents}
        typeToConfirm={purge?.documents ? "purge" : undefined}
        busy={apply.isPending}
        error={apply.error ? errorMessage(apply.error) : null}
      />
    </div>
  );
}

function MembersSection() {
  const ws = useWorkspace();
  const qc = useQueryClient();
  const { notify } = useToast();
  const q = useQuery({
    queryKey: ["members", ws.slug],
    queryFn: () => api.get<Member[]>(`${ws.base}/members`),
  });
  const canManage = ws.can("members.manage");
  const change = useMutation({
    mutationFn: ({ id, role }: { id: string; role: Role }) => api.patch(`${ws.base}/members/${id}`, { role }),
    onSuccess: () => {
      notify("Role updated.");
      qc.invalidateQueries({ queryKey: ["members", ws.slug] });
    },
    onError: (e) => notify(errorMessage(e), "error"),
  });
  if (q.isPending) return <Skeleton rows={4} />;
  if (q.error) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  return (
    <section className="panel">
      <div className="panel-head">
        <h2>Members</h2>
        <span className="xs muted">
          {canManage
            ? "Admins can change roles. The last admin cannot be demoted."
            : "Emails are visible to admins only."}
        </span>
      </div>
      <div className="table-wrap">
        <table className="table">
          <caption className="sr-only">Workspace members</caption>
          <thead>
            <tr>
              <th>Name</th>
              <th>Email</th>
              <th>Role</th>
              <th>Joined</th>
            </tr>
          </thead>
          <tbody>
            {q.data.map((m) => (
              <tr key={m.user_id}>
                <td>
                  {m.display_name}
                  {m.user_id === ws.me.id && <span className="xs muted"> (you)</span>}
                </td>
                <td className="mono xs">{m.email || <span className="muted">hidden</span>}</td>
                <td>
                  {canManage ? (
                    <>
                      <label htmlFor={`role-${m.user_id}`} className="sr-only">
                        Role for {m.display_name}
                      </label>
                      <select
                        id={`role-${m.user_id}`}
                        className="select select-sm"
                        style={{ width: "auto" }}
                        value={m.role}
                        disabled={change.isPending}
                        onChange={(e) => change.mutate({ id: m.user_id, role: e.target.value as Role })}
                      >
                        {(["viewer", "reviewer", "admin"] as Role[]).map((r) => (
                          <option key={r} value={r}>
                            {roleLabel(r)}
                          </option>
                        ))}
                      </select>
                    </>
                  ) : (
                    roleLabel(m.role as Role)
                  )}
                </td>
                <td className="nowrap">{formatDateTime(m.joined_at)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="xs muted" style={{ padding: "8px 16px" }}>
        Inviting new members is not implemented in this build; accounts are created by the seed command.
      </p>
    </section>
  );
}

function PermissionsSection({ s }: { s: SettingsOut }) {
  return (
    <section className="panel">
      <div className="panel-head">
        <h2>Role permissions</h2>
        <span className="xs muted">
          Enforced by the API on every request. Your role: {roleLabel(s.role)}.
        </span>
      </div>
      <div className="table-wrap">
        <table className="table" data-testid="permission-matrix">
          <caption className="sr-only">Permissions by role</caption>
          <thead>
            <tr>
              <th>Permission</th>
              <th>Viewer</th>
              <th>Reviewer</th>
              <th>Admin</th>
            </tr>
          </thead>
          <tbody>
            {s.permissions.map((p) => (
              <tr key={p.permission}>
                <td>
                  {p.description}
                  <div className="mono xs muted">{p.permission}</div>
                </td>
                {(["viewer", "reviewer", "admin"] as Role[]).map((r) => (
                  <td key={r}>
                    {p.roles[r] ? (
                      <span className="row" style={{ gap: 4 }}>
                        <Check size={14} aria-hidden color="var(--positive)" /> Allowed
                      </span>
                    ) : (
                      <span className="row muted" style={{ gap: 4 }}>
                        <Minus size={14} aria-hidden /> No
                      </span>
                    )}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

function IntegrationsSection() {
  const ws = useWorkspace();
  const qc = useQueryClient();
  const { notify } = useToast();
  const q = useQuery({
    queryKey: ["integrations", ws.slug],
    queryFn: () => api.get<IntegrationsOut>(`${ws.base}/integrations`),
    refetchInterval: 10_000,
  });
  const [url, setUrl] = useState<string | null>(null);
  const save = useMutation({
    mutationFn: (enabled: boolean) =>
      api.put(`${ws.base}/integrations/accounting-sandbox`, {
        enabled,
        url: url ?? q.data?.accounting_sandbox.url ?? q.data?.accounting_sandbox.suggested_url,
      }),
    onSuccess: () => {
      notify("Integration saved.");
      qc.invalidateQueries({ queryKey: ["integrations", ws.slug] });
    },
    onError: (e) => notify(errorMessage(e), "error"),
  });
  if (q.isPending) return <Skeleton rows={5} />;
  if (q.error) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  const a = q.data.accounting_sandbox;
  const canEdit = ws.can("settings.edit");
  return (
    <div className="stack-lg">
      <section className="panel">
        <div className="panel-head">
          <h2>Accounting sandbox webhook</h2>
          <span className={`tag`}>{a.enabled ? "Enabled" : "Off"}</span>
        </div>
        <div className="panel-body stack">
          <p className="small">{a.note}</p>
          <div>
            <label className="field-label" htmlFor="hook-url">
              Receiver URL
            </label>
            <input
              id="hook-url"
              className="input mono"
              value={url ?? a.url ?? a.suggested_url}
              onChange={(e) => setUrl(e.target.value)}
              disabled={!canEdit}
            />
            <p className="hint">
              Allowed hosts: {a.allowed_hosts.join(", ")}. Deliveries are signed with HMAC-SHA256, never
              follow redirects, and retry with backoff. Nothing is posted to a real accounting system.
            </p>
          </div>
          <div className="row-wrap">
            {canEdit ? (
              <>
                <button
                  className="btn btn-primary"
                  onClick={() => save.mutate(true)}
                  disabled={save.isPending}
                >
                  {a.enabled ? "Save URL" : "Enable"}
                </button>
                {a.enabled && (
                  <button className="btn" onClick={() => save.mutate(false)} disabled={save.isPending}>
                    Disable
                  </button>
                )}
              </>
            ) : (
              <p className="hint">{ws.why("settings.edit")}</p>
            )}
          </div>
        </div>
      </section>
      <div className="grid-2">
        <section className="panel">
          <div className="panel-head">
            <h2>Deliveries</h2>
          </div>
          {q.data.deliveries.length === 0 ? (
            <Empty title="No deliveries yet">
              Approving a document sends one event when the webhook is enabled.
            </Empty>
          ) : (
            <div className="table-wrap">
              <table className="table">
                <caption className="sr-only">Webhook deliveries</caption>
                <thead>
                  <tr>
                    <th>Event</th>
                    <th>Status</th>
                    <th className="num">Attempts</th>
                    <th>When</th>
                  </tr>
                </thead>
                <tbody>
                  {q.data.deliveries.map((d) => (
                    <tr key={d.id}>
                      <td className="mono xs">{d.event}</td>
                      <td className="xs">
                        {d.status}
                        {d.response_code && <span className="muted"> · HTTP {d.response_code}</span>}
                        {d.error && <div className="error-text">{d.error}</div>}
                      </td>
                      <td className="num">{d.attempts}</td>
                      <td className="xs nowrap">{formatDateTime(d.created_at)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
        <section className="panel">
          <div className="panel-head">
            <h2>Sandbox receipts</h2>
          </div>
          {q.data.receipts.length === 0 ? (
            <Empty title="Nothing received" />
          ) : (
            <div className="table-wrap">
              <table className="table">
                <caption className="sr-only">Receipts at the local sandbox</caption>
                <thead>
                  <tr>
                    <th>Reference</th>
                    <th>Signature</th>
                    <th>Received</th>
                  </tr>
                </thead>
                <tbody>
                  {q.data.receipts.map((r) => (
                    <tr key={r.id}>
                      <td className="mono xs">{r.reference ?? r.event}</td>
                      <td className="xs">{r.signature_valid ? "Valid" : "Invalid"}</td>
                      <td className="xs nowrap">{formatDateTime(r.received_at)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      </div>
    </div>
  );
}

function AuditSection() {
  const ws = useWorkspace();
  const [prefix, setPrefix] = useState("");
  const q = useInfiniteQuery({
    queryKey: ["audit", ws.slug, prefix],
    queryFn: ({ pageParam }) =>
      api.get<{ items: AuditItem[]; next_before_id: number | null }>(
        `${ws.base}/audit${qs({ action: prefix || undefined, before_id: pageParam ?? undefined, limit: 50 })}`,
      ),
    initialPageParam: null as number | null,
    getNextPageParam: (last) => last.next_before_id,
    enabled: ws.can("audit.read"),
  });
  if (!ws.can("audit.read")) return <PermissionBlocked message={ws.why("audit.read")} />;
  const items = q.data?.pages.flatMap((p) => p.items) ?? [];
  return (
    <section className="panel">
      <div className="panel-head">
        <h2>Audit log</h2>
        <label htmlFor="audit-filter" className="sr-only">
          Action
        </label>
        <select
          id="audit-filter"
          className="select select-sm"
          style={{ width: "auto" }}
          value={prefix}
          onChange={(e) => setPrefix(e.target.value)}
        >
          <option value="">All actions</option>
          {[
            "document.",
            "field.",
            "export.",
            "settings.",
            "member.",
            "integration.",
            "template.",
            "auth.",
            "retention.",
          ].map((p) => (
            <option key={p} value={p}>
              {p.replace(".", "")}
            </option>
          ))}
        </select>
        <div className="spacer" />
        <span className="xs muted">Append-only: the database rejects updates and deletes on this table.</span>
      </div>
      {q.isPending ? (
        <Skeleton rows={8} />
      ) : q.error ? (
        <ErrorState error={q.error} onRetry={() => q.refetch()} />
      ) : items.length === 0 ? (
        <Empty title="No events" />
      ) : (
        <div className="table-wrap">
          <table className="table" data-testid="audit-table">
            <caption className="sr-only">Audit events</caption>
            <thead>
              <tr>
                <th>When</th>
                <th>Actor</th>
                <th>Action</th>
                <th>Entity</th>
                <th>Details</th>
              </tr>
            </thead>
            <tbody>
              {items.map((e) => (
                <tr key={e.id}>
                  <td className="xs nowrap">{formatDateTime(e.at)}</td>
                  <td className="xs">{e.actor?.display_name ?? "System"}</td>
                  <td className="mono xs">{e.action}</td>
                  <td className="mono xs">
                    {e.entity_type}
                    {e.entity_id && <div className="muted">{e.entity_id.slice(0, 8)}</div>}
                  </td>
                  <td className="mono xs" style={{ maxWidth: 360, overflowWrap: "anywhere" }}>
                    {Object.keys(e.data ?? {}).length ? JSON.stringify(e.data) : ""}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {q.hasNextPage && (
        <div className="pager">
          <button className="btn btn-sm" onClick={() => q.fetchNextPage()} disabled={q.isFetchingNextPage}>
            Load older events
          </button>
        </div>
      )}
    </section>
  );
}

export default function SettingsPage() {
  const ws = useWorkspace();
  const [section, setSection] = useState<Section>("workspace");
  const q = useQuery({
    queryKey: ["settings", ws.slug],
    queryFn: () => api.get<SettingsOut>(`${ws.base}/settings`),
  });
  const SECTIONS: [Section, string][] = [
    ["workspace", "Workspace"],
    ["members", "Members"],
    ["permissions", "Permissions"],
    ["integrations", "Integrations"],
    ["audit", "Audit log"],
  ];
  return (
    <>
      <PageHead title="Settings">
        <span className="small muted">{ws.name}</span>
      </PageHead>
      <div className="tabs" role="tablist" aria-label="Settings sections" style={{ padding: "0 24px" }}>
        {SECTIONS.map(([k, label]) => (
          <button
            key={k}
            className="tab"
            role="tab"
            aria-selected={section === k}
            onClick={() => setSection(k)}
          >
            {label}
          </button>
        ))}
      </div>
      <div className="page-body">
        {q.isPending ? (
          <Skeleton rows={8} />
        ) : q.error ? (
          <ErrorState error={q.error} onRetry={() => q.refetch()} />
        ) : (
          <>
            {section === "workspace" && (
              <WorkspaceSection key={JSON.stringify(q.data.preferences)} s={q.data} />
            )}
            {section === "members" && <MembersSection />}
            {section === "permissions" && <PermissionsSection s={q.data} />}
            {section === "integrations" && <IntegrationsSection />}
            {section === "audit" && <AuditSection />}
          </>
        )}
      </div>
    </>
  );
}
