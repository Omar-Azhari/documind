"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Braces,
  FileStack,
  FlaskConical,
  Inbox,
  ListChecks,
  LogOut,
  Menu,
  Search,
  Settings,
  X,
} from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { api } from "@/lib/api";
import type { DocumentList } from "@/lib/types";
import { roleLabel, useWorkspace } from "@/lib/workspace";

const NAV = [
  { href: "inbox", label: "Inbox", Icon: Inbox },
  { href: "documents", label: "Documents", Icon: FileStack },
  { href: "review", label: "Review Queue", Icon: ListChecks },
  { href: "search", label: "Search", Icon: Search },
  { href: "templates", label: "Templates", Icon: Braces },
  { href: "evaluations", label: "Evaluations", Icon: FlaskConical },
  { href: "settings", label: "Settings", Icon: Settings },
];

function useOnline(): boolean {
  const [online, setOnline] = useState(true);
  useEffect(() => {
    const update = () => setOnline(navigator.onLine);
    update();
    window.addEventListener("online", update);
    window.addEventListener("offline", update);
    return () => {
      window.removeEventListener("online", update);
      window.removeEventListener("offline", update);
    };
  }, []);
  return online;
}

export default function AppShell({ children }: { children: React.ReactNode }) {
  const ws = useWorkspace();
  const path = usePathname();
  const router = useRouter();
  const qc = useQueryClient();
  const online = useOnline();
  const [open, setOpen] = useState(false);
  // close the mobile nav whenever the route changes
  const [lastPath, setLastPath] = useState(path);
  if (path !== lastPath) {
    setLastPath(path);
    setOpen(false);
  }

  const counts = useQuery({
    queryKey: ["counts", ws.slug],
    queryFn: () => api.get<DocumentList>(`${ws.base}/documents?page_size=1`),
    refetchInterval: 15_000,
    select: (d) => d.counts,
  });
  const reviewCount = counts.data ? (counts.data.needs_review ?? 0) + (counts.data.ready ?? 0) : null;

  const logout = async () => {
    try {
      await api.post("/api/auth/logout");
    } finally {
      qc.clear();
      router.replace("/login");
    }
  };

  return (
    <div className="shell">
      <a href="#main" className="skip-link">
        Skip to content
      </a>
      <nav className="nav" aria-label="Main" data-open={open}>
        <div className="row">
          <Link href={`/w/${ws.slug}/inbox`} className="wordmark" aria-label="DocuMind, go to Inbox">
            <span className="label">DocuMind</span>
            <span className="wordmark-short" aria-hidden>
              Dm
            </span>
            <span className="wordmark-sub">review desk</span>
          </Link>
          {open && (
            <button
              className="btn btn-ghost btn-icon show-mobile"
              aria-label="Close menu"
              onClick={() => setOpen(false)}
            >
              <X size={18} aria-hidden />
            </button>
          )}
        </div>
        {ws.me.workspaces.length > 1 ? (
          <div className="ws-switch">
            <label htmlFor="ws-switch" className="sr-only">
              Workspace
            </label>
            <select
              id="ws-switch"
              className="select select-sm"
              value={ws.slug}
              onChange={(e) => router.push(`/w/${e.target.value}/inbox`)}
            >
              {ws.me.workspaces.map((w) => (
                <option key={w.slug} value={w.slug}>
                  {w.name}
                </option>
              ))}
            </select>
          </div>
        ) : (
          <div className="ws-switch small muted" style={{ padding: "0 8px" }}>
            {ws.name}
          </div>
        )}
        <ul className="nav-list">
          {NAV.map(({ href, label, Icon }) => {
            const url = `/w/${ws.slug}/${href}`;
            const active =
              path === url || path.startsWith(url + "/") || (href === "review" && path.includes("/exports"));
            return (
              <li key={href}>
                <Link
                  href={url}
                  className="nav-link"
                  aria-current={active ? "page" : undefined}
                  title={label}
                >
                  <Icon size={17} aria-hidden />
                  <span className="label">{label}</span>
                  {href === "review" && reviewCount !== null && reviewCount > 0 && (
                    <span className="nav-count" aria-label={`${reviewCount} waiting`}>
                      {reviewCount}
                    </span>
                  )}
                </Link>
              </li>
            );
          })}
        </ul>
        <div className="nav-foot">
          <div className="user-box">
            <div className="label" style={{ flex: 1, minWidth: 0 }}>
              <div className="truncate" style={{ fontWeight: 500 }}>
                {ws.me.display_name}
              </div>
              <div className="xs muted">{roleLabel(ws.role)}</div>
            </div>
            <button
              className="btn btn-ghost btn-icon"
              onClick={logout}
              aria-label="Sign out"
              title="Sign out"
            >
              <LogOut size={16} aria-hidden />
            </button>
          </div>
        </div>
      </nav>
      <div className="main">
        <div className="topbar">
          <button
            className="btn btn-ghost btn-icon"
            aria-label="Open menu"
            aria-expanded={open}
            onClick={() => setOpen(true)}
          >
            <Menu size={18} aria-hidden />
          </button>
          <span style={{ fontWeight: 600 }}>DocuMind</span>
          <span className="muted small truncate">{ws.name}</span>
        </div>
        {!online && (
          <div className="offline-banner" role="status">
            You are offline. Changes can&apos;t be saved until the connection returns; nothing has been lost.
          </div>
        )}
        <main id="main" tabIndex={-1} style={{ outline: "none", minWidth: 0 }}>
          {children}
        </main>
      </div>
    </div>
  );
}

export function PageHead({
  title,
  children,
  crumbs,
}: {
  title: React.ReactNode;
  children?: React.ReactNode;
  crumbs?: React.ReactNode;
}) {
  return (
    <header className="page-head">
      <div style={{ minWidth: 0 }}>
        {crumbs && <div className="crumbs">{crumbs}</div>}
        <h1>{title}</h1>
      </div>
      <div className="spacer" />
      {children && <div className="row-wrap">{children}</div>}
    </header>
  );
}
