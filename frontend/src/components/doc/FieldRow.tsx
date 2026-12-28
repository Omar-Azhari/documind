"use client";

import { useMutation } from "@tanstack/react-query";
import { Check, Pencil, RotateCcw, X } from "lucide-react";
import { useState } from "react";

import { Confidence, IssueList } from "@/components/Status";
import { ApiError, api, errorMessage } from "@/lib/api";
import { editableValue, formatDate, formatValue, isMoney } from "@/lib/format";
import type { Evidence, Field, FieldActionOut, Issue } from "@/lib/types";
import { useWorkspace } from "@/lib/workspace";

const STATUS_WORD: Record<string, string> = {
  pending: "Not reviewed",
  accepted: "Accepted",
  corrected: "Corrected",
  rejected: "Rejected",
};

function ReviewState({ field }: { field: Field }) {
  const Icon =
    field.review_status === "accepted" || field.review_status === "corrected"
      ? Check
      : field.review_status === "rejected"
        ? X
        : null;
  const color =
    field.review_status === "rejected"
      ? "var(--destructive)"
      : field.review_status === "pending"
        ? "var(--text-muted)"
        : "var(--positive)";
  return (
    <span
      className="xs nowrap"
      style={{ color, fontWeight: 500, display: "inline-flex", gap: 3, alignItems: "center" }}
    >
      {Icon && <Icon size={12} aria-hidden />}
      {STATUS_WORD[field.review_status] ?? field.review_status}
      {field.reviewed_by && field.review_status !== "pending" && (
        <span className="muted" style={{ fontWeight: 400 }}>
          · {field.reviewed_by.display_name}
        </span>
      )}
    </span>
  );
}

export function ValueInput({
  field,
  value,
  onChange,
  currency,
  id,
}: {
  field: Field;
  value: string;
  onChange: (v: string) => void;
  currency: string | null;
  id: string;
}) {
  if (field.value_type === "date")
    return (
      <input id={id} className="input" type="date" value={value} onChange={(e) => onChange(e.target.value)} />
    );
  if (field.value_type === "money")
    return (
      <div className="row">
        <input
          id={id}
          className="input mono"
          inputMode="decimal"
          value={value}
          onChange={(e) => onChange(e.target.value)}
          placeholder="0.00"
          aria-describedby={`${id}-cur`}
        />
        <span id={`${id}-cur`} className="tag" title="Amounts use the document currency">
          {currency ?? "no currency"}
        </span>
      </div>
    );
  if (field.value_type === "currency")
    return (
      <input
        id={id}
        className="input mono"
        maxLength={3}
        value={value}
        onChange={(e) => onChange(e.target.value.toUpperCase())}
        placeholder="ISO code, e.g. EUR"
      />
    );
  return (
    <input
      id={id}
      className="input"
      value={value}
      onChange={(e) => onChange(e.target.value)}
      maxLength={500}
    />
  );
}

