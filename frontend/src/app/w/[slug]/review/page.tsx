"use client";

import { useQuery } from "@tanstack/react-query";
import { Download } from "lucide-react";
import Link from "next/link";
import { useState } from "react";

import { PageHead } from "@/components/AppShell";
import DocumentTable from "@/components/DocumentTable";
import { Empty, ErrorState, Skeleton } from "@/components/States";
import { api, qs } from "@/lib/api";
import type { DocumentList } from "@/lib/types";
import { useWorkspace } from "@/lib/workspace";

export default function ReviewQueuePage() {
  const ws = useWorkspace();
  const [assignee, setAssignee] = useState<"any" | "me" | "none">("any");
  const q = useQuery({
    queryKey: ["documents", ws.slug, "review", assignee],
    queryFn: () => api.get<DocumentList>(`${ws.base}/review-queue${qs({ assignee })}`),
    refetchInterval: 15_000,
  });
  const items = q.data?.items ?? [];
  const blocked = items.filter((d) => d.status === "needs_review").length;
  const ready = items.filter((d) => d.status === "ready").length;

  return (
    <>
      <PageHead title="Review Queue">
        <Link className="btn" href={`/w/${ws.slug}/exports`}>
          <Download size={15} aria-hidden /> Export approved
        </Link>
      </PageHead>
      <div className="page-body">
        <p className="small muted" style={{ maxWidth: "80ch" }}>
          Ordered by priority, then by number of open issues, then oldest first. High priority is set
          automatically when a blocking validation error is found; reviewers can change it on the document.
        </p>
        <section className="panel">
          <div className="panel-head">
            <div className="segmented" role="group" aria-label="Assignee">
              {(
                [
                  ["any", "Everyone"],
                  ["me", "Assigned to me"],
                  ["none", "Unassigned"],
                ] as const
              ).map(([k, label]) => (
                <button key={k} aria-pressed={assignee === k} onClick={() => setAssignee(k)}>
                  {label}
                </button>
              ))}
            </div>
            <div className="spacer" />
            {q.data && (
              <span className="small muted">
                {blocked} need review · {ready} ready to approve
              </span>
            )}
          </div>
          {q.isPending ? (
            <Skeleton rows={6} />
          ) : q.error ? (
            <ErrorState error={q.error} onRetry={() => q.refetch()} />
          ) : items.length === 0 ? (
            <Empty title={assignee === "me" ? "Nothing is assigned to you" : "Nothing is waiting for review"}>
              New uploads appear here once the pipeline has extracted and validated them.
            </Empty>
          ) : (
            <DocumentTable docs={items} showPriority caption="Documents waiting for review" />
          )}
        </section>
      </div>
    </>
  );
}
