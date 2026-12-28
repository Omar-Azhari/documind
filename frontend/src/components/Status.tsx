import {
  AlertCircle,
  AlertTriangle,
  BadgeCheck,
  BookOpen,
  CheckCircle2,
  Circle,
  CircleDashed,
  CircleDot,
  Info,
  XCircle,
} from "lucide-react";

import { confidenceBand } from "@/lib/format";
import type { Flag, Issue, Job } from "@/lib/types";

const STATUS: Record<string, { label: string; Icon: typeof Circle }> = {
  queued: { label: "Queued", Icon: CircleDashed },
  processing: { label: "Processing", Icon: CircleDot },
  needs_review: { label: "Needs review", Icon: AlertTriangle },
  ready: { label: "Ready to approve", Icon: CheckCircle2 },
  approved: { label: "Approved", Icon: BadgeCheck },
  rejected: { label: "Rejected", Icon: XCircle },
  indexed: { label: "Indexed", Icon: BookOpen },
  failed: { label: "Failed", Icon: XCircle },
};

/** Status = glyph + word + colour, so it never depends on colour alone. */
export function StatusBadge({ status }: { status: string }) {
  const s = STATUS[status] ?? { label: status, Icon: Circle };
  return (
    <span className={`status status-${status}`} data-testid="doc-status">
      <s.Icon size={14} aria-hidden />
      {s.label}
    </span>
  );
}

export const STATUS_LABEL = Object.fromEntries(Object.entries(STATUS).map(([k, v]) => [k, v.label]));

const STAGE_LABEL: Record<string, string> = {
  parse: "Parse",
  classify: "Classify",
  extract: "Extract",
  validate: "Validate",
  index: "Index",
  finalize: "Finalize",
  deliver: "Deliver",
  evaluate: "Evaluate",
};

export function stageLabel(s: string | null | undefined): string {
  return s ? (STAGE_LABEL[s] ?? s) : "";
}

/** Progress from the job ledger: completed stages / total stages. */
export function JobProgress({ job }: { job: Job | null | undefined }) {
  if (!job || job.status === "succeeded") return null;
  if (job.status === "failed")
    return (
      <span className="progress" title={job.last_error ?? undefined}>
        Stopped at {stageLabel(job.current_stage) || "start"} · attempt {job.attempts}/{job.max_attempts}
      </span>
    );
  const p = job.progress;
  return (
    <span className="progress" aria-label={`${p.completed} of ${p.total} stages complete`}>
      <span className="progress-track" aria-hidden>
        <span className="progress-fill" style={{ transform: `scaleX(${p.percent / 100})` }} />
      </span>
      {p.completed}/{p.total}
      {job.status === "running" && p.current_stage ? ` · ${stageLabel(p.current_stage)}` : ""}
      {job.status === "queued" && job.attempts > 0 ? ` · retry ${job.attempts + 1} queued` : ""}
    </span>
  );
}

const SEV_ICON = { error: AlertCircle, warning: AlertTriangle, info: Info };

export function FlagChip({ flag }: { flag: Pick<Flag, "code" | "severity" | "message"> }) {
  const Icon = SEV_ICON[flag.severity as keyof typeof SEV_ICON] ?? Info;
  return (
    <span className={`flag flag-${flag.severity}`} title={flag.message}>
      <Icon size={12} aria-hidden />
      {flag.code.replaceAll("_", " ")}
    </span>
  );
}

export function FlagSummary({ flags, max = 2 }: { flags: Flag[]; max?: number }) {
  if (!flags.length) return <span className="muted xs">None</span>;
  const order = { error: 0, warning: 1, info: 2 } as Record<string, number>;
  const sorted = [...flags].sort((a, b) => (order[a.severity] ?? 3) - (order[b.severity] ?? 3));
  return (
    <span className="row-wrap" style={{ gap: 4 }}>
      {sorted.slice(0, max).map((f, i) => (
        <FlagChip key={`${f.code}-${f.field ?? ""}-${i}`} flag={f} />
      ))}
      {sorted.length > max && <span className="xs muted">+{sorted.length - max}</span>}
    </span>
  );
}

export function IssueList({ issues }: { issues: Issue[] }) {
  if (!issues.length) return null;
  return (
    <ul className="issues">
      {issues.map((i, n) => {
        const Icon = i.resolved ? CheckCircle2 : (SEV_ICON[i.severity] ?? Info);
        return (
          <li key={`${i.code}-${n}`} className={i.resolved ? "issue-resolved" : `issue-${i.severity}`}>
            <Icon size={13} aria-hidden />
            <span>
              <span className="sr-only">{i.resolved ? "Resolved" : i.severity}: </span>
              <span className="issue-msg">{i.message}</span>
              {i.resolved && <span className="muted"> (resolved by review)</span>}
            </span>
          </li>
        );
      })}
    </ul>
  );
}

/**
 * Confidence is a documented heuristic, not a probability: show a band word, three ticks and the raw score.
 * Never a percentage.
 */
export function Confidence({
  value,
  threshold = 0.6,
}: {
  value: number | null | undefined;
  threshold?: number;
}) {
  const band = confidenceBand(value, threshold);
  if (band === "none") return <span className="conf">No score</span>;
  const on = band === "low" ? 1 : band === "medium" ? 2 : 3;
  const word = band === "low" ? "Low" : band === "medium" ? "Medium" : "High";
  return (
    <span
      className={`conf ${band === "low" ? "conf-low" : ""}`}
      title={`Heuristic score ${value?.toFixed(2)} (uncalibrated). Built from rule, label and validation signals.`}
    >
      <span className="conf-bar" aria-hidden>
        {[1, 2, 3].map((i) => (
          <i key={i} className={i <= on ? "on" : ""} />
        ))}
      </span>
      {word} <span className="mono">{value?.toFixed(2)}</span>
    </span>
  );
}
