"use client";

import { useMutation } from "@tanstack/react-query";
import { AlertTriangle, Check, Pencil, Plus, Trash2 } from "lucide-react";
import { useState } from "react";

import { Confidence, IssueList } from "@/components/Status";
import { api, ApiError, errorMessage } from "@/lib/api";
import { formatMoney, isMoney } from "@/lib/format";
import type { Evidence, Field, FieldActionOut, Issue } from "@/lib/types";
import { useWorkspace } from "@/lib/workspace";

type Row = Record<string, unknown>;
const ORDER = ["sku", "description", "quantity", "unit_price", "amount"];
const LABEL: Record<string, string> = {
  sku: "SKU",
  description: "Description",
  quantity: "Qty",
  unit_price: "Unit price",
  amount: "Amount",
};

function cell(v: unknown): string {
  if (v === null || v === undefined) return "";
  if (isMoney(v)) return formatMoney(v).replace(/ [A-Z]{3}$/, "");
  return String(v);
}

function editCell(v: unknown): string {
  if (isMoney(v)) return v.amount;
  return v === null || v === undefined ? "" : String(v);
}

export default function LineItems({
  field,
  documentId,
  locked,
  activeRow,
  onRow,
  onChanged,
  onStale,
  threshold,
}: {
  field: Field;
  documentId: string;
  locked: string | null;
  activeRow: number | null;
  onRow: (i: number, ev: Evidence | null) => void;
  onChanged: (out: FieldActionOut) => void;
  onStale: () => void;
  threshold: number;
}) {
  const ws = useWorkspace();
  const rows = (Array.isArray(field.value) ? field.value : []) as Row[];
  const cols = ORDER.filter(
    (c) => rows.some((r) => r[c] !== undefined && r[c] !== null) || (c !== "sku" && rows.length === 0),
  );
  const ev = field.evidence as Evidence | null;
  const rowEv = ev?.rows ?? [];
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState<Record<string, string>[]>([]);
  const [reason, setReason] = useState("");
  const [err, setErr] = useState<{ msg: string; stale: boolean } | null>(null);
  const disabledWhy = !ws.can("document.review") ? ws.why("document.review") : locked;
  const issues = (field.issues ?? []) as Issue[];
  const rowIssues = new Map<number, Issue[]>();
  issues.forEach((i) => {
    if (typeof i.row === "number") rowIssues.set(i.row, [...(rowIssues.get(i.row) ?? []), i]);
  });

  const act = useMutation({
    mutationFn: (body: { action: string; value?: unknown; reason?: string }) =>
      api.patch<FieldActionOut>(`${ws.base}/documents/${documentId}/fields/${field.id}`, {
        ...body,
        expected_revision: field.revision,
      }),
    onSuccess: (out) => {
      setEditing(false);
      setErr(null);
      onChanged(out);
    },
    onError: (e) =>
      setErr({ msg: errorMessage(e), stale: e instanceof ApiError && e.code === "stale_revision" }),
  });

  const editCols = cols.length ? cols : ["description", "quantity", "unit_price", "amount"];
  const start = () => {
    setDraft(rows.map((r) => Object.fromEntries(editCols.map((c) => [c, editCell(r[c])]))));
    setReason("");
    setErr(null);
    setEditing(true);
  };

  return (
    <div className="field" data-testid="field-line_items">
      <div className="field-top">
        <span className="field-label-text">
          {field.label} · {rows.length} row{rows.length === 1 ? "" : "s"}
        </span>
        <div className="spacer" />
        <Confidence value={field.confidence} threshold={threshold} />
      </div>
      <IssueList issues={issues.filter((i) => typeof i.row !== "number")} />
      {!editing ? (
        <>
          <div
            className="table-wrap"
            style={{ maxHeight: 340, overflowY: "auto", border: "1px solid var(--border)", borderRadius: 4 }}
          >
            <table className="table lines-table">
              <caption className="sr-only">Line items</caption>
              <thead>
                <tr>
                  <th className="num">#</th>
                  {cols.map((c) => (
                    <th key={c} className={c === "description" || c === "sku" ? undefined : "num"}>
                      {LABEL[c] ?? c}
                    </th>
                  ))}
                  <th className="num">Page</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r, i) => {
                  const re = rowEv[i];
                  const ri = rowIssues.get(i);
                  return (
                    <tr key={i} aria-selected={activeRow === i}>
                      <td className="num muted">{i + 1}</td>
                      {cols.map((c) => (
                        <td
                          key={c}
                          className={c === "description" || c === "sku" ? undefined : "num"}
                          style={c === "description" ? { minWidth: 140 } : undefined}
                        >
                          {cell(r[c])}
                          {c === "amount" && ri && (
                            <span className="sr-only">Issue: {ri.map((x) => x.message).join("; ")}</span>
                          )}
                        </td>
                      ))}
                      <td className="num">
                        {re ? (
                          <button
                            className="ev-link"
                            onClick={() =>
                              onRow(i, {
                                ...re,
                                coordinate_source: ev?.coordinate_source ?? "none",
                              } as Evidence)
                            }
                            aria-label={`Show row ${i + 1} on page ${re.page}`}
                          >
                            p.{re.page}
                          </button>
                        ) : (
                          "—"
                        )}
                        {ri && (
                          <span
                            className="row-flag"
                            role="img"
                            aria-label={`Row issue: ${ri.map((x) => x.message).join("; ")}`}
                            title={ri.map((x) => x.message).join("\n")}
                          >
                            <AlertTriangle size={14} aria-hidden />
                          </span>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          {[...rowIssues.entries()].length > 0 && (
            <IssueList issues={issues.filter((i) => typeof i.row === "number")} />
          )}
          <div className="field-actions">
            {field.review_status === "pending" && (
              <button
                className="btn btn-sm"
                disabled={!!disabledWhy || act.isPending}
                title={disabledWhy ?? undefined}
                onClick={() => act.mutate({ action: "accept" })}
              >
                <Check size={13} aria-hidden /> Accept rows
              </button>
            )}
            <button
              className="btn btn-sm"
              disabled={!!disabledWhy}
              title={disabledWhy ?? undefined}
              onClick={start}
            >
              <Pencil size={13} aria-hidden /> Edit rows
            </button>
            <span className="xs muted" style={{ alignSelf: "center" }}>
              {field.review_status === "pending"
                ? "Not reviewed"
                : field.review_status === "corrected"
                  ? "Corrected"
                  : "Accepted"}
            </span>
          </div>
        </>
      ) : (
        <form
          className="field-edit"
          onSubmit={(e) => {
            e.preventDefault();
            act.mutate({ action: "correct", value: draft, reason });
          }}
        >
          <div className="table-wrap" style={{ maxHeight: 360, overflowY: "auto" }}>
            <table className="table lines-table">
              <caption className="sr-only">Edit line items</caption>
              <thead>
                <tr>
                  {editCols.map((c) => (
                    <th key={c}>{LABEL[c] ?? c}</th>
                  ))}
                  <th>
                    <span className="sr-only">Remove</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {draft.map((r, i) => (
                  <tr key={i}>
                    {editCols.map((c) => (
                      <td key={c}>
                        <input
                          className="input input-sm"
                          aria-label={`Row ${i + 1} ${LABEL[c] ?? c}`}
                          value={r[c] ?? ""}
                          style={{ minWidth: c === "description" ? 160 : 70 }}
                          onChange={(e) =>
                            setDraft(draft.map((x, j) => (j === i ? { ...x, [c]: e.target.value } : x)))
                          }
                        />
                      </td>
                    ))}
                    <td>
                      <button
                        type="button"
                        className="btn btn-sm btn-ghost btn-icon"
                        aria-label={`Remove row ${i + 1}`}
                        onClick={() => setDraft(draft.filter((_, j) => j !== i))}
                      >
                        <Trash2 size={13} aria-hidden />
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <button
            type="button"
            className="btn btn-sm"
            style={{ alignSelf: "flex-start" }}
            onClick={() => setDraft([...draft, Object.fromEntries(editCols.map((c) => [c, ""]))])}
          >
            <Plus size={13} aria-hidden /> Add row
          </button>
          <div>
            <label className="field-label" htmlFor={`lr-${field.id}`}>
              Reason for the change
            </label>
            <input
              id={`lr-${field.id}`}
              className="input"
              value={reason}
              onChange={(e) => setReason(e.target.value)}
              maxLength={500}
            />
          </div>
          <div className="row">
            <button
              className="btn btn-primary btn-sm"
              type="submit"
              disabled={act.isPending || reason.trim().length < 3}
            >
              Save rows
            </button>
            <button className="btn btn-sm btn-ghost" type="button" onClick={() => setEditing(false)}>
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
                setEditing(false);
                onStale();
              }}
            >
              Load latest
            </button>
          )}
        </div>
      )}
    </div>
  );
}