export default function FieldRow({
  field,
  documentId,
  currency,
  locked,
  active,
  onFocusEvidence,
  onChanged,
  onStale,
  threshold,
}: {
  field: Field;
  documentId: string;
  currency: string | null;
  locked: string | null;
  active: boolean;
  onFocusEvidence: (field: Field) => void;
  onChanged: (out: FieldActionOut) => void;
  onStale: () => void;
  threshold: number;
}) {
  const ws = useWorkspace();
  const [mode, setMode] = useState<"view" | "edit" | "reject">("view");
  const [draft, setDraft] = useState("");
  const [reason, setReason] = useState("");
  const [err, setErr] = useState<{ msg: string; stale: boolean } | null>(null);
  const ev = field.evidence as Evidence | null;
  const issues = (field.issues ?? []) as Issue[];
  const canReview = ws.can("document.review");
  const disabledWhy = !canReview ? ws.why("document.review") : locked;

  const act = useMutation({
    mutationFn: (body: { action: string; value?: unknown; reason?: string }) =>
      api.patch<FieldActionOut>(`${ws.base}/documents/${documentId}/fields/${field.id}`, {
        ...body,
        expected_revision: field.revision,
      }),
    onSuccess: (out) => {
      setMode("view");
      setReason("");
      setErr(null);
      onChanged(out);
    },
    onError: (e) => {
      const stale = e instanceof ApiError && e.code === "stale_revision";
      setErr({ msg: errorMessage(e), stale });
    },
  });

  const startEdit = (initial?: unknown) => {
    setDraft(editableValue(field.value_type, initial === undefined ? field.value : initial));
    setReason("");
    setErr(null);
    setMode("edit");
  };

  const display = formatValue(field.value_type, field.value);
  const changed =
    field.review_status === "corrected" && JSON.stringify(field.raw_value) !== JSON.stringify(field.value);
  const alternatives = (
    (field.alternatives ?? []) as { value: unknown; raw_text?: string; evidence?: Evidence }[]
  ).filter((a) => JSON.stringify(a.value) !== JSON.stringify(field.value));

  return (
    <div className="field" data-active={active} data-testid={`field-${field.key}`} id={`field-${field.key}`}>
      <div className="field-top">
        <span className="field-label-text">{field.label}</span>
        {field.required && <span className="field-req">required</span>}
        <div className="spacer" />
        <ReviewState field={field} />
      </div>
      <div className={`field-value ${display ? "" : "empty"}`} data-testid="field-value">
        {display || "Not found"}
      </div>
      {changed && (
        <div className="field-raw">
          Extracted: <s>{formatValue(field.value_type, field.raw_value) || "nothing"}</s>
        </div>
      )}
      <div className="field-meta">
        {field.review_status === "corrected" ? (
          <span
            title={`Extraction score was ${field.confidence?.toFixed(2) ?? "n/a"} (uncalibrated heuristic)`}
          >
            Value set by reviewer
          </span>
        ) : (
          <Confidence value={field.confidence} threshold={threshold} />
        )}
        {ev ? (
          <button
            className="ev-link"
            onClick={() => onFocusEvidence(field)}
            aria-label={`Show evidence for ${field.label} on page ${ev.page}`}
          >
            Evidence p.{ev.page}
          </button>
        ) : (
          <span>No evidence</span>
        )}
        {ev && ev.coordinate_source === "none" && (
          <span title="Plain text has character offsets but no page coordinates">text offsets only</span>
        )}
      </div>
      <IssueList issues={issues} />
      {alternatives.length > 0 && mode === "view" && (
        <div className="xs muted">
          Other values on the page:{" "}
          {alternatives.slice(0, 3).map((a, i) => (
            <span key={i}>
              {i > 0 && ", "}
              <button
                className="ev-link"
                disabled={!!disabledWhy}
                onClick={() => startEdit(isMoney(a.value) ? a.value : a.value)}
                title="Use this value (you will be asked for a reason)"
              >
                {field.value_type === "date" && typeof a.value === "string"
                  ? formatDate(a.value)
                  : formatValue(field.value_type, a.value)}
              </button>
              {a.evidence && <span> (p.{a.evidence.page})</span>}
            </span>
          ))}
        </div>
      )}
      {mode === "view" && (
        <div className="field-actions">
          {field.review_status !== "accepted" && field.review_status !== "corrected" && (
            <button
              className="btn btn-sm"
              disabled={!!disabledWhy || act.isPending || field.value === null}
              title={
                disabledWhy ??
                (field.value === null
                  ? "Nothing to accept: enter the value instead"
                  : "Accept the extracted value")
              }
              onClick={() => act.mutate({ action: "accept" })}
            >
              <Check size={13} aria-hidden /> Accept
            </button>
          )}
          <button
            className="btn btn-sm"
            disabled={!!disabledWhy || act.isPending}
            title={disabledWhy ?? "Change the value"}
            onClick={() => startEdit()}
          >
            <Pencil size={13} aria-hidden /> {field.value === null ? "Enter value" : "Edit"}
          </button>
          {field.review_status !== "rejected" && (
            <button
              className="btn btn-sm btn-ghost"
              disabled={!!disabledWhy || act.isPending}
              title={disabledWhy ?? "Mark the extracted value as wrong without replacing it"}
              onClick={() => {
                setReason("");
                setErr(null);
                setMode("reject");
              }}
            >
              <X size={13} aria-hidden /> Reject
            </button>
          )}
          {field.review_status !== "pending" && (
            <button
              className="btn btn-sm btn-ghost"
              disabled={!!disabledWhy || act.isPending}
              title={disabledWhy ?? "Undo the review and restore the extracted value"}
              onClick={() => act.mutate({ action: "reset", reason: "Reset to extracted value" })}
            >
              <RotateCcw size={13} aria-hidden /> Reset
            </button>
          )}
        </div>
      )}
      {mode === "edit" && (
        <form
          className="field-edit"
          onSubmit={(e) => {
            e.preventDefault();
            act.mutate({ action: "correct", value: draft, reason });
          }}
        >
          <div>
            <label className="field-label" htmlFor={`v-${field.id}`}>
              New value
            </label>
            <ValueInput
              field={field}
              value={draft}
              onChange={setDraft}
              currency={currency}
              id={`v-${field.id}`}
            />
          </div>
          <div>
            <label className="field-label" htmlFor={`r-${field.id}`}>
              Reason for the change
            </label>
            <input
              id={`r-${field.id}`}
              className="input"
              value={reason}
              onChange={(e) => setReason(e.target.value)}
              maxLength={500}
              placeholder="e.g. Total on page 3 is transposed"
            />
          </div>
          <div className="row">
            <button
              className="btn btn-primary btn-sm"
              type="submit"
              disabled={act.isPending || reason.trim().length < 3}
            >
              {act.isPending ? "Saving…" : "Save correction"}
            </button>
            <button className="btn btn-sm btn-ghost" type="button" onClick={() => setMode("view")}>
              Cancel
            </button>
            <span className="xs muted">The extracted value is kept for the audit trail.</span>
          </div>
        </form>
      )}
      {mode === "reject" && (
        <form
          className="field-edit"
          onSubmit={(e) => {
            e.preventDefault();
            act.mutate({ action: "reject", reason });
          }}
        >
          <label className="field-label" htmlFor={`rj-${field.id}`}>
            Why is this value wrong?
          </label>
          <input
            id={`rj-${field.id}`}
            className="input"
            value={reason}
            onChange={(e) => setReason(e.target.value)}
            maxLength={500}
          />
          <div className="row">
            <button
              className="btn btn-danger btn-sm"
              type="submit"
              disabled={act.isPending || reason.trim().length < 3}
            >
              Reject value
            </button>
            <button className="btn btn-sm btn-ghost" type="button" onClick={() => setMode("view")}>
              Cancel
            </button>
          </div>
        </form>
      )}
      {err && (
        <div className="form-error" role="alert">
          <span style={{ flex: 1 }}>{err.msg}</span>
          {err.stale && (
            <button
              className="btn btn-sm"
              onClick={() => {
                setErr(null);
                setMode("view");
                onStale();
              }}
            >
              Load latest
            </button>
          )}
        </div>
      )}
      {field.confidence_basis && field.confidence_basis.length > 0 && (
        <details className="xs muted">
          <summary style={{ cursor: "pointer" }}>Why this score</summary>
          <ul style={{ margin: "4px 0 0", paddingLeft: 16 }}>
            {(field.confidence_basis as { signal?: string; effect?: string; cap?: number }[]).map((b, i) => (
              <li key={i}>
                {(b.signal ?? "signal").replaceAll("_", " ")}{" "}
                <span className="mono">
                  {b.effect ?? (typeof b.cap === "number" ? `cap ${b.cap.toFixed(2)}` : "")}
                </span>
              </li>
            ))}
          </ul>
          <p style={{ marginTop: 4 }}>
            Heuristic, uncalibrated: a low score means &ldquo;check this&rdquo;, not a probability of error.
          </p>
        </details>
      )}
    </div>
  );
}
