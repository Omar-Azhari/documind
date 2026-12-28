"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, CopyCheck, FilePlus2, Upload, XCircle } from "lucide-react";
import Link from "next/link";
import { useRef, useState } from "react";

import { api, errorMessage } from "@/lib/api";
import type { SettingsOut, UploadOut } from "@/lib/types";
import { useWorkspace } from "@/lib/workspace";

type Sample = { key: string; file: string; category: string; doc_type: string; description: string };

export default function UploadPanel() {
  const ws = useWorkspace();
  const qc = useQueryClient();
  const input = useRef<HTMLInputElement>(null);
  const [drag, setDrag] = useState(false);
  const [policy, setPolicy] = useState<"skip" | "new_version">("skip");
  const [result, setResult] = useState<UploadOut | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [sample, setSample] = useState("");
  const allowed = ws.can("document.upload");
  const settings = useQuery({
    queryKey: ["settings", ws.slug],
    queryFn: () => api.get<SettingsOut>(`${ws.base}/settings`),
    staleTime: 60_000,
  });
  const samples = useQuery({
    queryKey: ["samples", ws.slug],
    queryFn: () => api.get<Sample[]>(`${ws.base}/samples`),
    staleTime: 300_000,
    enabled: allowed,
  });
  const limits = settings.data?.limits;

  const done = (r: UploadOut) => {
    setResult(r);
    setError(null);
    qc.invalidateQueries({ queryKey: ["documents", ws.slug] });
    qc.invalidateQueries({ queryKey: ["counts", ws.slug] });
  };
  const upload = useMutation({
    mutationFn: (files: File[]) => {
      const form = new FormData();
      files.forEach((f) => form.append("files", f, f.name));
      form.append("duplicate_policy", policy);
      return api.upload<UploadOut>(`${ws.base}/documents`, form);
    },
    onSuccess: done,
    onError: (e) => setError(errorMessage(e)),
  });
  const addSample = useMutation({
    mutationFn: (key: string) =>
      api.post<UploadOut>(`${ws.base}/samples`, { keys: [key], duplicate_policy: policy }),
    onSuccess: (r) => {
      done(r);
      setSample("");
    },
    onError: (e) => setError(errorMessage(e)),
  });

  const pick = (list: FileList | null) => {
    if (!list || !list.length) return;
    const files = Array.from(list);
    if (limits && files.length > limits.upload_max_files) {
      setError(`Choose at most ${limits.upload_max_files} files at a time.`);
      return;
    }
    upload.mutate(files);
  };

  if (!allowed) {
    return (
      <div className="notice" role="note">
        <Upload size={16} aria-hidden />
        <span className="notice-text">Uploading is not available. {ws.why("document.upload")}</span>
      </div>
    );
  }

  return (
    <section className="stack" aria-labelledby="upload-title">
      <h2 id="upload-title" className="sr-only">
        Upload documents
      </h2>
      <div
        className="dropzone"
        data-active={drag}
        onDragOver={(e) => {
          e.preventDefault();
          setDrag(true);
        }}
        onDragLeave={() => setDrag(false)}
        onDrop={(e) => {
          e.preventDefault();
          setDrag(false);
          pick(e.dataTransfer.files);
        }}
      >
        <Upload size={20} aria-hidden color="var(--text-muted)" />
        <div className="dropzone-text">
          <div style={{ fontWeight: 500 }}>Drop PDF or text files, or choose files</div>
          <div className="xs muted">
            {limits
              ? `Up to ${limits.upload_max_files} files, ${limits.upload_max_mb} MB and ${limits.pdf_max_pages} pages each. `
              : ""}
            Encrypted, damaged or unsupported files are rejected with a reason. Use synthetic documents only.
          </div>
        </div>
        <div className="row-wrap">
          <label className="sr-only" htmlFor="dup-policy">
            When a file was uploaded before
          </label>
          <select
            id="dup-policy"
            className="select select-sm"
            style={{ width: "auto" }}
            value={policy}
            onChange={(e) => setPolicy(e.target.value as "skip" | "new_version")}
          >
            <option value="skip">Skip exact duplicates</option>
            <option value="new_version">Add duplicates as new version</option>
          </select>
          <input
            ref={input}
            type="file"
            multiple
            accept=".pdf,.txt,application/pdf,text/plain"
            className="sr-only"
            id="file-input"
            data-testid="file-input"
            onChange={(e) => {
              pick(e.target.files);
              e.target.value = "";
            }}
          />
          <button
            className="btn btn-primary"
            onClick={() => input.current?.click()}
            disabled={upload.isPending}
          >
            <FilePlus2 size={15} aria-hidden />
            {upload.isPending ? "Uploading…" : "Choose files"}
          </button>
        </div>
      </div>
      {samples.data && samples.data.length > 0 && (
        <div className="row-wrap small">
          <label htmlFor="sample" className="muted">
            Or add a synthetic sample:
          </label>
          <select
            id="sample"
            className="select select-sm"
            style={{ width: "auto", maxWidth: 360 }}
            value={sample}
            onChange={(e) => setSample(e.target.value)}
          >
            <option value="">Choose a sample document…</option>
            {samples.data.map((s) => (
              <option key={s.key} value={s.key}>
                {s.file}: {s.description}
              </option>
            ))}
          </select>
          <button
            className="btn btn-sm"
            disabled={!sample || addSample.isPending}
            onClick={() => addSample.mutate(sample)}
          >
            Add sample
          </button>
        </div>
      )}
      {error && (
        <div className="form-error" role="alert">
          {error}
        </div>
      )}
      {result && (
        <div className="panel" role="status" aria-live="polite">
          <div className="panel-head">
            <h3>Upload result</h3>
            <span className="small muted">
              {result.accepted} accepted · {result.duplicates} duplicate · {result.rejected} rejected
            </span>
            <div className="spacer" />
            <button className="btn btn-ghost btn-sm" onClick={() => setResult(null)}>
              Dismiss
            </button>
          </div>
          <ul className="upload-results" style={{ padding: "0 16px 4px" }}>
            {result.results.map((r, i) => (
              <li key={`${r.filename}-${i}`}>
                {r.status === "accepted" && <CheckCircle2 size={14} aria-hidden color="var(--positive)" />}
                {r.status === "duplicate" && <CopyCheck size={14} aria-hidden color="var(--text-muted)" />}
                {r.status === "rejected" && <XCircle size={14} aria-hidden color="var(--destructive)" />}
                <span style={{ fontWeight: 500 }}>{r.filename}</span>
                <span className="muted">
                  {r.status === "accepted" && "queued for processing"}
                  {r.status === "duplicate" && (r.message ?? "already uploaded; skipped")}
                  {r.status === "rejected" && (
                    <>
                      rejected: {r.message} <span className="mono xs">({r.code})</span>
                    </>
                  )}
                </span>
                {r.document_id && (
                  <Link
                    href={`/w/${ws.slug}/documents/${r.document_id}`}
                    className="small"
                    style={{ marginLeft: "auto" }}
                  >
                    Open
                  </Link>
                )}
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}
