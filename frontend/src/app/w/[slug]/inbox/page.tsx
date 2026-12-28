"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useState } from "react";

import { PageHead } from "@/components/AppShell";
import DocumentTable from "@/components/DocumentTable";
import { STATUS_LABEL } from "@/components/Status";
import { Empty, ErrorState, Skeleton } from "@/components/States";
import UploadPanel from "@/components/UploadPanel";
import { api, qs } from "@/lib/api";
import { DOC_TYPE_LABEL } from "@/lib/format";
import type { DocumentList } from "@/lib/types";
import { useWorkspace } from "@/lib/workspace";

const OPEN = ["queued", "processing", "failed", "needs_review", "ready"];

export default function InboxPage() {
  const ws = useWorkspace();
  const [status, setStatus] = useState<string | null>(null);
  const [docType, setDocType] = useState("");
  const statuses = status ? [status] : OPEN;
  const q = useQuery({
    queryKey: ["documents", ws.slug, "inbox", statuses, docType],
    queryFn: () =>
      api.get<DocumentList>(
        `${ws.base}/documents${qs({ status: statuses, doc_type: docType ? [docType] : [], page_size: 50, sort: "created" })}`,
      ),
    // poll only while something is moving through the pipeline
    refetchInterval: (query) =>
      query.state.data?.items.some((d) => d.status === "queued" || d.status === "processing") ? 2000 : 15_000,
  });
  const counts = q.data?.counts ?? {};
  const openTotal = OPEN.reduce((n, s) => n + (counts[s] ?? 0), 0);

  return (
    <>
      <PageHead title="Inbox">
        <span className="small muted">Uploads and work in progress</span>
      </PageHead>
      <div className="page-body">
        <UploadPanel />
        <section className="panel" aria-labelledby="queue-title">
          <div className="panel-head">
            <h2 id="queue-title">Queue</h2>
            <div className="row-wrap" role="group" aria-label="Filter by stage">
              <button className="chip" aria-pressed={status === null} onClick={() => setStatus(null)}>
                All open <span className="count">{q.isLoading ? "–" : openTotal}</span>
              </button>
              {OPEN.map((s) => (
                <button
                  key={s}
                  className="chip"
                  aria-pressed={status === s}
                  onClick={() => setStatus(status === s ? null : s)}
                >
                  {STATUS_LABEL[s]} <span className="count">{q.isLoading ? "–" : (counts[s] ?? 0)}</span>
                </button>
              ))}
            </div>
            <div className="spacer" />
            <label htmlFor="inbox-type" className="sr-only">
              Document type
            </label>
            <select
              id="inbox-type"
              className="select select-sm"
              style={{ width: "auto" }}
              value={docType}
              onChange={(e) => setDocType(e.target.value)}
            >
              <option value="">All types</option>
              {Object.entries(DOC_TYPE_LABEL).map(([k, v]) => (
                <option key={k} value={k}>
                  {v}
                </option>
              ))}
            </select>
          </div>
          {q.isPending ? (
            <Skeleton rows={6} />
          ) : q.error ? (
            <ErrorState error={q.error} onRetry={() => q.refetch()} />
          ) : q.data.items.length === 0 ? (
            <Empty title={status ? `Nothing is ${STATUS_LABEL[status].toLowerCase()}` : "The inbox is clear"}>
              Approved documents and indexed policies live in{" "}
              <Link href={`/w/${ws.slug}/documents`}>Documents</Link>.
            </Empty>
          ) : (
            <DocumentTable docs={q.data.items} caption="Documents in the inbox" />
          )}
          {q.data && q.data.total > q.data.items.length && (
            <div className="pager">
              Showing the newest {q.data.items.length} of {q.data.total}.{" "}
              <Link href={`/w/${ws.slug}/documents`}>See all documents</Link>
            </div>
          )}
        </section>
      </div>
    </>
  );
}
