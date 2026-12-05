"""Warm intro email drafts, created when Cam approves a match."""

from sqlalchemy.orm import Session

from app.models import IntroDraft, Match
from app.services.llm import get_llm


def create_draft(db: Session, match: Match) -> IntroDraft:
    """Draft a short intro from Cam to the startup founder; idempotent per match."""
    if match.draft:
        return match.draft
    eng, role = match.engineer, match.role
    draft, _meta = get_llm().intro_email(eng.profile_card or {}, eng.github_username, role.title, role.company.name,
                                         role.requirements or {})
    row = IntroDraft(match_id=match.id, subject=draft.subject, body=draft.body)
    db.add(row)
    db.flush()
    return row
