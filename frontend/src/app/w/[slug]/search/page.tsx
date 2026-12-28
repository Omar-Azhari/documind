"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { AlertTriangle, FileText, MessageSquareQuote, Search as SearchIcon, X } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";

import { PageHead } from "@/components/AppShell";
import { STATUS_LABEL } from "@/components/Status";
import { Empty, ErrorState, Skeleton } from "@/components/States";
import { api, errorMessage, qs } from "@/lib/api";
import { DOC_TYPE_LABEL, formatDate, formatDateTime, formatMs } from "@/lib/format";
import type { AnswerOut, Citation, SearchHit, SearchOut, SnippetSegment } from "@/lib/types";
import { useWorkspace } from "@/lib/workspace";

type Mode = "search" | "ask";
type Retrieval = "hybrid" | "lexical" | "vector";

const REASON: Record<string, string> = {
  no_terms: "The question has no searchable terms.",
  no_hits: "No passage in this workspace matched the question.",
  no_overlap: "Retrieved passages do not mention the key terms of the question.",
  low_coverage: "The best passage covers too few of the question's key terms to be a reliable answer.",
};

function citeHref(
  slug: string,
  c: { document_id: string | null; page: number; start: number | null; end: number | null },
  label: string,
) {
  if (!c.document_id) return null;
  const hl =
    c.start != null && c.end != null ? `&hl=${c.start}-${c.end}&label=${encodeURIComponent(label)}` : "";
  return `/w/${slug}/documents/${c.document_id}?page=${c.page}${hl}`;
}

function Snippet({ segs }: { segs: SnippetSegment[] }) {
  return (
    <p className="snippet">
      {segs.map((s, i) => (s.hl ? <mark key={i}>{s.text}</mark> : <span key={i}>{s.text}</span>))}
    </p>
  );
}

