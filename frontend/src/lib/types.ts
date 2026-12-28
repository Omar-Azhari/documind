import type { components } from "./api-schema";

type S = components["schemas"];

export type Me = S["MeOut"];
export type WorkspaceRef = S["WorkspaceRef"];
export type UserRef = S["UserRef"];
export type Flag = S["FlagOut"];
export type Job = S["JobOut"];
export type StageAttempt = S["StageAttemptOut"];
export type DocumentSummary = S["DocumentSummary"];
export type DocumentList = S["DocumentList"];
export type DocumentDetail = S["DocumentDetail"];
export type Version = S["VersionOut"];
export type PageMeta = S["PageMeta"];
export type PageOut = S["PageOut"];
export type Field = S["FieldOut"];
export type Run = S["RunOut"];
export type Blocker = S["Blocker"];
export type UploadOut = S["UploadOut"];
export type UploadResult = S["UploadResultOut"];
export type FieldActionOut = S["FieldActionOut"];
export type HistoryEntry = S["HistoryEntry"];
export type CommentOut = S["CommentOut"];
export type SearchOut = S["SearchOut"];
export type SearchHit = S["SearchHit"];
export type AnswerOut = S["AnswerOut"];
export type Citation = S["CitationOut"];
export type ExportOut = S["ExportOut"];
export type TemplateOut = S["TemplateOut"];
export type TemplateVersion = S["TemplateVersionOut"];
export type EvalRun = S["EvalRunOut"];
export type EvalItem = S["EvalItemOut"];
export type Member = S["MemberOut"];

export type Role = "viewer" | "reviewer" | "admin";
export type DocStatus =
  "queued" | "processing" | "needs_review" | "ready" | "approved" | "rejected" | "indexed" | "failed";

export type Issue = {
  code: string;
  severity: "error" | "warning" | "info";
  message: string;
  source?: string;
  resolved?: boolean;
  row?: number;
};

export type Evidence = {
  page: number;
  start: number;
  end: number;
  text?: string;
  line?: string;
  boxes: number[][];
  coordinate_source: string;
  rows?: { page: number; start: number; end: number; text: string; boxes: number[][] }[];
};

export type Money = { amount: string; minor: number; currency: string };

export type SnippetSegment = { text: string; hl: boolean };

export type Permission = {
  permission: string;
  min_role: Role;
  description: string;
  roles: Record<Role, boolean>;
};

export type SettingsOut = {
  workspace: { slug: string; name: string };
  role: Role;
  permissions: Permission[];
  preferences: {
    date_order: "DMY" | "MDY";
    low_confidence_threshold: number;
    retention_days: number;
  };
  retention: { days: number; documents_past_retention: number };
  providers: {
    extraction: { provider: string; label: string };
    embeddings: { provider: string; label: string };
    ocr: { provider: string; available: boolean; engine: string };
    storage: string;
    queue: string;
  };
  limits: {
    upload_max_mb: number;
    upload_max_files: number;
    pdf_max_pages: number;
    parse_timeout_seconds: number;
  };
  workers: { worker_id: string; status: string; last_seen_seconds: number }[];
};

export type ExportPreview = {
  included: {
    id: string;
    title: string;
    doc_type: string;
    revision: number;
    reference: string | null;
    total: Money | null;
    fields_corrected: number;
    line_items: number;
    open_warnings: { code: string; message: string }[];
  }[];
  excluded: { id: string; title: string; status: string; reason: string }[];
  totals_by_currency: { currency: string; minor: number; amount: string }[];
};

export type AuditItem = {
  id: number;
  at: string;
  action: string;
  entity_type: string;
  entity_id: string | null;
  actor: UserRef | null;
  data: Record<string, unknown>;
  request_id: string | null;
};

export type IntegrationsOut = {
  accounting_sandbox: {
    enabled: boolean;
    url: string | null;
    secret_set: boolean;
    allowed_hosts: string[];
    suggested_url: string;
    note: string;
  };
  deliveries: {
    id: string;
    event: string;
    status: string;
    attempts: number;
    response_code: number | null;
    error: string | null;
    created_at: string;
  }[];
  receipts: {
    id: string;
    event: string;
    signature_valid: boolean;
    note: string;
    received_at: string;
    reference: string | null;
  }[];
};

export type EvalOverview = {
  dataset: {
    name: string;
    version: string;
    checksum: string;
    description?: string;
    items: number;
    categories: Record<string, number>;
    retrieval_queries: number;
    qa_queries: number;
    normalisation?: Record<string, string>;
    registered: boolean;
  };
  runs: EvalRun[];
};
