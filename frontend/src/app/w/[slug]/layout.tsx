"use client";

import { useParams, usePathname, useRouter } from "next/navigation";
import { useEffect, useMemo } from "react";

import AppShell from "@/components/AppShell";
import { ErrorState, Skeleton } from "@/components/States";
import { ApiError } from "@/lib/api";
import { makeWorkspace, useMe, WorkspaceProvider } from "@/lib/workspace";

export default function WorkspaceLayout({ children }: { children: React.ReactNode }) {
  const { slug } = useParams<{ slug: string }>();
  const me = useMe();
  const router = useRouter();
  const path = usePathname();
  const unauth = me.error instanceof ApiError && me.error.status === 401;

  useEffect(() => {
    if (unauth) router.replace(`/login?next=${encodeURIComponent(path)}`);
  }, [unauth, router, path]);

  const ctx = useMemo(() => (me.data ? makeWorkspace(me.data, slug) : null), [me.data, slug]);

  if (me.isPending || unauth) return <Skeleton rows={8} />;
  if (me.error) return <ErrorState error={me.error} onRetry={() => me.refetch()} />;
  if (!ctx) {
    return (
      <div className="state">
        <h1>Workspace not found</h1>
        <p>It doesn&apos;t exist or you are not a member. Workspaces you can open:</p>
        <ul>
          {me.data?.workspaces.map((w) => (
            <li key={w.slug}>
              <a href={`/w/${w.slug}/inbox`}>{w.name}</a>
            </li>
          ))}
        </ul>
      </div>
    );
  }
  return (
    <WorkspaceProvider value={ctx}>
      <AppShell>{children}</AppShell>
    </WorkspaceProvider>
  );
}
