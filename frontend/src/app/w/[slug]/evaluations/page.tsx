"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Play } from "lucide-react";
import { useState } from "react";

import { PageHead } from "@/components/AppShell";
import { Empty, ErrorState, Skeleton } from "@/components/States";
import { useToast } from "@/components/Toast";
import { api, errorMessage, qs } from "@/lib/api";
import { formatDateTime, formatMs } from "@/lib/format";
import type { EvalItem, EvalOverview, EvalRun } from "@/lib/types";
import { useWorkspace } from "@/lib/workspace";

type M = Record<string, any>; // eslint-disable-line @typescript-eslint/no-explicit-any

/** Ratio shown with its counts so a reader always sees the sample size behind it. */
function Ratio({ value, n, d }: { value: number | null | undefined; n?: number; d?: number }) {
  if (value == null) return <span className="muted">n/a</span>;
  return (
    <span className="mono">
      {value.toFixed(3)}
      {n != null && d != null && (
        <span className="muted xs">
          {" "}
          ({n}/{d})
        </span>
      )}
    </span>
  );
}

function Summary({ m }: { m: M }) {
  const ds = m.dataset ?? {};
  return (
    <div className="metric-row" data-testid="eval-summary">
      <div className="metric">
        <div className="metric-label">Classification accuracy</div>
        <Ratio value={m.classification?.accuracy} n={m.classification?.correct} d={m.classification?.total} />
      </div>
      <div className="metric">
        <div className="metric-label">Field precision / recall</div>
        <span className="mono">
          {m.fields?.micro_precision?.toFixed(3)} / {m.fields?.micro_recall?.toFixed(3)}
        </span>
        <div className="xs muted">{ds.extraction_items} extraction documents</div>
      </div>
      <div className="metric">
        <div className="metric-label">Field accuracy</div>
        <Ratio value={m.fields?.field_accuracy} />
      </div>
      <div className="metric">
        <div className="metric-label">Hybrid recall@5</div>
        <Ratio value={m.retrieval?.hybrid?.["recall@5"]} />
        <div className="xs muted">{m.retrieval?.hybrid?.queries} queries</div>
      </div>
      <div className="metric">
        <div className="metric-label">Citation validity</div>
        <Ratio value={m.qa?.citation_validity} n={m.qa?.citations_valid} d={m.qa?.citations} />
      </div>
    </div>
  );
}

