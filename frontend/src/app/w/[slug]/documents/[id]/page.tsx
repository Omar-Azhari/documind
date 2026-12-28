"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Download, Lock, RefreshCw, RotateCcw, Trash2 } from "lucide-react";
import Link from "next/link";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useMemo, useState } from "react";

import { PageHead } from "@/components/AppShell";
import { ConfirmDialog, Dialog } from "@/components/Dialog";
import { CommentsPanel, HistoryPanel } from "@/components/doc/ActivityPanels";
import ApprovalBar from "@/components/doc/ApprovalBar";
import FieldRow from "@/components/doc/FieldRow";
import LineItems from "@/components/doc/LineItems";
import PageViewer, { type Highlight } from "@/components/doc/PageViewer";
import SidePanel, { Thumbnails } from "@/components/doc/SidePanel";
import { IssueList, JobProgress, StatusBadge, stageLabel } from "@/components/Status";
import { ErrorState, Skeleton } from "@/components/States";
import { useToast } from "@/components/Toast";
import { ApiError, api, downloadSigned, errorMessage } from "@/lib/api";
import type {
  DocumentDetail,
  Evidence,
  Field,
  FieldActionOut,
  Issue,
  SettingsOut,
  TemplateOut,
} from "@/lib/types";
import { scrollIntoContainer } from "@/lib/format";
import { useWorkspace } from "@/lib/workspace";

type RightTab = "fields" | "history" | "comments";
type MobileTab = "document" | "fields" | "activity";

