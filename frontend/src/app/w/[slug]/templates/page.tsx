"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, XCircle } from "lucide-react";
import { useState } from "react";

import { PageHead } from "@/components/AppShell";
import { ConfirmDialog } from "@/components/Dialog";
import { Empty, ErrorState, Skeleton } from "@/components/States";
import { useToast } from "@/components/Toast";
import { api, errorMessage } from "@/lib/api";
import { DOC_TYPE_LABEL, formatDateTime } from "@/lib/format";
import type { TemplateOut, TemplateVersion } from "@/lib/types";
import { useWorkspace } from "@/lib/workspace";

type FieldDef = {
  key: string;
  label: string;
  type: string;
  required?: boolean;
  pattern?: string | null;
  aliases?: string[];
  columns?: { key: string; label: string; type: string; required?: boolean }[] | null;
};
type Schema = { doc_type: string; fields: FieldDef[]; rules: Record<string, unknown> };
type ValidateOut = { valid: boolean; errors: { loc: string; message: string }[]; example_output?: unknown };

const TYPE_HELP: Record<string, string> = {
  string: "Free text",
  identifier: "Code or number, optional regex pattern",
  date: "ISO date; ambiguous numeric dates are flagged",
  money: "Exact decimal stored as minor units with currency",
  currency: "ISO 4217 code",
  decimal: "Exact decimal number",
  table: "Rows with typed columns",
};