function RunDetail({ run }: { run: EvalRun }) {
  const ws = useWorkspace();
  const m = run.metrics as M;
  const [kind, setKind] = useState("");
  const [failures, setFailures] = useState(true);
  const items = useQuery({
    queryKey: ["eval-items", ws.slug, run.id, kind, failures],
    queryFn: () =>
      api.get<EvalItem[]>(
        `${ws.base}/evaluations/runs/${run.id}/items${qs({ kind: kind || undefined, failures_only: failures })}`,
      ),
    enabled: run.status === "succeeded",
  });
  const cfg = run.config as M;
  if (run.status !== "succeeded")
    return (
      <div className="notice" role="status">
        <span className="notice-text">
          {run.status === "failed"
            ? `Run failed: ${run.error}`
            : "Run in progress. Results appear when every item has been scored."}
        </span>
      </div>
    );
  const perField = Object.entries((m.fields?.per_field ?? {}) as Record<string, M>);
  return (
    <div className="stack-lg">
      <Summary m={m} />
      <div className="grid-2">
        <section className="panel">
          <div className="panel-head">
            <h3>Fields</h3>
            <span className="xs muted">
              micro P {m.fields?.micro_precision} · R {m.fields?.micro_recall}
            </span>
          </div>
          <div className="table-wrap">
            <table className="table">
              <caption className="sr-only">Per-field results</caption>
              <thead>
                <tr>
                  <th>Field</th>
                  <th className="num">Applicable</th>
                  <th className="num">Correct</th>
                  <th className="num">Precision</th>
                  <th className="num">Recall</th>
                </tr>
              </thead>
              <tbody>
                {perField.map(([k, v]) => (
                  <tr key={k}>
                    <td className="mono xs">{k}</td>
                    <td className="num">{v.applicable}</td>
                    <td className="num">{v.correct + (v.correct_absent ?? 0)}</td>
                    <td className="num">{v.precision?.toFixed(3) ?? "n/a"}</td>
                    <td className="num">{v.recall?.toFixed(3) ?? "n/a"}</td>
                  </tr>
                ))}
                <tr>
                  <td>Line items (rows)</td>
                  <td className="num">{m.line_items?.expected}</td>
                  <td className="num">{m.line_items?.matched}</td>
                  <td className="num">{m.line_items?.precision?.toFixed(3)}</td>
                  <td className="num">{m.line_items?.recall?.toFixed(3)}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </section>
        <div className="stack-lg">
          <section className="panel">
            <div className="panel-head">
              <h3>Retrieval</h3>
              <span className="xs muted">{m.retrieval?.hybrid?.queries} labelled queries</span>
            </div>
            <div className="table-wrap">
              <table className="table">
                <caption className="sr-only">Retrieval recall by mode</caption>
                <thead>
                  <tr>
                    <th>Mode</th>
                    <th className="num">R@1</th>
                    <th className="num">R@3</th>
                    <th className="num">R@5</th>
                    <th className="num">MRR</th>
                  </tr>
                </thead>
                <tbody>
                  {["lexical", "vector", "hybrid"].map((k) => (
                    <tr key={k}>
                      <td>{k}</td>
                      <td className="num">{m.retrieval?.[k]?.["recall@1"]?.toFixed(3)}</td>
                      <td className="num">{m.retrieval?.[k]?.["recall@3"]?.toFixed(3)}</td>
                      <td className="num">{m.retrieval?.[k]?.["recall@5"]?.toFixed(3)}</td>
                      <td className="num">{m.retrieval?.[k]?.mrr?.toFixed(3)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
          <section className="panel">
            <div className="panel-head">
              <h3>Questions and flags</h3>
            </div>
            <div className="panel-body">
              <dl className="kv">
                <dt>Answered correctly</dt>
                <dd className="mono">
                  {m.qa?.answered_correctly}/{m.qa?.answerable}
                </dd>
                <dt>Abstained when unanswerable</dt>
                <dd className="mono">
                  {m.qa?.abstained_correctly}/{m.qa?.unanswerable}
                </dd>
                <dt>Valid citations</dt>
                <dd className="mono">
                  {m.qa?.citations_valid}/{m.qa?.citations}
                </dd>
                {Object.entries((m.flags ?? {}) as Record<string, M>).map(([k, v]) => (
                  <div key={k} style={{ display: "contents" }}>
                    <dt>Flag {k.replaceAll("_", " ")}</dt>
                    <dd className="mono">
                      TP {v.tp} · FP {v.fp} · FN {v.fn}
                    </dd>
                  </div>
                ))}
              </dl>
            </div>
          </section>
        </div>
      </div>
      <section className="panel">
        <div className="panel-head">
          <h3>By corpus category</h3>
        </div>
        <div className="table-wrap">
          <table className="table">
            <caption className="sr-only">Field accuracy by category</caption>
            <thead>
              <tr>
                <th>Category</th>
                <th className="num">Documents</th>
                <th className="num">Fields correct</th>
                <th className="num">Field accuracy</th>
              </tr>
            </thead>
            <tbody>
              {Object.entries((m.by_category ?? {}) as Record<string, M>).map(([k, v]) => (
                <tr key={k}>
                  <td>{k.replaceAll("_", " ")}</td>
                  <td className="num">{v.items}</td>
                  <td className="num">
                    {v.fields_correct}/{v.fields_total}
                  </td>
                  <td className="num">{v.fields_total ? v.field_accuracy?.toFixed(3) : "n/a"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
      <section className="panel" aria-labelledby="items-h">
        <div className="panel-head">
          <h3 id="items-h">Item results</h3>
          <label htmlFor="item-kind" className="sr-only">
            Kind
          </label>
          <select
            id="item-kind"
            className="select select-sm"
            style={{ width: "auto" }}
            value={kind}
            onChange={(e) => setKind(e.target.value)}
          >
            <option value="">All kinds</option>
            {["classification", "field", "line_items", "retrieval", "qa"].map((k) => (
              <option key={k} value={k}>
                {k.replace("_", " ")}
              </option>
            ))}
          </select>
          <label className="check small">
            <input type="checkbox" checked={failures} onChange={(e) => setFailures(e.target.checked)} />
            Failures only
          </label>
          <div className="spacer" />
          {items.data && <span className="xs muted">{items.data.length} rows</span>}
        </div>
        {items.isPending ? (
          <Skeleton rows={5} />
        ) : items.error ? (
          <ErrorState error={items.error} />
        ) : items.data.length === 0 ? (
          <Empty title={failures ? "No failures for this filter" : "No rows"} />
        ) : (
          <div className="table-wrap" style={{ maxHeight: 520, overflowY: "auto" }}>
            <table className="table" data-testid="eval-items">
              <caption className="sr-only">Per-item outcomes</caption>
              <thead>
                <tr>
                  <th>Item</th>
                  <th>Kind</th>
                  <th>Field</th>
                  <th>Outcome</th>
                  <th>Expected</th>
                  <th>Actual</th>
                </tr>
              </thead>
              <tbody>
                {items.data.map((it) => (
                  <tr key={it.id}>
                    <td>
                      <div className="mono xs">{it.item_key}</div>
                      <div className="xs muted">{it.category.replaceAll("_", " ")}</div>
                    </td>
                    <td className="xs">{it.kind}</td>
                    <td className="mono xs">{it.field_key ?? ""}</td>
                    <td className="xs nowrap">
                      <span
                        className={`flag ${it.outcome === "correct" ? "flag-resolved" : it.outcome === "partial" ? "flag-warning" : "flag-error"}`}
                      >
                        {it.outcome}
                      </span>
                      {it.failure_category && (
                        <div className="muted">{it.failure_category.replaceAll("_", " ")}</div>
                      )}
                    </td>
                    <td className="mono xs" style={{ maxWidth: 240, overflowWrap: "anywhere" }}>
                      {JSON.stringify(it.expected)}
                    </td>
                    <td className="mono xs" style={{ maxWidth: 240, overflowWrap: "anywhere" }}>
                      {JSON.stringify(it.actual)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
      <details className="panel">
        <summary className="panel-head" style={{ cursor: "pointer" }}>
          <h3>Run configuration and provenance</h3>
        </summary>
        <div className="panel-body">
          <pre className="json-view">{JSON.stringify(cfg, null, 2)}</pre>
        </div>
      </details>
    </div>
  );
}

export default function EvaluationsPage() {
  const ws = useWorkspace();
  const qc = useQueryClient();
  const { notify } = useToast();
  const q = useQuery({
    queryKey: ["evaluations", ws.slug],
    queryFn: () => api.get<EvalOverview>(`${ws.base}/evaluations`),
    refetchInterval: (query) =>
      query.state.data?.runs.some((r) => r.status === "queued" || r.status === "running") ? 2000 : false,
  });
  const [selected, setSelected] = useState<string | null>(null);
  const run = useMutation({
    mutationFn: () => api.post<EvalRun>(`${ws.base}/evaluations/runs`),
    onSuccess: (r) => {
      setSelected(r.id);
      notify("Evaluation queued. The worker processes the corpus in an isolated evaluation workspace.");
      qc.invalidateQueries({ queryKey: ["evaluations", ws.slug] });
    },
    onError: (e) => notify(errorMessage(e), "error"),
  });
  const current =
    q.data?.runs.find((r) => r.id === selected) ??
    q.data?.runs.find((r) => r.status === "succeeded") ??
    q.data?.runs[0];
  const ds = q.data?.dataset;
  const busy = q.data?.runs.some((r) => r.status === "queued" || r.status === "running");

  return (
    <>
      <PageHead title="Evaluations">
        <button
          className="btn btn-primary"
          onClick={() => run.mutate()}
          disabled={!ws.can("evaluation.run") || run.isPending || busy}
          title={
            !ws.can("evaluation.run")
              ? ws.why("evaluation.run")
              : busy
                ? "A run is already in progress"
                : undefined
          }
          data-testid="run-eval"
        >
          <Play size={14} aria-hidden /> {busy ? "Running…" : "Run evaluation"}
        </button>
      </PageHead>
      <div className="page-body">
        {q.isPending ? (
          <Skeleton rows={8} />
        ) : q.error ? (
          <ErrorState error={q.error} onRetry={() => q.refetch()} />
        ) : (
          <>
            <section className="panel">
              <div className="panel-head">
                <h2>
                  Dataset{" "}
                  <span className="mono">
                    {ds?.name}@{ds?.version}
                  </span>
                </h2>
                <span className="xs muted mono" title={ds?.checksum}>
                  sha256 {ds?.checksum.slice(0, 12)}…
                </span>
              </div>
              <div className="panel-body stack">
                <p className="small">
                  {ds?.items} synthetic documents (
                  {Object.entries(ds?.categories ?? {})
                    .map(([k, v]) => `${v} ${k.replaceAll("_", " ")}`)
                    .join(", ")}
                  ), {ds?.retrieval_queries} retrieval queries and {ds?.qa_queries} questions. Ground truth
                  comes from the same specs that render the files.
                </p>
                <p className="small muted">
                  This is a regression suite built alongside the extraction rules, not a held-out benchmark:
                  scores here show whether a change made things worse, not how the system performs on
                  real-world documents.
                </p>
                {ds?.normalisation && (
                  <details>
                    <summary className="small" style={{ cursor: "pointer" }}>
                      Normalisation rules used for matching
                    </summary>
                    <dl className="kv" style={{ marginTop: 8 }}>
                      {Object.entries(ds.normalisation).map(([k, v]) => (
                        <div key={k} style={{ display: "contents" }}>
                          <dt>{k}</dt>
                          <dd className="small">{v}</dd>
                        </div>
                      ))}
                    </dl>
                  </details>
                )}
                <p className="xs muted">
                  Reproduce from a shell: <code className="mono">python -m app.cli eval</code> (writes
                  eval/results/latest.json).
                </p>
              </div>
            </section>
            {q.data.runs.length === 0 ? (
              <Empty title="No evaluation has been run on this server yet">
                {ws.can("evaluation.run")
                  ? "Run one to score extraction, retrieval and answers against the corpus."
                  : "An admin can start a run."}
              </Empty>
            ) : (
              <div className="split">
                <nav className="panel" aria-label="Runs" style={{ alignSelf: "start" }}>
                  <div className="panel-head">
                    <h2>Runs</h2>
                  </div>
                  <ul className="list-plain">
                    {q.data.runs.map((r) => (
                      <li key={r.id}>
                        <button
                          className="list-btn list-item"
                          aria-current={current?.id === r.id}
                          onClick={() => setSelected(r.id)}
                        >
                          <span className="small" style={{ fontWeight: 500 }}>
                            {formatDateTime(r.started_at)}
                          </span>
                          <span className="xs muted">
                            {r.status} · {r.triggered_by}
                            {r.duration_ms != null && ` · ${formatMs(r.duration_ms)}`}
                          </span>
                        </button>
                      </li>
                    ))}
                  </ul>
                </nav>
                {current && <RunDetail run={current} />}
              </div>
            )}
          </>
        )}
      </div>
    </>
  );
}
