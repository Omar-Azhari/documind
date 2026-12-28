"use client";

import { useQuery } from "@tanstack/react-query";
import { ChevronLeft, ChevronRight, Minus, Plus, ScanText, Image as ImageIcon } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";

import { ErrorState, Skeleton } from "@/components/States";
import { api } from "@/lib/api";
import { scrollIntoContainer } from "@/lib/format";
import type { PageMeta, PageOut } from "@/lib/types";
import { useWorkspace } from "@/lib/workspace";

export type Highlight = {
  page: number;
  start: number;
  end: number;
  /** boxes in PDF points, only when the page has a real coordinate source */
  boxes?: number[][];
  label: string;
  kind: "field" | "citation";
};

type Word = { t: string; s: number; e: number; b?: number[] | null };

const ZOOMS = [0.75, 1, 1.25, 1.5, 2];

function boxesForRange(words: Word[], start: number, end: number): number[][] {
  return words.filter((w) => w.b && w.s < end && w.e > start).map((w) => w.b as number[]);
}

/** Merge word boxes on the same line into one band so highlights read like a marker stroke. */
function mergeLines(boxes: number[][]): number[][] {
  const sorted = [...boxes].sort((a, b) => a[1] - b[1] || a[0] - b[0]);
  const out: number[][] = [];
  for (const b of sorted) {
    const last = out[out.length - 1];
    if (last && Math.abs(last[1] - b[1]) < 3 && b[0] - last[2] < 14) {
      last[2] = Math.max(last[2], b[2]);
      last[3] = Math.max(last[3], b[3]);
      last[1] = Math.min(last[1], b[1]);
    } else out.push([...b]);
  }
  return out;
}

