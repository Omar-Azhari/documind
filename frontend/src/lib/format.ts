import type { Money } from "./types";

const EXPONENT: Record<string, number> = { JPY: 0, KRW: 0, BHD: 3, KWD: 3, OMR: 3 };

export function isMoney(v: unknown): v is Money {
  return !!v && typeof v === "object" && "minor" in v && "currency" in v;
}

/** Exact formatting from minor units: never goes through floating point. */
export function formatMoney(m: Money | null | undefined): string {
  if (!m) return "—";
  const exp = EXPONENT[m.currency] ?? 2;
  const neg = m.minor < 0;
  const digits = Math.abs(m.minor)
    .toString()
    .padStart(exp + 1, "0");
  const whole = digits.slice(0, digits.length - exp) || "0";
  const frac = exp ? digits.slice(-exp) : "";
  const grouped = whole.replace(/\B(?=(\d{3})+(?!\d))/g, ",");
  return `${neg ? "−" : ""}${grouped}${frac ? "." + frac : ""} ${m.currency}`;
}

export function formatMinor(minor: number, currency: string): string {
  return formatMoney({ amount: "", minor, currency });
}

const DATE_FMT = new Intl.DateTimeFormat("en-GB", {
  day: "2-digit",
  month: "short",
  year: "numeric",
  timeZone: "UTC",
});
const DATETIME_FMT = new Intl.DateTimeFormat("en-GB", {
  day: "2-digit",
  month: "short",
  hour: "2-digit",
  minute: "2-digit",
});

/** Document dates are calendar dates (no timezone); show them unambiguously, e.g. 03 Apr 2026. */
export function formatDate(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso.length === 10 ? `${iso}T00:00:00Z` : iso);
  return Number.isNaN(d.getTime()) ? iso : DATE_FMT.format(d);
}

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : DATETIME_FMT.format(d);
}

export function relativeTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const diff = (Date.now() - new Date(iso).getTime()) / 1000;
  if (diff < 45) return "just now";
  if (diff < 3600) return `${Math.round(diff / 60)} min ago`;
  if (diff < 86400) return `${Math.round(diff / 3600)} h ago`;
  if (diff < 86400 * 7) return `${Math.round(diff / 86400)} d ago`;
  return formatDate(iso);
}

export function formatBytes(n: number | null | undefined): string {
  if (n === null || n === undefined) return "—";
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}

export function formatMs(ms: number | null | undefined): string {
  if (ms === null || ms === undefined) return "—";
  if (ms < 1000) return `${ms} ms`;
  return `${(ms / 1000).toFixed(1)} s`;
}

export const DOC_TYPE_LABEL: Record<string, string> = {
  invoice: "Invoice",
  purchase_order: "Purchase order",
  policy: "Policy",
  unknown: "Unclassified",
};

export function pct(v: number | null | undefined, digits = 1): string {
  if (v === null || v === undefined) return "—";
  return `${(v * 100).toFixed(digits)}%`;
}

/** Display any extracted value in the same style the reviewer types it. */
export function formatValue(valueType: string, v: unknown): string {
  if (v === null || v === undefined || v === "") return "";
  if (valueType === "money" && isMoney(v)) return formatMoney(v);
  if (valueType === "date" && typeof v === "string") return formatDate(v);
  if (valueType === "table" && Array.isArray(v)) return `${v.length} row${v.length === 1 ? "" : "s"}`;
  if (typeof v === "object") return JSON.stringify(v);
  return String(v);
}

/** Pre-fill for the edit box: the canonical form the API accepts. */
export function editableValue(valueType: string, v: unknown): string {
  if (v === null || v === undefined) return "";
  if (valueType === "money" && isMoney(v)) return v.amount;
  if (typeof v === "object") return JSON.stringify(v);
  return String(v);
}

export function confidenceBand(
  c: number | null | undefined,
  threshold = 0.6,
): "low" | "medium" | "high" | "none" {
  if (c === null || c === undefined) return "none";
  if (c < threshold) return "low";
  if (c < 0.85) return "medium";
  return "high";
}

/**
 * Scrolls `el` into the middle of its nearest scrollable ancestor only. Element.scrollIntoView also
 * scrolls the window, which shifts the fixed workstation layout and hides its header.
 */
export function scrollIntoContainer(el: Element | null | undefined, smooth = false): void {
  if (!el) return;
  let box = el.parentElement;
  while (box) {
    const style = getComputedStyle(box);
    if (/(auto|scroll)/.test(style.overflowY) && box.scrollHeight > box.clientHeight) break;
    box = box.parentElement;
  }
  if (!box) return;
  const r = el.getBoundingClientRect();
  const b = box.getBoundingClientRect();
  const top = box.scrollTop + (r.top - b.top) - (b.height - r.height) / 2;
  box.scrollTo({ top: Math.max(0, top), behavior: smooth ? "smooth" : "auto" });
}