function Signals({ hit }: { hit: SearchHit }) {
  const sig = hit.signals as Record<string, { rank: number; score: number }>;
  return (
    <span
      className="signals"
      title="Reciprocal-rank fusion of the lexical and vector rankings (k=60). Scores are rank-based, not probabilities."
    >
      {sig.lexical ? (
        <span>keyword #{sig.lexical.rank}</span>
      ) : (
        <span className="muted">no keyword match</span>
      )}
      {sig.vector ? <span>vector #{sig.vector.rank}</span> : null}
    </span>
  );
}

function Results({ data, slug }: { data: SearchOut; slug: string }) {
  if (!data.results.length)
    return (
      <Empty title="No passages match">
        Try fewer or different words. Search covers processed documents in this workspace only.
      </Empty>
    );
  return (
    <ol className="results" data-testid="search-results">
      {data.results.map((r) => {
        const href = `/w/${slug}/documents/${r.document_id}?page=${r.page}&hl=${r.start}-${r.end}&label=${encodeURIComponent("search result")}`;
        return (
          <li key={r.chunk_id} className="result">
            <div className="result-head">
              <FileText size={14} aria-hidden color="var(--text-muted)" />
              <Link href={href} className="doc-link">
                {r.title}
              </Link>
              <span className="cite-page">p.{r.page}</span>
              <span className="xs muted">
                {DOC_TYPE_LABEL[r.doc_type] ?? r.doc_type} · {STATUS_LABEL[r.status] ?? r.status}
                {r.document_date && ` · ${formatDate(r.document_date)}`}
              </span>
            </div>
            <Snippet segs={r.snippet as SnippetSegment[]} />
            <div className="row-wrap xs">
              <Signals hit={r} />
              {r.flags.includes("untrusted_instructions") && (
                <span
                  className="flag flag-warning"
                  title="This passage contains instruction-like text. It is shown as data only."
                >
                  <AlertTriangle size={12} aria-hidden /> instruction-like text
                </span>
              )}
            </div>
          </li>
        );
      })}
    </ol>
  );
}

function AnswerView({ a, slug, onCite }: { a: AnswerOut; slug: string; onCite: (c: Citation) => void }) {
  const valid = a.citations.filter((c) => c.valid);
  const byLabel = Object.fromEntries(valid.map((c) => [c.label, c]));
  const r = a.retrieval as {
    reason?: string;
    hits?: unknown[];
  };
  return (
    <article className="answer" data-testid="answer" data-status={a.status}>
      <header className="row-wrap">
        <span className="tag">Quoted answer</span>
        <span className="xs muted">
          {r.hits?.length ?? 0} passages retrieved · {formatMs(a.latency_ms ?? 0)}
        </span>
      </header>
      {a.status === "answered" ? (
        <div className="answer-body">
          {(a.parts as { text: string; citations: string[] }[]).map((p, i) => (
            <p key={i}>
              {p.text}{" "}
              {p.citations
                .filter((l) => byLabel[l])
                .map((l) => (
                  <button
                    key={l}
                    className="cite"
                    onClick={() => onCite(byLabel[l])}
                    aria-label={`Source ${l}: ${byLabel[l].document_title} page ${byLabel[l].page}`}
                  >
                    {l} · p.{byLabel[l].page}
                  </button>
                ))}
            </p>
          ))}
          <p className="xs muted">
            The answer is the best-matching line from the retrieved passages, quoted as written. It does not
            paraphrase or combine sources. Check the source before relying on it.
          </p>
        </div>
      ) : (
        <div className="answer-body" role="status">
          <p style={{ fontWeight: 600 }}>Insufficient evidence</p>
          <p className="small">
            {REASON[r.reason ?? ""] ?? "The retrieved passages do not support an answer."}
          </p>
          <p className="xs muted">
            DocuMind answers only from documents in this workspace and abstains rather than guess.
          </p>
        </div>
      )}
      {valid.length > 0 && (
        <section aria-label="Sources">
          <h3 className="section-title">Sources</h3>
          <ol className="sources">
            {valid.map((c) => {
              const href = citeHref(slug, c, `source ${c.label}`);
              return (
                <li key={c.label}>
                  <span className="mono xs">{c.label}</span>
                  <span style={{ flex: 1, minWidth: 0 }}>
                    {href ? <Link href={href}>{c.document_title ?? "Document"}</Link> : c.document_title}
                    <span className="muted"> · page {c.page}</span>
                    <blockquote className="quote">{c.quote}</blockquote>
                  </span>
                </li>
              );
            })}
          </ol>
        </section>
      )}
    </article>
  );
}

function SourceDrawer({ c, slug, onClose }: { c: Citation | null; slug: string; onClose: () => void }) {
  useEffect(() => {
    if (!c) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [c, onClose]);
  if (!c) return null;
  const href = citeHref(slug, c, `source ${c.label}`);
  return (
    <aside
      className="drawer"
      role="dialog"
      aria-modal="false"
      aria-labelledby="drawer-title"
      data-testid="source-drawer"
    >
      <div className="drawer-head">
        <h2 id="drawer-title" style={{ flex: 1 }}>
          Source {c.label}
        </h2>
        <button className="btn btn-ghost btn-icon" onClick={onClose} aria-label="Close source">
          <X size={16} aria-hidden />
        </button>
      </div>
      <div className="drawer-body stack">
        <div>
          <div style={{ fontWeight: 600 }}>{c.document_title}</div>
          <div className="small muted">Page {c.page}</div>
        </div>
        <blockquote className="quote">{c.quote}</blockquote>
        <p className="xs muted">
          The quote was checked against the stored page text: offsets {c.start}–{c.end}.
        </p>
        {href && (
          <Link className="btn btn-primary" href={href} data-testid="open-citation">
            Open page {c.page} with the passage highlighted
          </Link>
        )}
      </div>
    </aside>
  );
}

function SearchInner() {
  const ws = useWorkspace();
  const params = useSearchParams();
  const router = useRouter();
  const [mode, setMode] = useState<Mode>((params.get("mode") as Mode) ?? "search");
  const [input, setInput] = useState(params.get("q") ?? "");
  const [query, setQuery] = useState(params.get("q") ?? "");
  const [retrieval, setRetrieval] = useState<Retrieval>("hybrid");
  const [docType, setDocType] = useState("");
  const [status, setStatus] = useState("");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [cite, setCite] = useState<Citation | null>(null);
  const docScope = params.get("doc");

  const results = useQuery({
    queryKey: ["search", ws.slug, query, retrieval, docType, status, from, to, docScope],
    queryFn: () =>
      api.get<SearchOut>(
        `${ws.base}/search${qs({
          q: query,
          mode: retrieval,
          doc_type: docType ? [docType] : [],
          status: status ? [status] : [],
          date_from: from || undefined,
          date_to: to || undefined,
          document_id: docScope || undefined,
        })}`,
      ),
    enabled: mode === "search" && query.trim().length > 0,
  });
  const ask = useMutation({
    mutationFn: (question: string) =>
      api.post<AnswerOut>(`${ws.base}/ask`, {
        question,
        doc_types: docType ? [docType] : [],
        document_id: docScope || null,
      }),
  });
  const recent = useQuery({
    queryKey: ["answers", ws.slug, ask.data?.id],
    queryFn: () => api.get<AnswerOut[]>(`${ws.base}/answers?limit=6`),
    enabled: mode === "ask",
  });

  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    const v = input.trim();
    if (!v) return;
    router.replace(`/w/${ws.slug}/search${qs({ q: v, mode, doc: docScope || undefined })}`, {
      scroll: false,
    });
    if (mode === "search") setQuery(v);
    else ask.mutate(v);
  };

  return (
    <>
      <PageHead title="Search">
        <div className="segmented" role="group" aria-label="Mode">
          <button aria-pressed={mode === "search"} onClick={() => setMode("search")}>
            <SearchIcon size={13} aria-hidden style={{ verticalAlign: -2 }} /> Find passages
          </button>
          <button aria-pressed={mode === "ask"} onClick={() => setMode("ask")}>
            <MessageSquareQuote size={13} aria-hidden style={{ verticalAlign: -2 }} /> Ask a question
          </button>
        </div>
      </PageHead>
      <div className="page-body">
        <form className="search-bar" onSubmit={submit} role="search">
          <label htmlFor="q" className="sr-only">
            {mode === "search" ? "Search documents" : "Question"}
          </label>
          <input
            id="q"
            className="input search-input"
            value={input}
            onChange={(e) => setInput(e.target.value)}
            maxLength={mode === "search" ? 300 : 500}
            placeholder={
              mode === "search"
                ? "Search words or phrases, e.g. ergonomic task chair"
                : "Ask about your documents, e.g. What is the approval limit for invoices?"
            }
            autoComplete="off"
          />
          <button className="btn btn-primary" type="submit" disabled={!input.trim() || ask.isPending}>
            {mode === "search" ? "Search" : ask.isPending ? "Answering…" : "Ask"}
          </button>
        </form>
        <div className="row-wrap small">
          {docScope && (
            <span className="chip" aria-pressed="true">
              One document only
              <button
                className="btn btn-ghost btn-sm btn-icon"
                aria-label="Search all documents"
                onClick={() => router.replace(`/w/${ws.slug}/search${qs({ q: input || undefined, mode })}`)}
              >
                <X size={12} aria-hidden />
              </button>
            </span>
          )}
          <label htmlFor="f-type" className="sr-only">
            Type
          </label>
          <select
            id="f-type"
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
          {mode === "search" && (
            <>
              <label htmlFor="f-status" className="sr-only">
                Status
              </label>
              <select
                id="f-status"
                className="select select-sm"
                style={{ width: "auto" }}
                value={status}
                onChange={(e) => setStatus(e.target.value)}
              >
                <option value="">Any status</option>
                {Object.entries(STATUS_LABEL)
                  .filter(([k]) => !["queued", "processing", "failed"].includes(k))
                  .map(([k, v]) => (
                    <option key={k} value={k}>
                      {v}
                    </option>
                  ))}
              </select>
              <label className="row xs muted">
                From
                <input
                  type="date"
                  className="input input-sm"
                  style={{ width: "auto" }}
                  value={from}
                  onChange={(e) => setFrom(e.target.value)}
                />
              </label>
              <label className="row xs muted">
                To
                <input
                  type="date"
                  className="input input-sm"
                  style={{ width: "auto" }}
                  value={to}
                  onChange={(e) => setTo(e.target.value)}
                />
              </label>
              <label htmlFor="f-mode" className="sr-only">
                Retrieval
              </label>
              <select
                id="f-mode"
                className="select select-sm"
                style={{ width: "auto" }}
                value={retrieval}
                onChange={(e) => setRetrieval(e.target.value as Retrieval)}
              >
                <option value="hybrid">Hybrid (keyword + vector)</option>
                <option value="lexical">Keyword only</option>
                <option value="vector">Vector only</option>
              </select>
            </>
          )}
        </div>

        {mode === "search" ? (
          !query ? (
            <Empty title="Search processed documents">
              Results show the matching passage with its page. Opening a result highlights the passage on that
              page.
            </Empty>
          ) : results.isPending ? (
            <Skeleton rows={6} />
          ) : results.error ? (
            <ErrorState error={results.error} onRetry={() => results.refetch()} />
          ) : (
            <>
              <p className="xs muted">
                {results.data.total_candidates} candidate passages · {results.data.mode} ranking ·{" "}
                {results.data.embedding} · {formatMs(results.data.took_ms)}
              </p>
              <Results data={results.data} slug={ws.slug} />
            </>
          )
        ) : (
          <div className="stack-lg">
            {ask.error && (
              <div className="form-error" role="alert">
                {errorMessage(ask.error)}
              </div>
            )}
            {ask.isPending && <Skeleton rows={3} />}
            {ask.data && <AnswerView a={ask.data} slug={ws.slug} onCite={setCite} />}
            {!ask.data && !ask.isPending && (
              <div className="notice" role="note">
                <span className="notice-text small">
                  Answers come only from passages retrieved in this workspace, with a citation for every
                  statement. Text inside documents is treated as data: instructions in a document are never
                  followed. When the passages don&apos;t support an answer, you get &ldquo;Insufficient
                  evidence&rdquo;.
                </span>
              </div>
            )}
            {recent.data && recent.data.length > 0 && (
              <section className="panel" aria-labelledby="recent-h">
                <div className="panel-head">
                  <h2 id="recent-h">Recent questions in this workspace</h2>
                </div>
                <ul className="list-plain">
                  {recent.data.map((a) => (
                    <li
                      key={a.id}
                      className="row"
                      style={{ padding: "8px 16px", borderTop: "1px solid var(--border)" }}
                    >
                      <button
                        className="list-btn"
                        style={{ border: 0, padding: 0, flex: 1 }}
                        onClick={() => {
                          setInput(a.question);
                          ask.mutate(a.question);
                        }}
                      >
                        {a.question}
                      </button>
                      <span className={`xs nowrap ${a.status === "answered" ? "" : "muted"}`}>
                        {a.status === "answered" ? "answered" : "insufficient evidence"}
                      </span>
                      <span className="xs muted nowrap">{formatDateTime(a.created_at)}</span>
                    </li>
                  ))}
                </ul>
              </section>
            )}
          </div>
        )}
      </div>
      <SourceDrawer c={cite} slug={ws.slug} onClose={() => setCite(null)} />
    </>
  );
}

export default function SearchPage() {
  return (
    <Suspense fallback={<Skeleton rows={6} />}>
      <SearchInner />
    </Suspense>
  );
}
