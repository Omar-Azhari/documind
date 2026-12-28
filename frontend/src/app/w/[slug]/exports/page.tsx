"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, Download, FileJson, FileSpreadsheet } from "lucide-react";
import Link from "next/link";
import { useState } from "react";

import { PageHead } from "@/components/AppShell";
import { Empty, ErrorState, PermissionBlocked, Skeleton } from "@/components/States";
import { useToast } from "@/components/Toast";
import { api, downloadSigned, errorMessage } from "@/lib/api";
import { DOC_TYPE_LABEL, formatDateTime, formatMoney } from "@/lib/format";
import type { ExportOut, ExportPreview } from "@/lib/types";
import { useWorkspace } from "@/lib/workspace";

/**
 * Same approved set + same format = same Idempotency-Key, so a double click or a retry after a timeout returns the
 * existing export instead of creating a second one.
 */
function idempotencyKey(fmt: string, preview: ExportPreview): string {
  const sig = preview.included
    .map((d) => `${d.id}:${d.revision}`)
    .sort()
    .join(",");
  let h = 0;
  for (let i = 0; i < sig.length; i++) h = (Math.imul(31, h) + sig.charCodeAt(i)) | 0;
  return `ui-${fmt}-${preview.included.length}-${(h >>> 0).toString(16)}`;
}

