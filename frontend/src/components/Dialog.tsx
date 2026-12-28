"use client";

import { useEffect, useRef, useState } from "react";

/** Native <dialog>: focus trapping, Escape and inert background come from the browser. */
export function Dialog({
  open,
  onClose,
  title,
  children,
  footer,
  labelledBy = "dialog-title",
}: {
  open: boolean;
  onClose: () => void;
  title: string;
  children: React.ReactNode;
  footer: React.ReactNode;
  labelledBy?: string;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const d = ref.current;
    if (!d) return;
    if (open && !d.open) d.showModal();
    if (!open && d.open) d.close();
  }, [open]);
  return (
    <dialog ref={ref} className="dialog" aria-labelledby={labelledBy} onClose={onClose} onCancel={onClose}>
      <div className="dialog-head">
        <h2 id={labelledBy}>{title}</h2>
      </div>
      <div className="dialog-body">{children}</div>
      <div className="dialog-foot">{footer}</div>
    </dialog>
  );
}

/**
 * Confirmation for destructive or irreversible actions. Optionally requires a reason, and optionally
 * requires typing a word to confirm (used for deletion).
 */
export function ConfirmDialog({
  open,
  onClose,
  onConfirm,
  title,
  body,
  confirmLabel,
  destructive = false,
  requireReason = false,
  reasonLabel = "Reason",
  typeToConfirm,
  busy = false,
  error,
}: {
  open: boolean;
  onClose: () => void;
  onConfirm: (reason: string) => void;
  title: string;
  body: React.ReactNode;
  confirmLabel: string;
  destructive?: boolean;
  requireReason?: boolean;
  reasonLabel?: string;
  typeToConfirm?: string;
  busy?: boolean;
  error?: string | null;
}) {
  const [reason, setReason] = useState("");
  const [typed, setTyped] = useState("");
  const ok =
    (!requireReason || reason.trim().length >= 3) && (!typeToConfirm || typed === typeToConfirm) && !busy;
  const close = () => {
    setReason("");
    setTyped("");
    onClose();
  };
  return (
    <Dialog
      open={open}
      onClose={close}
      title={title}
      footer={
        <>
          <button className="btn" onClick={close} type="button">
            Cancel
          </button>
          <button
            className={`btn ${destructive ? "btn-danger-solid" : "btn-primary"}`}
            disabled={!ok}
            onClick={() => onConfirm(reason.trim())}
            type="button"
          >
            {busy ? "Working…" : confirmLabel}
          </button>
        </>
      }
    >
      <div>{body}</div>
      {requireReason && (
        <div>
          <label className="field-label" htmlFor="confirm-reason">
            {reasonLabel}
          </label>
          <textarea
            id="confirm-reason"
            className="textarea"
            rows={3}
            value={reason}
            maxLength={500}
            onChange={(e) => setReason(e.target.value)}
          />
          <p className="hint">At least 3 characters. Recorded in the audit log.</p>
        </div>
      )}
      {typeToConfirm && (
        <div>
          <label className="field-label" htmlFor="confirm-type">
            Type <span className="mono">{typeToConfirm}</span> to confirm
          </label>
          <input
            id="confirm-type"
            className="input"
            value={typed}
            onChange={(e) => setTyped(e.target.value)}
            autoComplete="off"
          />
        </div>
      )}
      {error && (
        <div className="form-error" role="alert">
          {error}
        </div>
      )}
    </Dialog>
  );
}
