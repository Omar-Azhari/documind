"""Workspace templates: typed, versioned extraction schemas. Versions are immutable; editing creates a new one."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import Template, TemplateVersion, User, Workspace
from app.domain import audit
from app.domain.templates import DEFAULT_TEMPLATES, TemplateSchema

TEMPLATE_NAMES = {"invoice": "Supplier invoice", "purchase_order": "Purchase order"}


def ensure_default_templates(db: Session, workspace: Workspace, actor: User | None = None) -> None:
    for doc_type, schema in DEFAULT_TEMPLATES.items():
        exists = db.scalar(select(Template).where(Template.workspace_id == workspace.id, Template.doc_type == doc_type))
        if exists:
            continue
        tpl = Template(workspace_id=workspace.id, doc_type=doc_type, name=TEMPLATE_NAMES[doc_type])
        db.add(tpl)
        db.flush()
        version = TemplateVersion(
            template_id=tpl.id,
            workspace_id=workspace.id,
            version_no=1,
            schema=TemplateSchema.model_validate(schema).model_dump(),
            notes="Initial version shipped with DocuMind.",
            created_by=actor.id if actor else None,
        )
        db.add(version)
        db.flush()
        tpl.current_version_id = version.id


def resolve(
    db: Session, workspace_id: uuid.UUID, doc_type: str, template_version_id: uuid.UUID | None = None
) -> tuple[TemplateVersion | None, TemplateSchema | None]:
    if doc_type not in DEFAULT_TEMPLATES:
        return None, None
    tv: TemplateVersion | None = None
    if template_version_id is not None:
        tv = db.get(TemplateVersion, template_version_id)
        if tv is not None and tv.workspace_id != workspace_id:
            tv = None
    if tv is None:
        tpl = db.scalar(select(Template).where(Template.workspace_id == workspace_id, Template.doc_type == doc_type))
        if tpl is not None and tpl.current_version_id:
            tv = db.get(TemplateVersion, tpl.current_version_id)
    if tv is None:
        return None, TemplateSchema.model_validate(DEFAULT_TEMPLATES[doc_type])
    return tv, TemplateSchema.model_validate(tv.schema)


def publish_version(
    db: Session, template: Template, schema: dict[str, Any], notes: str | None, actor: User
) -> TemplateVersion:
    validated = TemplateSchema.model_validate(schema)
    if validated.doc_type != template.doc_type:
        raise ValueError("doc_type cannot change between template versions")
    n = (
        db.scalar(select(func.max(TemplateVersion.version_no)).where(TemplateVersion.template_id == template.id)) or 0
    ) + 1
    version = TemplateVersion(
        template_id=template.id,
        workspace_id=template.workspace_id,
        version_no=n,
        schema=validated.model_dump(),
        notes=(notes or "").strip()[:500] or None,
        created_by=actor.id,
    )
    db.add(version)
    db.flush()
    template.current_version_id = version.id
    audit.record(
        db,
        workspace_id=template.workspace_id,
        actor_id=actor.id,
        action="template.version_published",
        entity_type="template",
        entity_id=template.id,
        data={"version": n, "doc_type": template.doc_type},
    )
    return version
