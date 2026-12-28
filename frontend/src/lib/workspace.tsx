"use client";

import { useQuery } from "@tanstack/react-query";
import { createContext, useContext } from "react";

import { api } from "./api";
import type { Me, Role } from "./types";

/**
 * Mirror of backend app/api/permissions.py, used only to disable controls with an explanation.
 * The API enforces every permission on its own; this map never grants anything.
 */
const MIN_ROLE: Record<string, Role> = {
  "document.read": "viewer",
  "search.use": "viewer",
  "evaluation.read": "viewer",
  "template.read": "viewer",
  "document.upload": "reviewer",
  "document.review": "reviewer",
  "document.approve": "reviewer",
  "document.assign": "reviewer",
  "document.reprocess": "reviewer",
  "document.comment": "reviewer",
  "export.create": "reviewer",
  "audit.read": "reviewer",
  "document.delete": "admin",
  "template.edit": "admin",
  "evaluation.run": "admin",
  "settings.edit": "admin",
  "members.manage": "admin",
  "retention.purge": "admin",
};
const RANK: Record<Role, number> = { viewer: 1, reviewer: 2, admin: 3 };
const ROLE_LABEL: Record<Role, string> = { viewer: "Viewer", reviewer: "Reviewer", admin: "Admin" };

export function roleLabel(r: Role): string {
  return ROLE_LABEL[r];
}

export type WorkspaceCtx = {
  slug: string;
  name: string;
  role: Role;
  me: Me;
  can: (permission: string) => boolean;
  /** Human reason shown next to a disabled control. */
  why: (permission: string) => string;
  base: string;
};

const Ctx = createContext<WorkspaceCtx | null>(null);

export function makeWorkspace(me: Me, slug: string): WorkspaceCtx | null {
  const ws = me.workspaces.find((w) => w.slug === slug);
  if (!ws) return null;
  const role = ws.role as Role;
  const can = (p: string) => RANK[role] >= RANK[MIN_ROLE[p] ?? "admin"];
  return {
    slug,
    name: ws.name,
    role,
    me,
    can,
    why: (p) =>
      can(p)
        ? ""
        : `Requires the ${ROLE_LABEL[MIN_ROLE[p] ?? "admin"]} role. You are a ${ROLE_LABEL[role]} here.`,
    base: `/api/w/${slug}`,
  };
}

export const WorkspaceProvider = Ctx.Provider;

export function useWorkspace(): WorkspaceCtx {
  const v = useContext(Ctx);
  if (!v) throw new Error("useWorkspace outside a workspace");
  return v;
}

export function useMe() {
  return useQuery({
    queryKey: ["me"],
    queryFn: () => api.get<Me>("/api/auth/me"),
    retry: false,
    staleTime: 60_000,
  });
}