function FieldsTable({ schema }: { schema: Schema }) {
  return (
    <div className="table-wrap">
      <table className="table">
        <caption className="sr-only">Fields in this template version</caption>
        <thead>
          <tr>
            <th>Key</th>
            <th>Label</th>
            <th>Type</th>
            <th>Required</th>
            <th>Validation</th>
          </tr>
        </thead>
        <tbody>
          {schema.fields.map((f) => (
            <tr key={f.key}>
              <td className="mono xs">{f.key}</td>
              <td>{f.label}</td>
              <td title={TYPE_HELP[f.type]}>
                <span className="tag">{f.type}</span>
              </td>
              <td>{f.required ? "Required" : <span className="muted">Optional</span>}</td>
              <td className="xs">
                {f.pattern && (
                  <div>
                    Pattern <code className="mono">{f.pattern}</code>
                  </div>
                )}
                {f.columns && (
                  <div>
                    Columns:{" "}
                    {f.columns
                      .map((c) => `${c.label} (${c.type}${c.required ? ", required" : ""})`)
                      .join(", ")}
                  </div>
                )}
                {f.aliases && f.aliases.length > 0 && (
                  <div className="muted">Also matches: {f.aliases.join(", ")}</div>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function Rules({ rules }: { rules: Record<string, unknown> }) {
  const label: Record<string, string> = {
    check_line_arithmetic: "Line quantity × unit price = amount",
    check_subtotal: "Line amounts sum to subtotal",
    check_total: "Subtotal + tax = total",
    sum_tolerance_minor: "Rounding tolerance (minor units)",
    date_order: "Numeric date order",
    due_after_issue: "Due date on or after issue date",
    low_confidence_threshold: "Low-score threshold",
  };
  return (
    <dl className="kv">
      {Object.entries(rules).map(([k, v]) => (
        <div key={k} style={{ display: "contents" }}>
          <dt>{label[k] ?? k}</dt>
          <dd className="mono xs">{typeof v === "boolean" ? (v ? "on" : "off") : String(v)}</dd>
        </div>
      ))}
    </dl>
  );
}

function Editor({ tpl, onPublished }: { tpl: TemplateOut; onPublished: () => void }) {
  const ws = useWorkspace();
  const { notify } = useToast();
  const current = tpl.versions.find((v) => v.is_current) ?? tpl.versions[0];
  const [text, setText] = useState(() => JSON.stringify(current?.schema_def ?? {}, null, 2));
  const [notes, setNotes] = useState("");
  const [check, setCheck] = useState<ValidateOut | null>(null);
  const [parseError, setParseError] = useState<string | null>(null);
  const [confirm, setConfirm] = useState(false);
  const canEdit = ws.can("template.edit");

  const parse = (): unknown | null => {
    try {
      setParseError(null);
      return JSON.parse(text);
    } catch (e) {
      setParseError(`Not valid JSON: ${(e as Error).message}`);
      setCheck(null);
      return null;
    }
  };
  const validate = useMutation({
    mutationFn: (schema_def: unknown) =>
      api.post<ValidateOut>(`${ws.base}/templates/validate`, { schema_def }),
    onSuccess: setCheck,
  });
  const publish = useMutation({
    mutationFn: (schema_def: unknown) =>
      api.post<TemplateOut>(`${ws.base}/templates/${tpl.id}/versions`, { schema_def, notes: notes || null }),
    onSuccess: (t) => {
      setConfirm(false);
      setNotes("");
      notify(
        `Published version ${t.current_version_no}. New uploads use it; existing documents keep their version until reprocessed.`,
      );
      onPublished();
    },
  });

  return (
    <div className="stack">
      <label className="field-label" htmlFor={`schema-${tpl.id}`}>
        Schema JSON (version {current?.version_no})
      </label>
      <textarea
        id={`schema-${tpl.id}`}
        className="textarea mono"
        rows={18}
        spellCheck={false}
        value={text}
        onChange={(e) => {
          setText(e.target.value);
          setCheck(null);
        }}
        style={{ fontSize: 12 }}
        readOnly={!canEdit}
        aria-describedby={`schema-help-${tpl.id}`}
      />
      <p id={`schema-help-${tpl.id}`} className="hint">
        {canEdit
          ? "Validate checks types, keys, regex patterns and table columns on the server. Publishing creates a new immutable version."
          : `Read only. ${ws.why("template.edit")}`}
      </p>
      {parseError && (
        <div className="form-error" role="alert">
          {parseError}
        </div>
      )}
      {check && (
        <div className={`notice ${check.valid ? "notice-ok" : "notice-error"}`} role="status">
          {check.valid ? <CheckCircle2 size={16} aria-hidden /> : <XCircle size={16} aria-hidden />}
          <div className="notice-text">
            {check.valid ? (
              "Schema is valid."
            ) : (
              <>
                <strong>
                  {check.errors.length} problem{check.errors.length > 1 ? "s" : ""}
                </strong>
                <ul className="small" style={{ margin: "4px 0 0", paddingLeft: 16 }}>
                  {check.errors.map((e, i) => (
                    <li key={i}>
                      <span className="mono xs">{e.loc || "schema"}</span>: {e.message}
                    </li>
                  ))}
                </ul>
              </>
            )}
          </div>
        </div>
      )}
      <div className="row-wrap">
        <button
          className="btn"
          onClick={() => {
            const v = parse();
            if (v !== null) validate.mutate(v);
          }}
          disabled={validate.isPending}
        >
          Validate
        </button>
        {canEdit && (
          <>
            <label htmlFor={`notes-${tpl.id}`} className="sr-only">
              Version notes
            </label>
            <input
              id={`notes-${tpl.id}`}
              className="input input-sm"
              style={{ maxWidth: 320 }}
              placeholder="What changed (shown in version history)"
              value={notes}
              maxLength={500}
              onChange={(e) => setNotes(e.target.value)}
            />
            <button
              className="btn btn-primary"
              disabled={!check?.valid}
              onClick={() => setConfirm(true)}
              title={check?.valid ? undefined : "Validate first"}
            >
              Publish new version
            </button>
          </>
        )}
      </div>
      <ConfirmDialog
        open={confirm}
        onClose={() => setConfirm(false)}
        onConfirm={() => {
          const v = parse();
          if (v !== null) publish.mutate(v);
        }}
        title={`Publish version ${(tpl.current_version_no ?? 0) + 1}?`}
        body={
          <p>
            New {DOC_TYPE_LABEL[tpl.doc_type]?.toLowerCase()} uploads will be extracted with this version.
            Existing documents keep the version they were processed with until someone reprocesses them.
          </p>
        }
        confirmLabel="Publish"
        busy={publish.isPending}
        error={publish.error ? errorMessage(publish.error) : null}
      />
      {check?.valid && check.example_output != null && (
        <details open>
          <summary className="small" style={{ cursor: "pointer" }}>
            Example output for the edited schema
          </summary>
          <pre className="json-view">{JSON.stringify(check.example_output, null, 2)}</pre>
        </details>
      )}
    </div>
  );
}

function VersionList({ versions }: { versions: TemplateVersion[] }) {
  return (
    <ol className="list-plain">
      {versions.map((v) => (
        <li
          key={v.id}
          className="row"
          style={{ padding: "8px 0", borderTop: "1px solid var(--border)", alignItems: "baseline" }}
        >
          <span className="mono small" style={{ width: 32 }}>
            v{v.version_no}
          </span>
          <span style={{ flex: 1 }}>
            {v.notes ?? <span className="muted">No notes</span>}
            <div className="xs muted">
              {formatDateTime(v.created_at)}
              {v.created_by ? ` · ${v.created_by.display_name}` : " · seeded default"}
            </div>
          </span>
          {v.is_current && <span className="tag">current</span>}
        </li>
      ))}
    </ol>
  );
}

export default function TemplatesPage() {
  const ws = useWorkspace();
  const qc = useQueryClient();
  const q = useQuery({
    queryKey: ["templates", ws.slug],
    queryFn: () => api.get<TemplateOut[]>(`${ws.base}/templates`),
  });
  const [selected, setSelected] = useState<string | null>(null);
  const [view, setView] = useState<"fields" | "json" | "example">("fields");
  const tpl = q.data?.find((t) => t.id === selected) ?? q.data?.[0];

  return (
    <>
      <PageHead title="Templates">
        <span className="small muted">Typed extraction schemas, versioned</span>
      </PageHead>
      <div className="page-body">
        {q.isPending ? (
          <Skeleton rows={8} />
        ) : q.error ? (
          <ErrorState error={q.error} onRetry={() => q.refetch()} />
        ) : !tpl ? (
          <Empty title="No templates" />
        ) : (
          <div className="split">
            <nav className="panel" aria-label="Templates" style={{ alignSelf: "start" }}>
              <ul className="list-plain">
                {q.data.map((t) => (
                  <li key={t.id}>
                    <button
                      className="list-btn list-item"
                      aria-current={t.id === tpl.id}
                      onClick={() => setSelected(t.id)}
                    >
                      <span style={{ fontWeight: 500 }}>{t.name}</span>
                      <span className="xs muted">
                        {DOC_TYPE_LABEL[t.doc_type]} · v{t.current_version_no} ·{" "}
                        {t.versions[0]?.schema_def ? (t.versions[0].schema_def as Schema).fields.length : 0}{" "}
                        fields
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
              <p className="xs muted" style={{ padding: "8px 16px 12px", margin: 0 }}>
                Policies have no template: they are indexed for search only.
              </p>
            </nav>
            <div className="stack-lg">
              <section className="panel">
                <div className="panel-head">
                  <h2>{tpl.name}</h2>
                  <span className="tag">v{tpl.current_version_no}</span>
                  <div className="spacer" />
                  <div className="segmented" role="group" aria-label="View">
                    {(
                      [
                        ["fields", "Fields"],
                        ["json", "Edit JSON"],
                        ["example", "Example output"],
                      ] as const
                    ).map(([k, label]) => (
                      <button key={k} aria-pressed={view === k} onClick={() => setView(k)}>
                        {label}
                      </button>
                    ))}
                  </div>
                </div>
                <div className="panel-body stack">
                  {tpl.documents_on_older_versions > 0 && (
                    <div className="notice" role="note">
                      <span className="notice-text small">
                        {tpl.documents_on_older_versions} document
                        {tpl.documents_on_older_versions > 1 ? "s were" : " was"} extracted with an older
                        version. Reprocess a document to apply the current one.
                      </span>
                    </div>
                  )}
                  {view === "fields" && (
                    <>
                      <FieldsTable
                        schema={
                          (tpl.versions.find((v) => v.is_current) ?? tpl.versions[0]).schema_def as Schema
                        }
                      />
                      <h3 className="section-title">Validation rules</h3>
                      <Rules
                        rules={
                          ((tpl.versions.find((v) => v.is_current) ?? tpl.versions[0]).schema_def as Schema)
                            .rules
                        }
                      />
                    </>
                  )}
                  {view === "json" && (
                    <Editor
                      key={`${tpl.id}-${tpl.current_version_no}`}
                      tpl={tpl}
                      onPublished={() => qc.invalidateQueries({ queryKey: ["templates", ws.slug] })}
                    />
                  )}
                  {view === "example" && (
                    <>
                      <p className="small muted">
                        Shape of one exported document for this version. Values are type placeholders. Money
                        is exact:
                        <span className="mono"> minor</span> is the amount in the currency&apos;s smallest
                        unit.
                      </p>
                      <pre className="json-view">{JSON.stringify(tpl.example_output, null, 2)}</pre>
                    </>
                  )}
                </div>
              </section>
              <section className="panel">
                <div className="panel-head">
                  <h2>Version history</h2>
                </div>
                <div className="panel-body">
                  <VersionList versions={tpl.versions} />
                </div>
              </section>
            </div>
          </div>
        )}
      </div>
    </>
  );
}
