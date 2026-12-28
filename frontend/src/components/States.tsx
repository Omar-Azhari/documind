"use client";

import { AlertTriangle, Lock, RefreshCw } from "lucide-react";

import { ApiError, errorMessage } from "@/lib/api";

export function Skeleton({ rows = 6, height = 14 }: { rows?: number; height?: number }) {
  return (
    <div className="stack" aria-busy="true" aria-label="Loading" style={{ padding: "16px" }}>
      {Array.from({ length: rows }).map((_, i) => (
        <span key={i} className="skeleton" style={{ height, width: `${92 - ((i * 13) % 35)}%` }} />
      ))}
    </div>
  );
}

export function Empty({
  title,
  children,
  action,
  center = false,
}: {
  title: string;
  children?: React.ReactNode;
  action?: React.ReactNode;
  center?: boolean;
}) {
  return (
    <div className={`state ${center ? "state-center" : ""}`}>
      <h3>{title}</h3>
      {children && <div>{children}</div>}
      {action}
    </div>
  );
}

export function ErrorState({
  error,
  onRetry,
  title,
}: {
  error: unknown;
  onRetry?: () => void;
  title?: string;
}) {
  if (error instanceof ApiError && error.code === "permission_denied") {
    return <PermissionBlocked message={error.message} />;
  }
  const offline = error instanceof ApiError && error.code === "network_error";
  return (
    <div className="state" role="alert">
      <h3 className="row">
        <AlertTriangle size={16} aria-hidden color="var(--destructive)" />
        {title ?? (offline ? "You appear to be offline" : "This could not be loaded")}
      </h3>
      <p>{errorMessage(error)}</p>
      {error instanceof ApiError && error.requestId && (
        <p className="xs">
          Request ID <span className="mono">{error.requestId}</span>
        </p>
      )}
      {onRetry && (
        <button className="btn btn-sm" onClick={onRetry}>
          <RefreshCw size={14} aria-hidden /> Retry
        </button>
      )}
    </div>
  );
}

export function PermissionBlocked({ message }: { message: string }) {
  return (
    <div className="state">
      <h3 className="row">
        <Lock size={16} aria-hidden /> Not available for your role
      </h3>
      <p>{message}</p>
    </div>
  );
}
