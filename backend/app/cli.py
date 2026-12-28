"""Operational commands: `python -m app.cli <command>`.

migrate            apply database migrations
seed               create demo workspaces, users and documents (idempotent)
reset              DELETE ALL DATA in the configured database and storage, then seed
eval               run the evaluation suite and write eval/results/latest.{json,md}
purge [--apply]    retention purge for every workspace (dry run unless --apply)
fixtures           regenerate the synthetic corpus and demo fixtures
reap               requeue jobs whose worker stopped heartbeating
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

from sqlalchemy import select, text

from app.core.config import REPO_ROOT, get_settings
from app.core.logging import configure_logging

DEMO_ACCOUNTS_NOTE = "Synthetic demo accounts. Change or remove them before any non-demo use."
DEMO_USERS = [
    # email, display name, password, {workspace_slug: role}
    ("ada.admin@documind.test", "Ada Okafor", "demo-admin-2026", {"kestrel-ops": "admin"}),
    (
        "riley.reviewer@documind.test",
        "Riley Chen",
        "demo-review-2026",
        {"kestrel-ops": "reviewer", "pinecrest": "reviewer"},
    ),
    ("vik.viewer@documind.test", "Vik Sharma", "demo-viewer-2026", {"kestrel-ops": "viewer"}),
    ("noor.admin@documind.test", "Noor Haddad", "demo-pinecrest-2026", {"pinecrest": "admin"}),
]
WORKSPACES = [("kestrel-ops", "Kestrel Operations", "DMY"), ("pinecrest", "Pinecrest Logistics", "MDY")]
SEED_DOCS = {
    "kestrel-ops": [
        "inv-halden-0142",
        "inv-brightwater-5521",
        "inv-corvid-88412",
        "inv-oriel-3307",
        "inv-halden-0157-mismatch",
        "inv-brightwater-missing",
        "inv-tamarack-injection",
        "inv-halden-ambiguous-date",
        "inv-oriel-text-3341",
        "inv-halden-scan-0171",
        "po-kestrel-0402",
        "po-kestrel-0377",
        "po-kestrel-0433-injection",
        "policy-invoice-approval",
        "policy-travel-expenses",
        "policy-vendor-onboarding",
    ],
    "pinecrest": ["inv-corvid-missing-due", "po-kestrel-0291", "inv-corvid-scan-88611"],
}


def cmd_migrate() -> None:
    from alembic import command
    from alembic.config import Config

    cfg = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    cfg.set_main_option("script_location", str(Path(__file__).resolve().parents[1] / "migrations"))
    command.upgrade(cfg, "head")
    print("migrations: at head")


def cmd_seed() -> None:
    from app.core.security import hash_password
    from app.db.models import Document, ExtractedField, Membership, User, Workspace
    from app.db.session import new_session
    from app.domain import review
    from app.domain.template_store import ensure_default_templates
    from app.domain.uploads import ingest_upload
    from app.worker.runner import drain

    corpus = REPO_ROOT / "eval" / "corpus" / "v1"
    manifest = json.loads((corpus / "manifest.json").read_text(encoding="utf-8"))
    files = {i["key"]: corpus / i["file"] for i in manifest["items"]}
    with new_session() as db:
        wss = {}
        for slug, name, order in WORKSPACES:
            ws = db.scalar(select(Workspace).where(Workspace.slug == slug))
            if ws is None:
                ws = Workspace(
                    slug=slug,
                    name=name,
                    settings={"date_order": order, "retention_days": 365},
                )
                db.add(ws)
                db.flush()
            wss[slug] = ws
        users = {}
        for email, display, password, roles in DEMO_USERS:
            u = db.scalar(select(User).where(User.email == email))
            if u is None:
                u = User(email=email, display_name=display, password_hash=hash_password(password))
                db.add(u)
                db.flush()
            users[email] = u
            for slug, role in roles.items():
                if not db.scalar(
                    select(Membership).where(Membership.workspace_id == wss[slug].id, Membership.user_id == u.id)
                ):
                    db.add(Membership(workspace_id=wss[slug].id, user_id=u.id, role=role))
        for ws in wss.values():
            ensure_default_templates(db, ws, users["ada.admin@documind.test"])
        db.commit()
        uploader = {
            "kestrel-ops": users["riley.reviewer@documind.test"],
            "pinecrest": users["noor.admin@documind.test"],
        }
        for slug, keys in SEED_DOCS.items():
            for key in keys:
                res = ingest_upload(
                    db, workspace=wss[slug], user=uploader[slug], filename=files[key].name, data=files[key].read_bytes()
                )
                if res.status == "accepted":
                    print(f"  queued {slug}/{files[key].name}")
            db.commit()
        damaged = REPO_ROOT / "fixtures" / "invalid" / "damaged-scan.pdf"
        if damaged.exists():
            ingest_upload(
                db,
                workspace=wss["kestrel-ops"],
                user=uploader["kestrel-ops"],
                filename=damaged.name,
                data=damaged.read_bytes(),
            )
            db.commit()
    processed = drain("seed")
    print(f"pipeline: processed {processed} jobs")
    with new_session() as db:
        ws = db.scalar(select(Workspace).where(Workspace.slug == "kestrel-ops"))
        riley = db.scalar(select(User).where(User.email == "riley.reviewer@documind.test"))
        assert ws is not None and riley is not None
        doc = db.scalar(select(Document).where(Document.workspace_id == ws.id, Document.title == "inv-halden-0142.pdf"))
        if doc is not None and doc.status == "ready":
            review.approve(db, doc, riley, doc.revision, accept_remaining=True)
            db.commit()
            print("  approved inv-halden-0142.pdf as Riley Chen")
        for title in ("inv-halden-0157-mismatch.pdf", "inv-brightwater-missing.pdf"):
            d = db.scalar(select(Document).where(Document.workspace_id == ws.id, Document.title == title))
            if d is not None and d.assignee_id is None:
                d.assignee_id = riley.id
        db.commit()
        n = db.scalar(select(text("count(*)")).select_from(ExtractedField))
        print(f"seed complete: {n} extracted fields in total")
    print("demo accounts (" + DEMO_ACCOUNTS_NOTE + "):")
    for email, _display, password, roles in DEMO_USERS:
        print(f"  {email:32} {password:22} {', '.join(f'{k}:{v}' for k, v in roles.items())}")


def cmd_reset(confirm: bool) -> None:
    settings = get_settings()
    if settings.app_env == "production":
        sys.exit("refusing to reset a production database")
    if not confirm:
        sys.exit("reset deletes all data. Re-run with --yes to confirm.")
    from app.db.session import get_engine

    with get_engine().begin() as conn:
        conn.execute(text("set local documind.allow_audit_purge = 'on'"))
        tables = [
            r[0]
            for r in conn.execute(
                text("select tablename from pg_tables where schemaname = 'public' and tablename <> 'alembic_version'")
            )
        ]
        conn.execute(text("alter table audit_events disable trigger audit_events_append_only"))
        conn.execute(text("truncate " + ", ".join(f'"{t}"' for t in tables) + " restart identity cascade"))
        conn.execute(text("alter table audit_events enable trigger audit_events_append_only"))
    if settings.storage_backend == "filesystem" and settings.storage_dir.exists():
        shutil.rmtree(settings.storage_dir)
    print("reset: all tables truncated and storage cleared")
    cmd_seed()


def cmd_eval() -> None:
    from app.db.session import new_session
    from app.domain.evaluation import RESULTS_DIR, create_run, execute

    with new_session() as db:
        run = create_run(db, "cli")
        db.commit()
        run_id = run.id
    run = execute(run_id)
    print((RESULTS_DIR / "latest.md").read_text(encoding="utf-8"))
    print(f"run {run.id}: {run.status} in {run.duration_ms} ms (stored in the database and eval/results/latest.json)")


def cmd_purge(apply: bool) -> None:
    from app.db.models import Workspace
    from app.db.session import new_session
    from app.domain.lifecycle import purge

    with new_session() as db:
        for ws in db.scalars(select(Workspace).where(Workspace.is_sandbox.is_(False))).all():
            print(ws.slug, purge(db, ws, None, dry_run=not apply))


def cmd_reap() -> None:
    from app.db.session import new_session
    from app.domain.pipeline.jobs import reap_stale

    with new_session() as db:
        print("reaped", reap_stale(db))


def main() -> None:
    configure_logging()
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("migrate")
    sub.add_parser("seed")
    r = sub.add_parser("reset")
    r.add_argument("--yes", action="store_true")
    sub.add_parser("eval")
    p = sub.add_parser("purge")
    p.add_argument("--apply", action="store_true")
    sub.add_parser("fixtures")
    sub.add_parser("reap")
    args = parser.parse_args()
    if args.cmd == "migrate":
        cmd_migrate()
    elif args.cmd == "seed":
        cmd_seed()
    elif args.cmd == "reset":
        cmd_reset(args.yes)
    elif args.cmd == "eval":
        cmd_eval()
    elif args.cmd == "purge":
        cmd_purge(args.apply)
    elif args.cmd == "fixtures":
        from app.fixtures.generate import main as gen

        gen()
    elif args.cmd == "reap":
        cmd_reap()


if __name__ == "__main__":
    main()