export default function ExportsPage() {
  const ws = useWorkspace();
  const qc = useQueryClient();
  const { notify } = useToast();
  const allowed = ws.can("export.create");
  const [lastCreated, setLastCreated] = useState<ExportOut | null>(null);
  const preview = useQuery({
    queryKey: ["export-preview", ws.slug],
    queryFn: () => api.post<ExportPreview>(`${ws.base}/exports/preview`, { document_ids: [] }),
    enabled: allowed,
  });
  const history = useQuery({
    queryKey: ["exports", ws.slug],
    queryFn: () => api.get<ExportOut[]>(`${ws.base}/exports`),
    enabled: allowed,
  });
  const create = useMutation({
    mutationFn: (fmt: "csv" | "json") =>
      api.post<ExportOut>(
        `${ws.base}/exports`,
        { format: fmt, document_ids: [] },
        { "Idempotency-Key": idempotencyKey(fmt, preview.data!) },
      ),
    onSuccess: async (e) => {
      setLastCreated(e);
      notify(
        e.created
          ? `Export ready: ${e.document_count} documents, ${e.row_count} rows.`
          : "This export already exists for the same approved set; downloading it again.",
      );
      qc.invalidateQueries({ queryKey: ["exports", ws.slug] });
      try {
        await downloadSigned(`${ws.base}/exports/${e.id}/download`);
      } catch (err) {
        notify(errorMessage(err), "error");
      }
    },
    onError: (e) => notify(errorMessage(e), "error"),
  });

  if (!allowed)
    return (
      <>
        <PageHead title="Export" />
        <div className="page-body">
          <PermissionBlocked message={ws.why("export.create")} />
        </div>
      </>
    );

  const p = preview.data;
  return (
    <>
      <PageHead
        title="Export approved data"
        crumbs={
          <>
            <Link href={`/w/${ws.slug}/review`}>Review Queue</Link> /
          </>
        }
      >
        <button
          className="btn"
          onClick={() => create.mutate("json")}
          disabled={!p?.included.length || create.isPending}
        >
          <FileJson size={15} aria-hidden /> JSON
        </button>
        <button
          className="btn btn-primary"
          onClick={() => create.mutate("csv")}
          disabled={!p?.included.length || create.isPending}
          data-testid="export-csv"
        >
          <FileSpreadsheet size={15} aria-hidden /> Download CSV
        </button>
      </PageHead>
      <div className="page-body">
        <p className="small muted" style={{ maxWidth: "80ch" }}>
          Only approved documents are exported, using reviewed values. CSV cells that start with =, +, -, @,
          tab or carriage return are prefixed with an apostrophe so spreadsheet software does not run them as
          formulas.
        </p>
        {preview.isPending ? (
          <Skeleton rows={6} />
        ) : preview.error ? (
          <ErrorState error={preview.error} onRetry={() => preview.refetch()} />
        ) : (
          <>
            <div className="metric-row">
              <div className="metric">
                <div className="metric-label">Approved, will export</div>
                <span className="mono">{p!.included.length}</span>
              </div>
              <div className="metric">
                <div className="metric-label">Not exported</div>
                <span className="mono">{p!.excluded.length}</span>
              </div>
              <div className="metric">
                <div className="metric-label">Corrected fields</div>
                <span className="mono">{p!.included.reduce((n, d) => n + d.fields_corrected, 0)}</span>
              </div>
              {p!.totals_by_currency.map((t) => (
                <div className="metric" key={t.currency}>
                  <div className="metric-label">Total {t.currency}</div>
                  <span className="mono">
                    {formatMoney({ amount: t.amount, minor: t.minor, currency: t.currency })}
                  </span>
                </div>
              ))}
            </div>
            <section className="panel">
              <div className="panel-head">
                <h2>Included</h2>
              </div>
              {p!.included.length === 0 ? (
                <Empty title="Nothing is approved yet">
                  Approve documents in the <Link href={`/w/${ws.slug}/review`}>Review Queue</Link> first.
                </Empty>
              ) : (
                <div className="table-wrap">
                  <table className="table" data-testid="export-included">
                    <caption className="sr-only">Documents included in the export</caption>
                    <thead>
                      <tr>
                        <th>Document</th>
                        <th>Type</th>
                        <th>Reference</th>
                        <th className="num">Total</th>
                        <th className="num">Lines</th>
                        <th className="num">Corrected</th>
                        <th>Warnings kept</th>
                      </tr>
                    </thead>
                    <tbody>
                      {p!.included.map((d) => (
                        <tr key={d.id}>
                          <td>
                            <Link href={`/w/${ws.slug}/documents/${d.id}`} className="doc-link">
                              {d.title}
                            </Link>
                          </td>
                          <td>{DOC_TYPE_LABEL[d.doc_type] ?? d.doc_type}</td>
                          <td className="mono xs">{d.reference ?? "—"}</td>
                          <td className="num">{d.total ? formatMoney(d.total) : "—"}</td>
                          <td className="num">{d.line_items}</td>
                          <td className="num">{d.fields_corrected}</td>
                          <td className="xs">
                            {d.open_warnings.length ? (
                              d.open_warnings.map((w) => (
                                <div key={w.code} className="row" style={{ gap: 4 }}>
                                  <AlertTriangle size={12} aria-hidden color="var(--warning)" /> {w.message}
                                </div>
                              ))
                            ) : (
                              <span className="muted">None</span>
                            )}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>
            {p!.excluded.length > 0 && (
              <section className="panel">
                <div className="panel-head">
                  <h2>Not exported</h2>
                  <span className="xs muted">Shown so nothing disappears silently</span>
                </div>
                <div className="table-wrap">
                  <table className="table">
                    <caption className="sr-only">Documents excluded from the export</caption>
                    <thead>
                      <tr>
                        <th>Document</th>
                        <th>Reason</th>
                      </tr>
                    </thead>
                    <tbody>
                      {p!.excluded.map((d) => (
                        <tr key={d.id}>
                          <td>
                            <Link href={`/w/${ws.slug}/documents/${d.id}`} className="doc-link">
                              {d.title}
                            </Link>
                          </td>
                          <td className="small">{d.reason}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </section>
            )}
          </>
        )}
        <section className="panel">
          <div className="panel-head">
            <h2>Export history</h2>
          </div>
          {history.isPending ? (
            <Skeleton rows={3} />
          ) : history.error ? (
            <ErrorState error={history.error} onRetry={() => history.refetch()} />
          ) : history.data.length === 0 ? (
            <Empty title="No exports yet" />
          ) : (
            <div className="table-wrap">
              <table className="table" data-testid="export-history">
                <caption className="sr-only">Previous exports</caption>
                <thead>
                  <tr>
                    <th>Created</th>
                    <th>Format</th>
                    <th className="num">Documents</th>
                    <th className="num">Rows</th>
                    <th>Checksum</th>
                    <th>By</th>
                    <th>
                      <span className="sr-only">Download</span>
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {history.data.map((e) => (
                    <tr key={e.id} aria-selected={lastCreated?.id === e.id}>
                      <td className="nowrap">{formatDateTime(e.created_at)}</td>
                      <td className="mono xs">{e.format}</td>
                      <td className="num">{e.document_count}</td>
                      <td className="num">{e.row_count ?? "—"}</td>
                      <td className="mono xs" title={e.checksum_sha256 ?? undefined}>
                        {e.checksum_sha256?.slice(0, 12)}
                      </td>
                      <td className="xs">{e.requested_by?.display_name}</td>
                      <td>
                        <button
                          className="btn btn-sm"
                          onClick={() =>
                            downloadSigned(`${ws.base}/exports/${e.id}/download`).catch((err) =>
                              notify(errorMessage(err), "error"),
                            )
                          }
                          aria-label={`Download ${e.format} export from ${formatDateTime(e.created_at)}`}
                        >
                          <Download size={13} aria-hidden />
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      </div>
    </>
  );
}
