"use client";

import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { Download } from "lucide-react";
import Link from "next/link";
import { useState } from "react";

import { PageHead } from "@/components/AppShell";
import DocumentTable, { type SortKey } from "@/components/DocumentTable";
import { STATUS_LABEL } from "@/components/Status";
import { Empty, ErrorState, Skeleton } from "@/components/States";
import { api, qs } from "@/lib/api";
import { DOC_TYPE_LABEL } from "@/lib/format";
import type { DocumentList } from "@/lib/types";
import { useWorkspace } from "@/lib/workspace";

const PAGE_SIZE = 25;

export default function DocumentsPage() {
  const ws = useWorkspace();
  const [status, setStatus] = useState("");
  const [docType, setDocType] = useState("");
  const [query, setQuery] = useState("");
  const [sort, setSort] = useState<SortKey>("created");
  const [order, setOrder] = useState<"asc" | "desc">("desc");
  const [page, setPage] = useState(1);

  const q = useQuery({
    queryKey: ["documents", ws.slug, "all", status, docType, query, sort, order, page],
    queryFn: () =>
      api.get<DocumentList>(
        `${ws.base}/documents${qs({
          status: status ? [status] : [],
          doc_type: docType ? [docType] : [],
          q: query.trim() || undefined,
          sort,
          order,
          page,
          page_size: PAGE_SIZE,
        })}`,
      ),
    placeholderData: keepPreviousData,
    refetchInterval: (query) =>
      query.state.data?.items.some((d) => d.status === "queued" || d.status === "processing") ? 2000 : false,
  });
  const onSort = (k: SortKey) => {
    if (k === sort) setOrder(order === "asc" ? "desc" : "asc");
    else {
      setSort(k);
      setOrder(k === "title" ? "asc" : "desc");
    }
    setPage(1);
  };
  const pages = q.data ? Math.max(1, Math.ceil(q.data.total / PAGE_SIZE)) : 1;

  return (
    <>
      <PageHead title="Documents">
        <Link className="btn" href={`/w/${ws.slug}/exports`}>
          <Download size={15} aria-hidden /> Export approved
        </Link>
      </PageHead>
      <div className="page-body">
        <section className="panel">
          <div className="panel-head">
            <label htmlFor="doc-q" className="sr-only">
              Filter by title
            </label>
            <input
              id="doc-q"
              className="input input-sm"
              style={{ maxWidth: 260 }}
              placeholder="Filter by file name"
              value={query}
              onChange={(e) => {
                setQuery(e.target.value);
                setPage(1);
              }}
            />
            <label htmlFor="doc-status" className="sr-only">
              Status
            </label>
            <select
              id="doc-status"
              className="select select-sm"
              style={{ width: "auto" }}
              value={status}
              onChange={(e) => {
                setStatus(e.target.value);
                setPage(1);
              }}
            >
              <option value="">All statuses</option>
              {Object.entries(STATUS_LABEL).map(([k, v]) => (
                <option key={k} value={k}>
                  {v} ({q.data?.counts[k] ?? 0})
                </option>
              ))}
            </select>
            <label htmlFor="doc-type" className="sr-only">
              Type
            </label>
            <select
              id="doc-type"
              className="select select-sm"
              style={{ width: "auto" }}
              value={docType}
              onChange={(e) => {
                setDocType(e.target.value);
                setPage(1);
              }}
            >
              <option value="">All types</option>
              {Object.entries(DOC_TYPE_LABEL).map(([k, v]) => (
                <option key={k} value={k}>
                  {v}
                </option>
              ))}
            </select>
            <div className="spacer" />
            {q.data && (
              <span className="small muted">
                {q.data.total} document{q.data.total === 1 ? "" : "s"}
              </span>
            )}
          </div>
          {q.isPending ? (
            <Skeleton rows={8} />
          ) : q.error ? (
            <ErrorState error={q.error} onRetry={() => q.refetch()} />
          ) : q.data.items.length === 0 ? (
            <Empty title="No documents match these filters">
              {status || docType || query ? (
                <button
                  className="btn btn-sm"
                  onClick={() => {
                    setStatus("");
                    setDocType("");
                    setQuery("");
                  }}
                >
                  Clear filters
                </button>
              ) : (
                <>
                  Upload files from the <Link href={`/w/${ws.slug}/inbox`}>Inbox</Link>.
                </>
              )}
            </Empty>
          ) : (
            <DocumentTable
              docs={q.data.items}
              sort={sort}
              order={order}
              onSort={onSort}
              caption="All documents"
            />
          )}
          {q.data && q.data.total > PAGE_SIZE && (
            <nav className="pager" aria-label="Pagination">
              <button className="btn btn-sm" disabled={page <= 1} onClick={() => setPage(page - 1)}>
                Previous
              </button>
              <span>
                Page {page} of {pages}
              </span>
              <button className="btn btn-sm" disabled={page >= pages} onClick={() => setPage(page + 1)}>
                Next
              </button>
            </nav>
          )}
        </section>
      </div>
    </>
  );
}
