"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { CheckCircle2, CircleDashed, XCircle } from "lucide-react";
import { useState } from "react";

import { stageLabel } from "@/components/Status";
import { useToast } from "@/components/Toast";
import { ApiError, api, errorMessage } from "@/lib/api";
import { DOC_TYPE_LABEL, formatBytes, formatDate, formatDateTime, formatMs } from "@/lib/format";
import type { DocumentDetail, Member } from "@/lib/types";
import { useWorkspace } from "@/lib/workspace";

export function Thumbnails({
  doc,
  pageNo,
  onPage,
}: {
  doc: DocumentDetail;
  pageNo: number;
  onPage: (n: number) => void;
}) {
  const ws = useWorkspace();
  if (!doc.pages.length) return null;
  return (
    <ol className="thumbs" aria-label="Pages">
      {doc.pages.map((p) => (
        <li key={p.page_no}>
          <button
            className="thumb"
            aria-current={p.page_no === pageNo ? "page" : undefined}
            onClick={() => onPage(p.page_no)}
            aria-label={`Page ${p.page_no}`}
          >
            {p.has_image ? (
              // eslint-disable-next-line @next/next/no-img-element
              <img
                src={`${ws.base}/documents/${doc.id}/pages/${p.page_no}/image?thumb=true`}
                alt=""
                loading="lazy"
              />
            ) : (
              <span className="thumb-text" aria-hidden>
                Text
              </span>
            )}
            <span className="thumb-label">
              <span>{p.page_no}</span>
            </span>
          </button>
        </li>
      ))}
    </ol>
  );
}

export function PipelineStages({ doc }: { doc: DocumentDetail }) {
  const job = doc.jobs.find((j) => j.kind === "process") ?? doc.job;
  if (!job) return <p className="xs muted">No processing job.</p>;
  const attempts = job.stage_attempts ?? [];
  return (
    <ol className="stage-list">
      {job.stages.map((s) => {
        const done = job.completed_stages.includes(s);
        const mine = attempts.filter((a) => a.stage === s);
        const last = mine[mine.length - 1];
        const failed = !done && last?.status === "failed";
        const running = !done && job.current_stage === s && job.status === "running";
        const Icon = done ? CheckCircle2 : failed ? XCircle : CircleDashed;
        return (
          <li key={s} data-state={done ? "done" : failed ? "failed" : running ? "running" : "pending"}>
            <Icon size={13} aria-hidden />
            <span style={{ flex: 1 }}>
              {stageLabel(s)}
              <span className="sr-only">
                {done ? " complete" : failed ? " failed" : running ? " running" : " pending"}
              </span>
              {mine.length > 1 && <span className="muted"> · {mine.length} attempts</span>}
            </span>
            {last?.duration_ms != null && done && (
              <span className="muted mono">{formatMs(last.duration_ms)}</span>
            )}
          </li>
        );
      })}
    </ol>
  );
}

function Assign({ doc, onDone }: { doc: DocumentDetail; onDone: () => void }) {
  const ws = useWorkspace();
  const { notify } = useToast();
  const allowed = ws.can("document.assign");
  const members = useQuery({
    queryKey: ["members", ws.slug],
    queryFn: () => api.get<Member[]>(`${ws.base}/members`),
    enabled: allowed,
    staleTime: 60_000,
  });
  const patch = useMutation({
    mutationFn: (body: Record<string, unknown>) =>
      api.patch(`${ws.base}/documents/${doc.id}`, { expected_revision: doc.revision, ...body }),
    onSuccess: onDone,
    onError: (e) => {
      notify(
        e instanceof ApiError && e.code === "stale_revision"
          ? "The document changed; showing the latest."
          : errorMessage(e),
        "error",
      );
      onDone();
    },
  });
  const reviewers = (members.data ?? []).filter((m) => m.role !== "viewer");
  return (
    <>
      <div>
        <label className="field-label" htmlFor="assignee">
          Assignee
        </label>
        <select
          id="assignee"
          className="select select-sm"
          disabled={!allowed || patch.isPending}
          title={allowed ? undefined : ws.why("document.assign")}
          value={doc.assignee?.id ?? ""}
          onChange={(e) =>
            patch.mutate(e.target.value ? { assignee_id: e.target.value } : { clear_assignee: true })
          }
        >
          <option value="">Unassigned</option>
          {doc.assignee && !reviewers.some((m) => m.user_id === doc.assignee?.id) && (
            <option value={doc.assignee.id}>{doc.assignee.display_name}</option>
          )}
          {reviewers.map((m) => (
            <option key={m.user_id} value={m.user_id}>
              {m.display_name}
            </option>
          ))}
        </select>
      </div>
      <div>
        <label className="field-label" htmlFor="priority">
          Priority
        </label>
        <select
          id="priority"
          className="select select-sm"
          disabled={!allowed || patch.isPending}
          value={doc.priority}
          onChange={(e) => patch.mutate({ priority: Number(e.target.value) })}
        >
          <option value={1}>High</option>
          <option value={2}>Normal</option>
          <option value={3}>Low</option>
        </select>
      </div>
      <div>
        <label className="field-label" htmlFor="doctype">
          Document type
        </label>
        <select
          id="doctype"
          className="select select-sm"
          disabled={!ws.can("document.review") || patch.isPending}
          value={doc.doc_type}
          onChange={(e) => patch.mutate({ doc_type: e.target.value })}
        >
          {Object.entries(DOC_TYPE_LABEL).map(([k, v]) => (
            <option key={k} value={k}>
              {v}
            </option>
          ))}
        </select>
        <p className="hint">
          {doc.doc_type_source === "user" ? "Set by a reviewer." : "Set by the classifier."} Changing it does
          not re-extract; use Reprocess.
        </p>
      </div>
    </>
  );
}

