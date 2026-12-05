"""Cam's review gate: approve (creates an intro draft) or reject (with a reason).

Both routes answer JSON for API clients and an HTML fragment for HTMX requests.
Every decision is audited and appended to evals/feedback.jsonl as a new label.
"""

from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.api.deps import actor, is_htmx, require_user
from app.db import get_db
from app.models import Match
from app.schemas import RejectIn
from app.services.audit import append_feedback, audit
from app.services.email_draft import create_draft
from app.templating import templates

router = APIRouter(prefix="/matches", tags=["review"], dependencies=[Depends(require_user)])


def _get_proposed(db: Session, match_id: int) -> Match:
    m = db.get(Match, match_id)
    if m is None:
        raise HTTPException(404, "match not found")
    if m.status != "proposed":
        raise HTTPException(409, f"match already {m.status}")
    return m


def _feedback(m: Match, label: str, reason: str | None = None) -> None:
    append_feedback({
        "match_id": m.id, "github_username": m.engineer.github_username, "role_slug": m.role.slug,
        "role_id": m.role_id, "judge_score": m.judge_score, "label": label, "reason": reason,
        "profile_card": m.engineer.profile_card,
    })


@router.post("/{match_id}/approve")
def approve(match_id: int, request: Request, db: Session = Depends(get_db)):
    m = _get_proposed(db, match_id)
    draft = create_draft(db, m)
    m.status, m.decided_at = "approved", datetime.now(UTC)
    audit(db, actor(request), "approved", "match", m.id, {"draft_id": draft.id, "judge_score": m.judge_score})
    db.commit()
    db.refresh(m)
    _feedback(m, "good")
    if is_htmx(request):
        return templates.TemplateResponse(request, "partials/match_card.html", {"m": m, "just_decided": True, "show_engineer": True})
    return {"id": m.id, "status": m.status, "draft": {"id": draft.id, "subject": draft.subject, "body": draft.body}}


@router.post("/{match_id}/reject")
async def reject(match_id: int, request: Request, db: Session = Depends(get_db)):
    if request.headers.get("content-type", "").startswith("application/json"):
        try:
            reason = RejectIn.model_validate(await request.json()).reason
        except ValidationError as exc:
            raise HTTPException(422, "reason is required (3+ characters)") from exc
    else:
        reason = str((await request.form()).get("reason", "")).strip()
        if len(reason) < 3:
            if is_htmx(request):
                m = db.get(Match, match_id)
                return templates.TemplateResponse(request, "partials/match_card.html",
                                                  {"m": m, "reject_error": "Add a short reason (3+ characters)."})
            raise HTTPException(422, "reason is required")
    m = _get_proposed(db, match_id)
    m.status, m.reject_reason, m.decided_at = "rejected", reason, datetime.now(UTC)
    audit(db, actor(request), "rejected", "match", m.id, {"reason": reason, "judge_score": m.judge_score})
    db.commit()
    _feedback(m, "bad", reason)
    if is_htmx(request):
        return templates.TemplateResponse(request, "partials/match_card.html", {"m": m, "just_decided": True, "show_engineer": True})
    return {"id": m.id, "status": m.status, "reject_reason": reason}


@router.get("/{match_id}/draft", response_class=HTMLResponse)
def draft_fragment(match_id: int, request: Request, db: Session = Depends(get_db)):
    m = db.get(Match, match_id)
    if m is None or m.draft is None:
        raise HTTPException(404, "no draft")
    return templates.TemplateResponse(request, "partials/draft.html", {"d": m.draft, "m": m})