function Workstation() {
  const { id } = useParams<{ id: string }>();
  const search = useSearchParams();
  const router = useRouter();
  const ws = useWorkspace();
  const qc = useQueryClient();
  const { notify } = useToast();
  const key = useMemo(() => ["document", ws.slug, id], [ws.slug, id]);

  const q = useQuery({
    queryKey: key,
    queryFn: () => api.get<DocumentDetail>(`${ws.base}/documents/${id}`),
    refetchInterval: (query) => {
      const s = query.state.data?.status;
      return s === "queued" || s === "processing" ? 1500 : false;
    },
  });
  const settings = useQuery({
    queryKey: ["settings", ws.slug],
    queryFn: () => api.get<SettingsOut>(`${ws.base}/settings`),
    staleTime: 60_000,
  });
  const threshold = settings.data?.preferences.low_confidence_threshold ?? 0.6;
  const doc = q.data;

  // Deep link: ?page=3&hl=120-160 (citation) or ?field=total
  const initialPage = Number(search.get("page")) || 1;
  const hlParam = search.get("hl");
  const fieldParam = search.get("field");
  const [pageNo, setPageNo] = useState(initialPage);
  const [highlight, setHighlight] = useState<Highlight | null>(() => {
    if (!hlParam) return null;
    const [s, e] = hlParam.split("-").map(Number);
    return Number.isFinite(s) && Number.isFinite(e) && e > s
      ? {
          page: initialPage,
          start: s,
          end: e,
          label: search.get("label") ?? "cited passage",
          kind: "citation",
        }
      : null;
  });
  const [activeField, setActiveField] = useState<string | null>(fieldParam);
  const [activeRow, setActiveRow] = useState<number | null>(null);
  const [tab, setTab] = useState<RightTab>("fields");
  const [mobileTab, setMobileTab] = useState<MobileTab>(hlParam ? "document" : "fields");
  const [dialog, setDialog] = useState<"delete" | "reprocess" | null>(null);

  const focusField = useCallback((f: Field) => {
    const ev = f.evidence as Evidence | null;
    setActiveField(f.key);
    setActiveRow(null);
    if (ev) {
      setPageNo(ev.page);
      setHighlight({
        page: ev.page,
        start: ev.start,
        end: ev.end,
        boxes: ev.boxes,
        label: f.label,
        kind: "field",
      });
      setMobileTab("document");
    }
  }, []);

  // field deep link: once the document loads, focus that field's evidence
  const [didDeepLink, setDidDeepLink] = useState(false);
  if (doc && fieldParam && !didDeepLink) {
    setDidDeepLink(true);
    const f = doc.fields.find((x) => x.key === fieldParam);
    if (f) focusField(f);
  }
  useEffect(() => {
    if (!didDeepLink || !fieldParam) return;
    const t = setTimeout(() => scrollIntoContainer(document.getElementById(`field-${fieldParam}`)), 120);
    return () => clearTimeout(t);
  }, [didDeepLink, fieldParam]);

  const jumpToField = (k: string) => {
    setTab("fields");
    setMobileTab("fields");
    setActiveField(k);
    setTimeout(() => scrollIntoContainer(document.getElementById(`field-${k}`), true), 50);
  };

  const onFieldChanged = (out: FieldActionOut) => {
    qc.setQueryData<DocumentDetail>(key, (d) =>
      d
        ? {
            ...d,
            ...out.document,
            fields: d.fields.map((f) => (f.id === out.field.id ? out.field : f)),
            blockers: out.blockers,
          }
        : d,
    );
    qc.invalidateQueries({ queryKey: ["history", ws.slug, id] });
    qc.invalidateQueries({ queryKey: ["documents", ws.slug] });
  };
  const refresh = () => {
    qc.invalidateQueries({ queryKey: key });
    qc.invalidateQueries({ queryKey: ["documents", ws.slug] });
    qc.invalidateQueries({ queryKey: ["counts", ws.slug] });
  };

  const retry = useMutation({
    mutationFn: () => api.post(`${ws.base}/documents/${id}/retry`),
    onSuccess: () => {
      notify("Retry queued.");
      refresh();
    },
    onError: (e) => notify(errorMessage(e), "error"),
  });
  const del = useMutation({
    mutationFn: () => api.del(`${ws.base}/documents/${id}`),
    onSuccess: () => {
      notify("Document deleted with its pages, index entries and stored files.");
      refresh();
      router.replace(`/w/${ws.slug}/documents`);
    },
  });
  const download = useMutation({
    mutationFn: () => downloadSigned(`${ws.base}/documents/${id}/download`),
    onError: (e) => notify(errorMessage(e), "error"),
  });

  if (q.isPending) return <Skeleton rows={10} />;
  if (q.error) {
    if (q.error instanceof ApiError && q.error.status === 404)
      return (
        <div className="state">
          <h1>Document not found</h1>
          <p>It may have been deleted, or it belongs to a workspace you are not a member of.</p>
          <Link href={`/w/${ws.slug}/documents`}>Back to documents</Link>
        </div>
      );
    return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  }
  if (!doc) return null;

  const processing = doc.status === "queued" || doc.status === "processing";
  const locked =
    doc.status === "approved" || doc.status === "rejected"
      ? "Reopen the document to change fields."
      : processing
        ? "Wait for processing to finish."
        : null;
  const fields = doc.fields.filter((f) => f.value_type !== "table");
  const tables = doc.fields.filter((f) => f.value_type === "table");
  const docIssues = (doc.run?.document_issues ?? []) as Issue[];
  const job = doc.job;
  const reviewable = doc.fields.length > 0;

  const fieldsPanel = (
    <div className="fields-scroll">
      {processing && (
        <div className="notice" role="status" style={{ margin: 12 }}>
          <span className="notice-text">
            Processing: <JobProgress job={job} />
          </span>
        </div>
      )}
      {doc.status === "failed" && job && (
        <div className="notice notice-error" role="alert" style={{ margin: 12 }}>
          <div className="notice-text stack">
            <strong>Processing stopped at {stageLabel(job.current_stage) || "start"}</strong>
            <span className="small">
              {job.last_error ?? "Unknown error."} <span className="mono xs">({job.last_error_code})</span>
            </span>
            <span className="xs">
              {job.attempts} of {job.max_attempts} attempts used. Completed stages are kept; a retry resumes
              from the failed stage.
            </span>
            {ws.can("document.reprocess") && (
              <button
                className="btn btn-sm"
                style={{ alignSelf: "flex-start" }}
                onClick={() => retry.mutate()}
                disabled={retry.isPending}
              >
                <RotateCcw size={13} aria-hidden /> Retry processing
              </button>
            )}
          </div>
        </div>
      )}
      {docIssues.length > 0 && (
        <div style={{ padding: "12px 16px 0" }}>
          <h2 className="section-title">Document checks</h2>
          <IssueList issues={docIssues} />
        </div>
      )}
      {doc.doc_type === "policy" && !reviewable && !processing && (
        <div className="state" style={{ padding: 16 }}>
          <h3>Reference document</h3>
          <p>Policies are indexed for search and questions; no fields are extracted.</p>
          <Link href={`/w/${ws.slug}/search?q=&doc=${doc.id}`}>Ask about this policy</Link>
        </div>
      )}
      {doc.doc_type === "unknown" && !reviewable && !processing && doc.status !== "failed" && (
        <div className="state" style={{ padding: 16 }}>
          <h3>Type not recognised</h3>
          <p>No template matched. Set the document type in Details, then reprocess to extract fields.</p>
        </div>
      )}
      {fields.map((f) => (
        <FieldRow
          key={f.id}
          field={f}
          documentId={doc.id}
          currency={(doc.fields.find((x) => x.key === "currency")?.value as string) ?? null}
          locked={locked}
          active={activeField === f.key}
          onFocusEvidence={focusField}
          onChanged={onFieldChanged}
          onStale={refresh}
          threshold={threshold}
        />
      ))}
      {tables.map((f) => (
        <LineItems
          key={f.id}
          field={f}
          documentId={doc.id}
          locked={locked}
          activeRow={activeRow}
          onRow={(i, ev) => {
            setActiveField(f.key);
            setActiveRow(i);
            if (ev) {
              setPageNo(ev.page);
              setHighlight({
                page: ev.page,
                start: ev.start,
                end: ev.end,
                boxes: ev.boxes,
                label: `line ${i + 1}`,
                kind: "field",
              });
              setMobileTab("document");
            }
          }}
          onChanged={onFieldChanged}
          onStale={refresh}
          threshold={threshold}
        />
      ))}
      {reviewable && (
        <p className="xs muted" style={{ padding: "12px 16px 24px" }}>
          Scores are documented heuristics, not calibrated probabilities. Values below {threshold.toFixed(2)}{" "}
          are marked for a closer look.
        </p>
      )}
    </div>
  );

  return (
    <div className="doc-layout">
      <PageHead
        crumbs={
          <>
            <Link href={`/w/${ws.slug}/documents`}>Documents</Link> /
          </>
        }
        title={
          <span className="row" style={{ gap: 10, minWidth: 0 }}>
            <span className="truncate" data-testid="doc-title">
              {doc.title}
            </span>
            <StatusBadge status={doc.status} />
          </span>
        }
      >
        <button
          className="btn btn-sm"
          onClick={() => download.mutate()}
          disabled={download.isPending}
          title="Signed, short-lived link; downloads as an attachment"
        >
          <Download size={14} aria-hidden /> <span className="hide-mobile">Original</span>
        </button>
        {doc.status === "failed" && ws.can("document.reprocess") && (
          <button className="btn btn-sm" onClick={() => retry.mutate()} disabled={retry.isPending}>
            <RotateCcw size={14} aria-hidden /> Retry
          </button>
        )}
        <button
          className="btn btn-sm"
          onClick={() => setDialog("reprocess")}
          disabled={!ws.can("document.reprocess") || processing || doc.status === "approved"}
          title={
            !ws.can("document.reprocess")
              ? ws.why("document.reprocess")
              : doc.status === "approved"
                ? "Reopen before reprocessing"
                : processing
                  ? "Already processing"
                  : "Run extraction again with a template version"
          }
        >
          <RefreshCw size={14} aria-hidden /> <span className="hide-mobile">Reprocess</span>
        </button>
        <button
          className="btn btn-sm btn-danger"
          onClick={() => setDialog("delete")}
          disabled={!ws.can("document.delete")}
          title={ws.can("document.delete") ? "Delete document" : ws.why("document.delete")}
          aria-label="Delete document"
        >
          <Trash2 size={14} aria-hidden />
        </button>
      </PageHead>

      <div className="mobile-tabs show-mobile" role="tablist" aria-label="Document sections">
        {(
          [
            ["document", "Document"],
            ["fields", `Fields${doc.blockers.length ? ` (${doc.blockers.length})` : ""}`],
            ["activity", "Activity"],
          ] as const
        ).map(([k, label]) => (
          <button
            key={k}
            className="tab"
            role="tab"
            aria-selected={mobileTab === k}
            onClick={() => setMobileTab(k)}
          >
            {label}
          </button>
        ))}
      </div>

      <div className="workstation">
        <aside className="ws-col ws-left" aria-label="Pages and details" data-mobile-hidden="true">
          <Thumbnails doc={doc} pageNo={pageNo} onPage={(n) => setPageNo(n)} />
          <SidePanel doc={doc} onChanged={refresh} />
        </aside>
        <section
          className="ws-col ws-center"
          aria-label="Document page"
          data-mobile-hidden={mobileTab !== "document"}
        >
          {doc.pages.length ? (
            <PageViewer
              documentId={doc.id}
              pages={doc.pages}
              pageNo={Math.min(pageNo, doc.pages.length)}
              onPage={(n) => setPageNo(n)}
              highlight={highlight}
              docType={doc.doc_type}
            />
          ) : processing ? (
            <div className="state state-center">
              <h3>Reading the file</h3>
              <JobProgress job={job} />
            </div>
          ) : (
            <div className="state state-center">
              <h3>No pages to show</h3>
              <p>The file could not be parsed. See the pipeline status for the reason.</p>
            </div>
          )}
        </section>
        <section
          className="ws-col ws-right"
          aria-label="Extracted fields and review"
          data-mobile-hidden={mobileTab === "document"}
        >
          <div className="tabs hide-mobile" role="tablist" aria-label="Review panels">
            {(
              [
                ["fields", "Fields"],
                ["history", "History"],
                ["comments", `Comments${doc.comment_count ? ` (${doc.comment_count})` : ""}`],
              ] as const
            ).map(([k, label]) => (
              <button
                key={k}
                className="tab"
                role="tab"
                aria-selected={tab === k}
                onClick={() => setTab(k)}
                id={`tab-${k}`}
              >
                {label}
              </button>
            ))}
          </div>
          <div className="ws-right-body">
            {!ws.can("document.review") && (
              <p className="viewer-note" role="note">
                <Lock size={12} aria-hidden /> Read-only: {ws.why("document.review")}
              </p>
            )}
            {mobileTab === "activity" ? (
              <div className="show-mobile" style={{ padding: 12 }}>
                <SidePanel doc={doc} onChanged={refresh} />
                <h2 className="section-title" style={{ padding: "0 12px" }}>
                  History
                </h2>
                <HistoryPanel documentId={doc.id} revision={doc.revision} />
                <h2 className="section-title" style={{ padding: "0 12px" }}>
                  Comments
                </h2>
                <CommentsPanel documentId={doc.id} />
              </div>
            ) : null}
            <div
              className={mobileTab === "activity" ? "hide-mobile" : undefined}
              style={{ display: "contents" }}
            >
              {tab === "fields" && fieldsPanel}
              {tab === "history" && (
                <div className="fields-scroll">
                  <HistoryPanel documentId={doc.id} revision={doc.revision} />
                </div>
              )}
              {tab === "comments" && (
                <div className="fields-scroll">
                  <CommentsPanel documentId={doc.id} />
                </div>
              )}
            </div>
          </div>
          {reviewable && <ApprovalBar doc={doc} onDone={refresh} onJumpField={jumpToField} />}
        </section>
      </div>

      <ConfirmDialog
        open={dialog === "delete"}
        onClose={() => setDialog(null)}
        onConfirm={() => del.mutate()}
        title="Delete this document?"
        body={
          <p>
            This permanently removes every version, page image, extracted value and search index entry for{" "}
            <strong>{doc.title}</strong>. The audit log keeps a record that it was deleted. This cannot be
            undone.
          </p>
        }
        confirmLabel="Delete permanently"
        destructive
        typeToConfirm="delete"
        busy={del.isPending}
        error={del.error ? errorMessage(del.error) : null}
      />
      <ReprocessDialog
        open={dialog === "reprocess"}
        onClose={() => setDialog(null)}
        doc={doc}
        onDone={refresh}
      />
    </div>
  );
}

