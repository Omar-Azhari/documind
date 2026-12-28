"""Test configuration. Integration tests use a real PostgreSQL + pgvector database (DATABASE_URL_TEST, default
`documind_test` on the dev stack) and the real filesystem storage adapter in a temporary directory."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

_TMP = Path(tempfile.mkdtemp(prefix="documind-test-"))
os.environ.setdefault(
    "DATABASE_URL", os.environ.get("DATABASE_URL_TEST", "postgresql+psycopg://postgres@127.0.0.1:54329/documind_test")
)
os.environ["APP_ENV"] = "test"
os.environ["STORAGE_BACKEND"] = "filesystem"
os.environ["STORAGE_DIR"] = str(_TMP / "storage")
os.environ["JOB_BACKOFF_BASE_SECONDS"] = "0"
os.environ["LOG_JSON"] = "false"
os.environ["LOG_LEVEL"] = "WARNING"

import uuid  # noqa: E402
from collections.abc import Iterator  # noqa: E402
from typing import Any  # noqa: E402

import pytest  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
GOLDEN_INVOICE = REPO / "fixtures" / "golden" / "invoice-tamarack-TFS-2219-3pages.pdf"
GOLDEN_PO = REPO / "fixtures" / "golden" / "purchase-order-PO-2026-0418.pdf"
INVALID = REPO / "fixtures" / "invalid"
CORPUS = REPO / "eval" / "corpus" / "v1" / "files"
PASSWORD = "correct-horse-battery-1"


def _db_available() -> bool:
    try:
        eng = create_engine(os.environ["DATABASE_URL"])
        with eng.connect() as c:
            c.execute(text("select 1"))
        eng.dispose()
        return True
    except Exception:
        return False


DB_OK = _db_available()


@pytest.fixture(scope="session")
def migrated() -> Iterator[None]:
    if not DB_OK:
        pytest.skip("PostgreSQL test database not reachable (run `python scripts/devstack.py up`)")
    from alembic import command
    from alembic.config import Config

    eng = create_engine(os.environ["DATABASE_URL"])
    with eng.begin() as c:
        c.execute(text("drop schema if exists public cascade"))
        c.execute(text("create schema public"))
        c.execute(text("create extension if not exists vector"))
    eng.dispose()
    backend = Path(__file__).resolve().parents[1]
    cfg = Config(str(backend / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend / "migrations"))
    command.upgrade(cfg, "head")
    yield


@pytest.fixture()
def db(migrated: None) -> Iterator[Any]:
    from app.db.session import get_engine, new_session

    with get_engine().begin() as c:
        tables = [
            r[0]
            for r in c.execute(
                text("select tablename from pg_tables where schemaname='public' and tablename <> 'alembic_version'")
            )
        ]
        c.execute(text("alter table audit_events disable trigger audit_events_append_only"))
        c.execute(text("truncate " + ", ".join(f'"{t}"' for t in tables) + " restart identity cascade"))
        c.execute(text("alter table audit_events enable trigger audit_events_append_only"))
    s = new_session()
    try:
        yield s
    finally:
        s.rollback()
        s.close()


@pytest.fixture()
def world(db: Any) -> dict[str, Any]:
    """Two workspaces and four users with different roles."""
    from app.core.security import hash_password
    from app.db.models import Membership, User, Workspace
    from app.domain.template_store import ensure_default_templates

    ws_a = Workspace(slug="acme-ops", name="Acme Operations", settings={"date_order": "DMY"})
    ws_b = Workspace(slug="birch-co", name="Birch Co", settings={"date_order": "MDY"})
    db.add_all([ws_a, ws_b])
    db.flush()
    pw = hash_password(PASSWORD)
    users = {}
    for key, name in [
        ("admin", "Ann Admin"),
        ("reviewer", "Rex Reviewer"),
        ("viewer", "Val Viewer"),
        ("outsider", "Otto Outsider"),
    ]:
        u = User(email=f"{key}@example.test", display_name=name, password_hash=pw)
        db.add(u)
        db.flush()
        users[key] = u
    for key in ("admin", "reviewer", "viewer"):
        db.add(Membership(workspace_id=ws_a.id, user_id=users[key].id, role=key))
    db.add(Membership(workspace_id=ws_b.id, user_id=users["outsider"].id, role="admin"))
    ensure_default_templates(db, ws_a, users["admin"])
    ensure_default_templates(db, ws_b, users["outsider"])
    db.commit()
    return {"a": ws_a, "b": ws_b, **users}


class Api:
    """TestClient wrapper that logs in once and sends the CSRF header on unsafe requests."""

    def __init__(self, client: Any, email: str) -> None:
        self.c = client
        r = client.post("/api/auth/login", json={"email": email, "password": PASSWORD})
        assert r.status_code == 200, r.text
        self.csrf = r.json()["csrf_token"]
        self.me = r.json()

    def get(self, url: str, **kw: Any) -> Any:
        return self.c.get(url, **kw)

    def _h(self, kw: dict[str, Any]) -> dict[str, Any]:
        headers = dict(kw.pop("headers", {}) or {})
        headers.setdefault("X-CSRF-Token", self.csrf)
        kw["headers"] = headers
        return kw

    def post(self, url: str, **kw: Any) -> Any:
        return self.c.post(url, **self._h(kw))

    def patch(self, url: str, **kw: Any) -> Any:
        return self.c.patch(url, **self._h(kw))

    def put(self, url: str, **kw: Any) -> Any:
        return self.c.put(url, **self._h(kw))

    def delete(self, url: str, **kw: Any) -> Any:
        return self.c.delete(url, **self._h(kw))


@pytest.fixture()
def app_client(world: dict[str, Any]) -> Any:
    from fastapi.testclient import TestClient

    from app.api.main import create_app

    def make(user_key: str) -> Api:
        return Api(TestClient(create_app(), base_url="http://testserver"), f"{user_key}@example.test")

    return make


def upload(api: Api, slug: str, *paths: Path, **form: Any) -> Any:
    files = [("files", (p.name, p.read_bytes(), "application/octet-stream")) for p in paths]
    return api.post(f"/api/w/{slug}/documents", files=files, data=form)


def run_worker(workspace_id: uuid.UUID | None = None) -> int:
    from app.worker.runner import drain

    return drain("test-worker", workspace_id=workspace_id)
