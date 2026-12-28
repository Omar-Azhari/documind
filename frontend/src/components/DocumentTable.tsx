"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { ArrowDown, ArrowUp, RotateCcw } from "lucide-react";
import Link from "next/link";

import { api, errorMessage } from "@/lib/api";
import { DOC_TYPE_LABEL, formatDate, relativeTime } from "@/lib/format";
import type { DocumentSummary } from "@/lib/types";
import { useWorkspace } from "@/lib/workspace";

import { FlagSummary, JobProgress, StatusBadge } from "./Status";
import { useToast } from "./Toast";

export type SortKey = "created" | "updated" | "title" | "priority" | "flags" | "date";

function SortTh({
  label,
  k,
  sort,
  order,
  onSort,
  num = false,
  className,
}: {
  label: string;
  k: SortKey;
  sort?: SortKey;
  order?: "asc" | "desc";
  onSort?: (k: SortKey) => void;
  num?: boolean;
  className?: string;
}) {
  const cls = [num ? "num" : "", className ?? ""].join(" ").trim() || undefined;
  if (!onSort) return <th className={cls}>{label}</th>;
  const active = sort === k;
  return (
    <th className={cls} aria-sort={active ? (order === "asc" ? "ascending" : "descending") : "none"}>
      <button className="th-sort" onClick={() => onSort(k)} aria-current={active}>
        {label}
        {active &&
          (order === "asc" ? <ArrowUp size={12} aria-hidden /> : <ArrowDown size={12} aria-hidden />)}
      </button>
    </th>
  );
}

const PRIORITY = { 1: "High", 2: "Normal", 3: "Low" } as Record<number, string>;

export default function DocumentTable({
  docs,
  sort,
  order,
  onSort,
  showPriority = false,
  caption,
}: {
  docs: DocumentSummary[];
  sort?: SortKey;
  order?: "asc" | "desc";
  onSort?: (k: SortKey) => void;
  showPriority?: boolean;
  caption: string;
}) {
  const ws = useWorkspace();
  const qc = useQueryClient();
  const { notify } = useToast();
  const retry = useMutation({
    mutationFn: (id: string) => api.post(`${ws.base}/documents/${id}/retry`),
    onSuccess: () => {
      notify("Retry queued. The pipeline resumes after the last completed stage.");
      qc.invalidateQueries({ queryKey: ["documents", ws.slug] });
    },
    onError: (e) => notify(errorMessage(e), "error"),
  });

  return (
    <div className="table-wrap">
      <table className="table" data-testid="document-table">
        <caption className="sr-only">{caption}</caption>
        <thead>
          <tr>
            <SortTh label="Document" k="title" sort={sort} order={order} onSort={onSort} />
            <th className="col-wide">Type</th>
            <th className="num col-wide">Pages</th>
            <th>Stage</th>
            <SortTh label="Needs attention" k="flags" sort={sort} order={order} onSort={onSort} />
            {showPriority && (
              <SortTh label="Priority" k="priority" sort={sort} order={order} onSort={onSort} />
            )}
            <th className="col-wide">Assignee</th>
            <SortTh
              label="Doc date"
              k="date"
              sort={sort}
              order={order}
              onSort={onSort}
              className="col-wide"
            />
            <SortTh
              label="Uploaded"
              k="created"
              sort={sort}
              order={order}
              onSort={onSort}
              className="col-wide"
            />
          </tr>
        </thead>
        <tbody>
          {docs.map((d) => (
            <tr key={d.id}>
              <td style={{ maxWidth: 320 }}>
                <Link
                  href={`/w/${ws.slug}/documents/${d.id}`}
                  className="doc-link truncate"
                  style={{ display: "block" }}
                >
                  {d.title}
                </Link>
                {d.version_no && d.version_no > 1 && <span className="xs muted">version {d.version_no}</span>}
                <span className="xs muted show-narrow">
                  {DOC_TYPE_LABEL[d.doc_type] ?? d.doc_type}
                  {d.page_count ? ` · ${d.page_count} p.` : ""} · {relativeTime(d.created_at)}
                </span>
              </td>
              <td className="nowrap col-wide">{DOC_TYPE_LABEL[d.doc_type] ?? d.doc_type}</td>
              <td className="num col-wide">{d.page_count ?? "—"}</td>
              <td>
                <div className="stack" style={{ gap: 2 }}>
                  <StatusBadge status={d.status} />
                  <JobProgress job={d.job} />
                </div>
              </td>
              <td>
                <div className="row-wrap" style={{ gap: 6 }}>
                  <FlagSummary flags={d.flags} />
                  {d.low_confidence_fields > 0 && (
                    <span className="xs muted nowrap">
                      {d.low_confidence_fields} low-score field{d.low_confidence_fields > 1 ? "s" : ""}
                    </span>
                  )}
                  {d.status === "failed" && ws.can("document.reprocess") && (
                    <button
                      className="btn btn-sm"
                      onClick={() => retry.mutate(d.id)}
                      disabled={retry.isPending}
                      aria-label={`Retry processing ${d.title}`}
                    >
                      <RotateCcw size={13} aria-hidden /> Retry
                    </button>
                  )}
                </div>
              </td>
              {showPriority && <td className="nowrap">{PRIORITY[d.priority] ?? d.priority}</td>}
              <td className="nowrap col-wide">
                {d.assignee?.display_name ?? <span className="muted">Unassigned</span>}
              </td>
              <td className="nowrap col-wide">{formatDate(d.document_date)}</td>
              <td className="nowrap col-wide" title={d.created_at}>
                {relativeTime(d.created_at)}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