function ReprocessDialog({
  open,
  onClose,
  doc,
  onDone,
}: {
  open: boolean;
  onClose: () => void;
  doc: DocumentDetail;
  onDone: () => void;
}) {
  const ws = useWorkspace();
  const { notify } = useToast();
  const templates = useQuery({
    queryKey: ["templates", ws.slug],
    queryFn: () => api.get<TemplateOut[]>(`${ws.base}/templates`),
    enabled: open,
  });
  const tpl = templates.data?.find((t) => t.doc_type === doc.doc_type);
  const [version, setVersion] = useState("");
  const run = useMutation({
    mutationFn: () =>
      api.post(`${ws.base}/documents/${doc.id}/reprocess`, {
        template_version_id: version || null,
      }),
    onSuccess: () => {
      notify("Reprocessing queued. Previous extraction runs are kept for comparison.");
      onClose();
      onDone();
    },
  });
  useEffect(() => {
    if (!open) run.reset();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);
  return (
    <Dialog
      open={open}
      onClose={onClose}
      title="Reprocess document"
      footer={
        <>
          <button className="btn" onClick={onClose}>
            Cancel
          </button>
          <button
            className="btn btn-primary"
            onClick={() => run.mutate()}
            disabled={run.isPending || (!tpl && doc.doc_type !== "policy")}
          >
            {run.isPending ? "Queuing…" : "Reprocess"}
          </button>
        </>
      }
    >
      <p className="small">
        Runs classification, extraction, validation and indexing again on the stored file. Reviewer
        corrections on the current run are not carried over; the current run stays in history.
      </p>
      {tpl ? (
        <div>
          <label className="field-label" htmlFor="rp-version">
            Template version ({tpl.name})
          </label>
          <select
            id="rp-version"
            className="select"
            value={version}
            onChange={(e) => setVersion(e.target.value)}
          >
            <option value="">Current (v{tpl.current_version_no})</option>
            {tpl.versions.map((v) => (
              <option key={v.id} value={v.id}>
                v{v.version_no}
                {v.notes ? `: ${v.notes}` : ""}
              </option>
            ))}
          </select>
        </div>
      ) : (
        doc.doc_type !== "policy" && (
          <p className="hint">No template exists for this document type. Set the type first.</p>
        )
      )}
      {run.error && (
        <div className="form-error" role="alert">
          {errorMessage(run.error)}
        </div>
      )}
    </Dialog>
  );
}

export default function DocumentPage() {
  return (
    <Suspense fallback={<Skeleton rows={10} />}>
      <Workstation />
    </Suspense>
  );
}
