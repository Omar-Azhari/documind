"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { Empty, ErrorState, Skeleton } from "@/components/States";
import { api, errorMessage } from "@/lib/api";
import { formatDateTime, formatValue, isMoney } from "@/lib/format";
import type { CommentOut, HistoryEntry } from "@/lib/types";
import { useWorkspace } from "@/lib/workspace";

const ACTION: Record<string, string> = {
  correct: "corrected",
  accept: "accepted",
  reject: "rejected",
  reset: "reset",
  "document.uploaded": "uploaded the file",
  "document.approved": "approved the document",
  "document.rejected": "rejected the document",
  "document.reopened": "reopened the document",
  "document.updated": "updated document details",
  "document.reprocess_requested": "requested reprocessing",
  "document.download_link": "downloaded the original",
  "document.commented": "commented",
  "document.deleted": "deleted the document",
  "job.retried": "retried the pipeline",
};

function val(v: unknown): string {
  if (v === null || v === undefined) return "empty";
  if (isMoney(v)) return formatValue("money", v);
  if (Array.isArray(v)) return `${v.length} rows`;
  if (typeof v === "object") return JSON.stringify(v);
  return String(v);
}

export function HistoryPanel({ documentId, revision }: { documentId: string; revision: number }) {
  const ws = useWorkspace();
  const q = useQuery({
    queryKey: ["history", ws.slug, documentId, revision],
    queryFn: () => api.get<HistoryEntry[]>(`${ws.base}/documents/${documentId}/history`),
  });
  if (q.isPending) return <Skeleton rows={6} />;
  if (q.error) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  if (!q.data.length) return <Empty title="No activity yet" />;
  return (
    <ol className="history" data-testid="history">
      {q.data.map((h, i) => (
        <li key={i}>
          <span>
            <strong style={{ fontWeight: 500 }}>{h.actor?.display_name ?? "System"}</strong>{" "}
            {ACTION[h.action] ?? h.action.replaceAll(".", " ").replaceAll("_", " ")}
            {h.field_key && (
              <>
                {" "}
                <span className="mono xs">{h.field_key}</span>
              </>
            )}
          </span>
          {h.kind === "edit" && h.action === "correct" && (
            <span className="small">
              <span className="diff-old">{val(h.old_value)}</span> →{" "}
              <span className="diff-new">{val(h.new_value)}</span>
            </span>
          )}
          {h.reason && <span className="small">&ldquo;{h.reason}&rdquo;</span>}
          {h.kind === "audit" && h.action === "document.approved" && (
            <span className="xs muted mono">
              values sha256 {String((h.data as Record<string, unknown>).values_sha256 ?? "").slice(0, 16)}…
            </span>
          )}
          <span className="xs muted">{formatDateTime(h.at)}</span>
        </li>
      ))}
    </ol>
  );
}

export function CommentsPanel({ documentId }: { documentId: string }) {
  const ws = useWorkspace();
  const qc = useQueryClient();
  const [body, setBody] = useState("");
  const q = useQuery({
    queryKey: ["comments", ws.slug, documentId],
    queryFn: () => api.get<CommentOut[]>(`${ws.base}/documents/${documentId}/comments`),
  });
  const add = useMutation({
    mutationFn: () => api.post<CommentOut>(`${ws.base}/documents/${documentId}/comments`, { body }),
    onSuccess: () => {
      setBody("");
      qc.invalidateQueries({ queryKey: ["comments", ws.slug, documentId] });
    },
  });
  const allowed = ws.can("document.comment");
  return (
    <div className="stack" style={{ padding: 16 }}>
      {q.isPending ? (
        <Skeleton rows={3} />
      ) : q.error ? (
        <ErrorState error={q.error} onRetry={() => q.refetch()} />
      ) : q.data.length === 0 ? (
        <p className="small muted">No comments. Use comments to hand over context to the next reviewer.</p>
      ) : (
        <ol className="history" style={{ margin: "0 -16px" }}>
          {q.data.map((c) => (
            <li key={c.id}>
              <span>
                <strong style={{ fontWeight: 500 }}>{c.author?.display_name ?? "Former member"}</strong>{" "}
                <span className="xs muted">{formatDateTime(c.created_at)}</span>
              </span>
              <span style={{ whiteSpace: "pre-wrap" }}>{c.body}</span>
            </li>
          ))}
        </ol>
      )}
      <form
        className="stack"
        onSubmit={(e) => {
          e.preventDefault();
          if (body.trim()) add.mutate();
        }}
      >
        <label htmlFor="comment" className="field-label">
          Add a comment
        </label>
        <textarea
          id="comment"
          className="textarea"
          rows={3}
          maxLength={2000}
          value={body}
          disabled={!allowed}
          onChange={(e) => setBody(e.target.value)}
        />
        {!allowed && <p className="hint">{ws.why("document.comment")}</p>}
        {add.error && <p className="error-text">{errorMessage(add.error)}</p>}
        <button
          className="btn btn-sm"
          style={{ alignSelf: "flex-start" }}
          disabled={!allowed || !body.trim() || add.isPending}
        >
          Post comment
        </button>
      </form>
    </div>
  );
}