export default function PageViewer({
  documentId,
  pages,
  pageNo,
  onPage,
  highlight,
  docType,
}: {
  documentId: string;
  pages: PageMeta[];
  pageNo: number;
  onPage: (n: number) => void;
  highlight: Highlight | null;
  docType: string;
}) {
  const ws = useWorkspace();
  const meta = pages.find((p) => p.page_no === pageNo) ?? pages[0];
  const hasImage = !!meta?.has_image;
  const [view, setView] = useState<"image" | "text">(hasImage ? "image" : "text");
  const [zoom, setZoom] = useState(1);
  const [mono, setMono] = useState(docType !== "policy");
  const scroller = useRef<HTMLDivElement>(null);
  const markRef = useRef<HTMLElement | null>(null);
  const effectiveView = hasImage ? view : "text";

  const page = useQuery({
    queryKey: ["page", ws.slug, documentId, pageNo],
    queryFn: () => api.get<PageOut>(`${ws.base}/documents/${documentId}/pages/${pageNo}`),
    enabled: !!meta,
    staleTime: 300_000,
  });

  const hl = highlight && highlight.page === pageNo ? highlight : null;
  const boxes = useMemo(() => {
    if (!hl || !page.data) return [];
    const own =
      hl.boxes && hl.boxes.length ? hl.boxes : boxesForRange(page.data.words as Word[], hl.start, hl.end);
    return mergeLines(own);
  }, [hl, page.data]);
  // Boxes need word positions from the PDF text layer or OCR. Plain-text pages only have character offsets.
  const canDrawBoxes = page.data?.text_source === "pdf_text" || page.data?.text_source === "ocr";

  // bring the highlight into view when it changes
  useEffect(() => {
    if (!hl) return;
    const t = setTimeout(() => {
      const el = markRef.current ?? scroller.current?.querySelector<HTMLElement>(".ev-box");
      scrollIntoContainer(el, true);
    }, 60);
    return () => clearTimeout(t);
  }, [hl, effectiveView, page.data]);

  if (!meta) {
    return (
      <div className="state">
        <h3>No pages</h3>
        <p>This document has not been parsed yet.</p>
      </div>
    );
  }

  const width = meta.width ?? 612;
  const height = meta.height ?? 792;
  const baseCss = Math.min(820, width * (96 / 72));

  const text = page.data?.text ?? "";
  const textBody = () => {
    if (!hl || hl.end <= hl.start || hl.end > text.length) return text;
    return (
      <>
        {text.slice(0, hl.start)}
        <mark className="ev active" ref={markRef}>
          {text.slice(hl.start, hl.end)}
        </mark>
        {text.slice(hl.end)}
      </>
    );
  };

  return (
    <>
      <div className="viewer-bar">
        <button
          className="btn btn-sm btn-icon"
          aria-label="Previous page"
          disabled={pageNo <= 1}
          onClick={() => onPage(pageNo - 1)}
        >
          <ChevronLeft size={15} aria-hidden />
        </button>
        <span className="small" aria-live="polite">
          Page {pageNo} of {pages.length}
        </span>
        <button
          className="btn btn-sm btn-icon"
          aria-label="Next page"
          disabled={pageNo >= pages.length}
          onClick={() => onPage(pageNo + 1)}
        >
          <ChevronRight size={15} aria-hidden />
        </button>
        <span className="tag" title="Where this page's text comes from">
          {page.data?.text_source === "pdf_text" && "PDF text layer"}
          {page.data?.text_source === "ocr" && "OCR text"}
          {page.data?.text_source === "plain" && "Plain text file"}
          {page.data?.text_source === "none" && "No text layer"}
        </span>
        <div className="spacer" />
        {hasImage && (
          <div className="segmented" role="group" aria-label="View">
            <button aria-pressed={effectiveView === "image"} onClick={() => setView("image")}>
              <ImageIcon size={13} aria-hidden style={{ verticalAlign: -2 }} /> Page
            </button>
            <button aria-pressed={effectiveView === "text"} onClick={() => setView("text")}>
              <ScanText size={13} aria-hidden style={{ verticalAlign: -2 }} /> Text
            </button>
          </div>
        )}
        {effectiveView === "image" ? (
          <div className="row" style={{ gap: 2 }}>
            <button
              className="btn btn-sm btn-icon"
              aria-label="Zoom out"
              disabled={zoom <= ZOOMS[0]}
              onClick={() => setZoom(ZOOMS[Math.max(0, ZOOMS.indexOf(zoom) - 1)])}
            >
              <Minus size={14} aria-hidden />
            </button>
            <span className="xs muted mono" style={{ width: 40, textAlign: "center" }}>
              {Math.round(zoom * 100)}%
            </span>
            <button
              className="btn btn-sm btn-icon"
              aria-label="Zoom in"
              disabled={zoom >= ZOOMS[ZOOMS.length - 1]}
              onClick={() => setZoom(ZOOMS[Math.min(ZOOMS.length - 1, ZOOMS.indexOf(zoom) + 1)])}
            >
              <Plus size={14} aria-hidden />
            </button>
          </div>
        ) : (
          <label className="check xs">
            <input type="checkbox" checked={mono} onChange={(e) => setMono(e.target.checked)} />
            Fixed-width columns
          </label>
        )}
      </div>
      {hl && (
        <div className="viewer-note" role="status">
          <span>
            Highlighting <strong>{hl.label}</strong>
            {effectiveView === "image" &&
              !canDrawBoxes &&
              ". This page has no positional text, so the passage is marked in the text view."}
            {effectiveView === "image" &&
              canDrawBoxes &&
              boxes.length === 0 &&
              ". No word positions match this span."}
          </span>
        </div>
      )}
      <div className="viewer-scroll" ref={scroller} data-testid="page-viewer">
        {page.isPending ? (
          <Skeleton rows={12} />
        ) : page.error ? (
          <ErrorState error={page.error} onRetry={() => page.refetch()} />
        ) : effectiveView === "image" ? (
          <div
            className="page-frame"
            style={{ width: `${baseCss * zoom}px`, maxWidth: zoom <= 1 ? "100%" : "none" }}
            data-testid={`page-image-${pageNo}`}
          >
            {/* Rendered server-side by PDFium to PNG: no PDF JavaScript, forms or links ever run here. */}
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img
              src={`${ws.base}/documents/${documentId}/pages/${pageNo}/image`}
              alt={`Page ${pageNo} of the document`}
              width={meta.image_width ?? undefined}
              height={meta.image_height ?? undefined}
              draggable={false}
            />
            {canDrawBoxes &&
              boxes.map((b, i) => (
                <span
                  key={i}
                  className="ev-box active"
                  data-testid="evidence-box"
                  style={{
                    left: `${(b[0] / width) * 100}%`,
                    top: `${(b[1] / height) * 100}%`,
                    width: `${((b[2] - b[0]) / width) * 100}%`,
                    height: `${((b[3] - b[1]) / height) * 100}%`,
                  }}
                />
              ))}
          </div>
        ) : text ? (
          <div className={`text-page ${mono ? "tabular" : ""}`} data-testid="page-text">
            {textBody()}
          </div>
        ) : (
          <div className="state">
            <h3>No text on this page</h3>
            <p>
              The page is an image and OCR is not available on this server, so nothing could be read. Install
              Tesseract (OCR_PROVIDER=tesseract) and reprocess, or review the page image.
            </p>
          </div>
        )}
      </div>
    </>
  );
}
