from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import CSRF_COOKIE, SESSION_COOKIE, Principal, check_origin, current_principal
from app.api.schemas import MeOut, WorkspaceRef
from app.core.config import get_settings
from app.core.errors import Unauthorized
from app.core.ratelimit import get_rate_limiter
from app.core.security import new_token, token_digest, verify_password
from app.db.models import AuthSession, Membership, User, Workspace
from app.db.session import get_db
from app.domain import audit

router = APIRouter(prefix="/api/auth", tags=["auth"])


class LoginIn(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=256)


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def me_payload(db: Session, principal: Principal) -> MeOut:
    rows = db.execute(
        select(Workspace, Membership.role)
        .join(Membership, Membership.workspace_id == Workspace.id)
        .where(Membership.user_id == principal.user.id, Workspace.is_sandbox.is_(False))
        .order_by(Workspace.name)
    ).all()
    return MeOut(
        id=principal.user.id,
        email=principal.user.email,
        display_name=principal.user.display_name,
        csrf_token=principal.session.csrf_token,
        session_expires_at=principal.session.expires_at,
        workspaces=[WorkspaceRef(slug=w.slug, name=w.name, role=r) for w, r in rows],
    )


@router.post("/login", response_model=MeOut, summary="Sign in with email and password")
def login(body: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)) -> MeOut:
    check_origin(request)
    settings = get_settings()
    limiter = get_rate_limiter()
    email = body.email.strip().lower()
    limiter.check("login_ip", _client_ip(request), settings.rate_login_per_minute)
    limiter.check("login_email", email, settings.rate_login_per_minute)
    user = db.scalar(select(User).where(func.lower(User.email) == email))
    ok = verify_password(user.password_hash if user else None, body.password)
    if not ok or user is None or not user.is_active:
        audit.record(
            db,
            workspace_id=None,
            actor_id=user.id if user else None,
            action="auth.login_failed",
            entity_type="user",
            entity_id=user.id if user else None,
            data={"ip": _client_ip(request)},
        )
        db.commit()
        raise Unauthorized("Email or password is incorrect.", code="invalid_credentials")
    token = new_token()
    sess = AuthSession(
        token_hash=token_digest(token),
        user_id=user.id,
        csrf_token=new_token(24),
        expires_at=datetime.now(UTC) + timedelta(hours=settings.session_ttl_hours),
        ip=_client_ip(request),
        user_agent=(request.headers.get("user-agent") or "")[:300],
    )
    db.add(sess)
    audit.record(
        db,
        workspace_id=None,
        actor_id=user.id,
        action="auth.login",
        entity_type="user",
        entity_id=user.id,
        data={"ip": _client_ip(request)},
    )
    db.commit()
    max_age = settings.session_ttl_hours * 3600
    response.set_cookie(
        SESSION_COOKIE, token, max_age=max_age, httponly=True, secure=settings.cookie_secure, samesite="lax", path="/"
    )
    response.set_cookie(
        CSRF_COOKIE,
        sess.csrf_token,
        max_age=max_age,
        httponly=False,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
    )
    return me_payload(db, Principal(user, sess))


@router.post("/logout", status_code=204, summary="Sign out and revoke the session")
def logout(
    response: Response, principal: Principal = Depends(current_principal), db: Session = Depends(get_db)
) -> Response:
    sess = db.get(AuthSession, principal.session.id)
    if sess is not None:
        sess.revoked_at = datetime.now(UTC)
        audit.record(
            db,
            workspace_id=None,
            actor_id=principal.user.id,
            action="auth.logout",
            entity_type="user",
            entity_id=principal.user.id,
        )
        db.commit()
    response = Response(status_code=204)
    response.delete_cookie(SESSION_COOKIE, path="/")
    response.delete_cookie(CSRF_COOKIE, path="/")
    return response


@router.get("/me", response_model=MeOut, summary="Current user, CSRF token and workspaces")
def me(principal: Principal = Depends(current_principal), db: Session = Depends(get_db)) -> MeOut:
    return me_payload(db, principal)
