"""Request dependencies: authentication (server-side sessions), CSRF, tenancy and permissions.

Tenancy rule: every workspace route resolves the workspace from the URL *and* the caller's membership in one
query. A non-member gets 404 (not 403) so workspace slugs cannot be probed. Every query below that touches
tenant data filters on that workspace id.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from fastapi import Depends, Path, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.permissions import PERMISSIONS, allowed
from app.core.config import get_settings
from app.core.errors import Forbidden, NotFound, Unauthorized
from app.core.security import constant_time_equals, token_digest
from app.db.models import AuthSession, Document, Membership, User, Workspace
from app.db.session import get_db

SESSION_COOKIE = "dm_session"
CSRF_COOKIE = "dm_csrf"
CSRF_HEADER = "x-csrf-token"
UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}


@dataclass
class Principal:
    user: User
    session: AuthSession


@dataclass
class WorkspaceContext:
    workspace: Workspace
    user: User
    role: str
    session: AuthSession

    def can(self, permission: str) -> bool:
        return allowed(self.role, permission)


def check_origin(request: Request) -> None:
    """Reject cross-site state-changing requests. Browsers send Origin on POST/PUT/PATCH/DELETE."""
    if request.method not in UNSAFE:
        return
    origin = request.headers.get("origin")
    if origin is None:
        return  # non-browser clients (CLI, tests); the CSRF token is still required for cookie sessions
    host_origin = f"{request.url.scheme}://{request.headers.get('host', '')}"
    if origin not in get_settings().allowed_origins and origin != host_origin:
        raise Forbidden("Cross-origin request blocked.", code="bad_origin")


def current_principal(request: Request, db: Session = Depends(get_db)) -> Principal:
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        raise Unauthorized("Sign in to continue.")
    now = datetime.now(UTC)
    sess = db.scalar(
        select(AuthSession).where(
            AuthSession.token_hash == token_digest(token),
            AuthSession.revoked_at.is_(None),
            AuthSession.expires_at > now,
        )
    )
    if sess is None:
        raise Unauthorized("Your session has expired. Sign in again.", code="session_expired")
    user = db.get(User, sess.user_id)
    if user is None or not user.is_active:
        raise Unauthorized("This account is disabled.")
    if request.method in UNSAFE:
        check_origin(request)
        if not constant_time_equals(request.headers.get(CSRF_HEADER), sess.csrf_token):
            raise Forbidden("Missing or invalid CSRF token. Reload the page and try again.", code="csrf_failed")
    if now - sess.last_seen_at > timedelta(minutes=1):
        sess.last_seen_at = now
        db.commit()
    request.state.user_id = str(user.id)
    return Principal(user, sess)


def workspace_context(
    request: Request,
    slug: str = Path(..., pattern=r"^[a-z0-9][a-z0-9-]{1,62}$"),
    principal: Principal = Depends(current_principal),
    db: Session = Depends(get_db),
) -> WorkspaceContext:
    row = db.execute(
        select(Workspace, Membership.role)
        .join(Membership, Membership.workspace_id == Workspace.id)
        .where(Workspace.slug == slug, Membership.user_id == principal.user.id, Workspace.is_sandbox.is_(False))
    ).first()
    if row is None:
        raise NotFound("Workspace not found.")
    ws, role = row
    request.state.workspace = ws.slug
    return WorkspaceContext(ws, principal.user, role, principal.session)


def require(permission: str) -> Callable[..., WorkspaceContext]:
    if permission not in PERMISSIONS:
        raise ValueError(permission)

    def dep(ctx: WorkspaceContext = Depends(workspace_context)) -> WorkspaceContext:
        if not ctx.can(permission):
            need = PERMISSIONS[permission][0]
            raise Forbidden(
                f"Your role ({ctx.role}) cannot do this. It needs {need} access.",
                code="permission_denied",
                details={"permission": permission, "required_role": need, "role": ctx.role},
            )
        return ctx

    return dep


def get_document(db: Session, ctx: WorkspaceContext, document_id: uuid.UUID, lock: bool = False) -> Document:
    q = select(Document).where(Document.id == document_id, Document.workspace_id == ctx.workspace.id)
    if lock:
        q = q.with_for_update()
    doc = db.scalar(q)
    if doc is None:
        raise NotFound("Document not found.")
    return doc