export default function SidePanel({ doc, onChanged }: { doc: DocumentDetail; onChanged: () => void }) {
  const version = doc.versions[0];
  const cls = doc.classification as { confidence?: number; method?: string; margin?: number };
  const [showAll, setShowAll] = useState(false);
  return (
    <div className="stack-lg">
      <section className="stack" aria-labelledby="meta-h">
        <h2 id="meta-h" className="section-title">
          Details
        </h2>
        <dl className="kv kv-compact">
          <dt>Type</dt>
          <dd>
            {DOC_TYPE_LABEL[doc.doc_type] ?? doc.doc_type}
            {typeof cls.confidence === "number" && doc.doc_type_source !== "user" && (
              <span
                className="muted xs"
                title={`Keyword rules (${cls.method ?? "rules"}); heuristic, uncalibrated`}
              >
                {" "}
                · rule score {cls.confidence.toFixed(2)}
              </span>
            )}
          </dd>
          <dt>Doc date</dt>
          <dd>{formatDate(doc.document_date)}</dd>
          <dt>Pages</dt>
          <dd>{doc.page_count ?? "—"}</dd>
          {version && (
            <>
              <dt>File</dt>
              <dd className="truncate" title={version.original_filename}>
                {version.original_filename}
              </dd>
              <dt>Size</dt>
              <dd>{formatBytes(version.size_bytes)}</dd>
              <dt>Version</dt>
              <dd>
                {version.version_no} of {doc.versions.length}
              </dd>
              <dt>SHA-256</dt>
              <dd className="mono xs truncate" title={version.checksum_sha256}>
                {version.checksum_sha256.slice(0, 12)}…
              </dd>
            </>
          )}
          <dt>Uploaded</dt>
          <dd>
            {formatDateTime(doc.created_at)}
            {doc.uploaded_by && <span className="muted"> · {doc.uploaded_by.display_name}</span>}
          </dd>
        </dl>
      </section>
      <section className="stack" aria-labelledby="work-h">
        <h2 id="work-h" className="section-title">
          Work
        </h2>
        <Assign doc={doc} onDone={onChanged} />
      </section>
      <section className="stack" aria-labelledby="pipe-h">
        <h2 id="pipe-h" className="section-title">
          Pipeline
        </h2>
        <PipelineStages doc={doc} />
        {doc.run && (
          <p className="xs muted">
            Extracted by <span className="mono">{doc.run.provider}</span>
            {doc.run.template_version_no && <> with template v{doc.run.template_version_no}</>}
            {doc.run.duration_ms != null && <> in {formatMs(doc.run.duration_ms)}</>}.
          </p>
        )}
      </section>
      {doc.versions.length > 1 && (
        <section className="stack" aria-labelledby="ver-h">
          <h2 id="ver-h" className="section-title">
            Versions
          </h2>
          <ol className="stack xs" style={{ margin: 0, paddingLeft: 16 }}>
            {(showAll ? doc.versions : doc.versions.slice(0, 3)).map((v) => (
              <li key={v.id}>
                v{v.version_no} · {formatDateTime(v.created_at)} ·{" "}
                <span className="mono">{v.checksum_sha256.slice(0, 8)}</span>
              </li>
            ))}
          </ol>
          {doc.versions.length > 3 && !showAll && (
            <button className="btn btn-ghost btn-sm" onClick={() => setShowAll(true)}>
              Show all
            </button>
          )}
        </section>
      )}
    </div>
  );
}
