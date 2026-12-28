"""Role-based permissions. Roles are ordered: viewer < reviewer < admin. The matrix is served to the UI so
buttons can be disabled with the real reason, but every check is enforced again on the server."""

from __future__ import annotations

ROLE_RANK = {"viewer": 1, "reviewer": 2, "admin": 3}

PERMISSIONS: dict[str, tuple[str, str]] = {
    # permission: (minimum role, description)
    "document.read": ("viewer", "View documents, pages, fields and history"),
    "search.use": ("viewer", "Search and ask questions"),
    "evaluation.read": ("viewer", "View evaluation results"),
    "template.read": ("viewer", "View templates"),
    "document.upload": ("reviewer", "Upload documents and new versions"),
    "document.review": ("reviewer", "Correct, accept and reject field values"),
    "document.approve": ("reviewer", "Approve, reject and reopen documents"),
    "document.assign": ("reviewer", "Assign documents and set priority"),
    "document.reprocess": ("reviewer", "Retry failed jobs and reprocess with a template version"),
    "document.comment": ("reviewer", "Comment on documents"),
    "export.create": ("reviewer", "Export approved data"),
    "audit.read": ("reviewer", "Read the workspace audit log"),
    "document.delete": ("admin", "Delete documents (files, pages and index)"),
    "template.edit": ("admin", "Publish new template versions"),
    "evaluation.run": ("admin", "Run the evaluation suite"),
    "settings.edit": ("admin", "Change workspace settings and integrations"),
    "members.manage": ("admin", "Change member roles"),
    "retention.purge": ("admin", "Run the retention purge"),
}


def allowed(role: str, permission: str) -> bool:
    need = PERMISSIONS[permission][0]
    return ROLE_RANK.get(role, 0) >= ROLE_RANK[need]


def matrix() -> list[dict[str, object]]:
    return [
        {
            "permission": p,
            "min_role": r,
            "description": d,
            "roles": {role: ROLE_RANK[role] >= ROLE_RANK[r] for role in ROLE_RANK},
        }
        for p, (r, d) in PERMISSIONS.items()
    ]
