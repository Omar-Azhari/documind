"use client";

import { useMutation } from "@tanstack/react-query";
import { BadgeCheck, RotateCcw, XCircle } from "lucide-react";
import Link from "next/link";
import { useState } from "react";

import { ConfirmDialog } from "@/components/Dialog";
import { useToast } from "@/components/Toast";
import { ApiError, api, errorMessage } from "@/lib/api";
import { formatDateTime } from "@/lib/format";
import type { DocumentDetail } from "@/lib/types";
import { useWorkspace } from "@/lib/workspace";

export default function ApprovalBar({
  doc,
  onDone,
  onJumpField,
}: {
  doc: DocumentDetail;
  onDone: () => void;
  onJumpField: (key: string) => void;
}) {
  const ws = useWorkspace();
  const { notify } = useToast();
  const [dialog, setDialog] = useState<"approve" | "reject" | "reopen" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const pendingFields = doc.fields.filter((f) => f.review_status === "pending" && f.value !== null).length;

  const act = useMutation({
    mutationFn: ({ kind, reason }: { kind: "approve" | "reject" | "reopen"; reason: string }) =>
      api.post(`${ws.base}/documents/${doc.id}/${kind}`, {
        expected_revision: doc.revision,
        ...(kind === "approve" ? { accept_remaining: true } : { reason: reason || null }),
      }),
    onSuccess: (_, v) => {
      setDialog(null);
      setError(null);
      notify(
        v.kind === "approve"
          ? "Document approved. It is now included in exports."
          : v.kind === "reject"
            ? "Document rejected."
            : "Document reopened for review.",
      );
      onDone();
    },
    onError: (e) => {
      if (e instanceof ApiError && e.code === "stale_revision") {
        setError(
          "Someone changed this document while you were reviewing. Close this dialog to load the latest version, then check again.",
        );
        onDone();
      } else setError(errorMessage(e));
    },
  });

  if (!["needs_review", "ready", "approved", "rejected"].includes(doc.status)) return null;
  const canApprove = ws.can("document.approve");

  if (doc.status === "approved" || doc.status === "rejected") {
    return (
      <div className="approval-bar">
        <div className="small" style={{ flex: 1 }}>
          <strong style={{ fontWeight: 600 }}>{doc.status === "approved" ? "Approved" : "Rejected"}</strong>
          {doc.approved_by && ` by ${doc.approved_by.display_name}`}
          {doc.approved_at && ` · ${formatDateTime(doc.approved_at)}`}
          {doc.status === "approved" && (
            <>
              {" · "}
              <Link href={`/w/${ws.slug}/exports`}>Export</Link>
            </>
          )}
        </div>
        <button
          className="btn btn-sm"
          disabled={!canApprove}
          title={canApprove ? undefined : ws.why("document.approve")}
          onClick={() => setDialog("reopen")}
        >
          <RotateCcw size={13} aria-hidden /> Reopen
        </button>
        <ConfirmDialog
          open={dialog === "reopen"}
          onClose={() => {
            setDialog(null);
            setError(null);
          }}
          onConfirm={(reason) => act.mutate({ kind: "reopen", reason })}
          title="Reopen for review?"
          body={<p>The document leaves exports until it is approved again. Field reviews are kept.</p>}
          confirmLabel="Reopen"
          requireReason
          busy={act.isPending}
          error={error}
        />
      </div>
    );
  }

  // "not_reviewed" only means a required field is still pending: approving accepts it as extracted, so it does not
  // block. Every other code is a validation error that the API will refuse to approve.
  const blockers = doc.blockers.filter((b) => b.code !== "not_reviewed");
  return (
    <div className="approval-bar" data-testid="approval-bar">
      <div style={{ flex: 1, minWidth: 0 }}>
        {blockers.length ? (
          <>
            <div className="small" style={{ fontWeight: 600, color: "var(--destructive)" }}>
              {blockers.length === 1 ? "1 issue blocks approval" : `${blockers.length} issues block approval`}
            </div>
            <ul className="xs" style={{ margin: "2px 0 0", paddingLeft: 16 }} data-testid="blockers">
              {blockers.slice(0, 3).map((b, i) => (
                <li key={i}>
                  {b.message}{" "}
                  {b.field && (
                    <button className="ev-link" onClick={() => onJumpField(b.field as string)}>
                      Go to field
                    </button>
                  )}
                </li>
              ))}
              {blockers.length > 3 && <li>and {blockers.length - 3} more</li>}
            </ul>
          </>
        ) : (
          <div className="small">
            <strong style={{ fontWeight: 600, color: "var(--positive)" }}>Ready to approve.</strong>{" "}
            {pendingFields > 0
              ? `${pendingFields} unreviewed field${pendingFields > 1 ? "s" : ""} will be accepted as extracted.`
              : "All fields reviewed."}
          </div>
        )}
      </div>
      <button
        className="btn btn-sm btn-ghost"
        disabled={!canApprove}
        title={canApprove ? "Reject the whole document" : ws.why("document.approve")}
        onClick={() => setDialog("reject")}
      >
        <XCircle size={13} aria-hidden /> Reject
      </button>
      <button
        className="btn btn-primary btn-sm"
        disabled={!canApprove || blockers.length > 0}
        title={
          !canApprove
            ? ws.why("document.approve")
            : blockers.length
              ? "Resolve the blocking issues first"
              : undefined
        }
        onClick={() => setDialog("approve")}
        data-testid="approve-button"
      >
        <BadgeCheck size={14} aria-hidden /> Approve
      </button>
      <ConfirmDialog
        open={dialog === "approve"}
        onClose={() => {
          setDialog(null);
          setError(null);
        }}
        onConfirm={() => act.mutate({ kind: "approve", reason: "" })}
        title="Approve this document?"
        body={
          <div className="stack">
            <p>Approved values become the exported record. The values are fingerprinted in the audit log.</p>
            {pendingFields > 0 && (
              <p className="small muted">
                {pendingFields} field{pendingFields > 1 ? "s" : ""} you have not reviewed will be accepted
                with the extracted value.
              </p>
            )}
          </div>
        }
        confirmLabel="Approve"
        busy={act.isPending}
        error={error}
      />
      <ConfirmDialog
        open={dialog === "reject"}
        onClose={() => {
          setDialog(null);
          setError(null);
        }}
        onConfirm={(reason) => act.mutate({ kind: "reject", reason })}
        title="Reject this document?"
        body={<p>Rejected documents are never exported. You can reopen it later.</p>}
        confirmLabel="Reject document"
        destructive
        requireReason
        busy={act.isPending}
        error={error}
      />
    </div>
  );
}
