"""Engineer intake, profile cards and matches."""

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import actor as request_actor
from app.api.deps import require_user
from app.db import get_db
from app.models import AuditLog, Engineer, Match
from app.queue import enqueue
from app.schemas import Accepted, EngineerIn, EngineerOut, MatchOut
from app.services.audit import audit
from app.workers.enrich_engineer import enrich_engineer
from app.workers.run_match import run_match

router = APIRouter(prefix="/engineers", tags=["engineers"], dependencies=[Depends(require_user)])


def submit_engineer(db: Session, github_username: str, linkedin_url: str | None, actor: str) -> tuple[Engineer, str | None]:
    """Create (or re-enrich) an engineer and enqueue enrichment. LinkedIn is stored only, never scraped."""
    username = github_username.strip()
    eng = db.scalar(select(Engineer).where(Engineer.github_username.ilike(username)))
    if eng is None:
        eng = Engineer(github_username=username, linkedin_url=linkedin_url, status="pending")
        db.add(eng)
    else:
        eng.status, eng.error = "pending", None
        eng.linkedin_url = linkedin_url or eng.linkedin_url
    db.flush()
    audit(db, actor, "engineer_submitted", "engineer", eng.id, {"github": username, "linkedin": linkedin_url})
    db.commit()
    job = enqueue(enrich_engineer, eng.id, retry=True)
    db.refresh(eng)
    return eng, job.id


@router.post("", status_code=status.HTTP_202_ACCEPTED, response_model=Accepted)
def create_engineer(body: EngineerIn, request: Request, db: Session = Depends(get_db)) -> Accepted:
    eng, job_id = submit_engineer(db, body.github_username, str(body.linkedin_url) if body.linkedin_url else None,
                                  request_actor(request))
    return Accepted(id=eng.id, status=eng.status, job_id=job_id)


@router.get("/{engineer_id}", response_model=EngineerOut)
def get_engineer(engineer_id: int, db: Session = Depends(get_db)) -> EngineerOut:
    eng = db.get(Engineer, engineer_id)
    if eng is None:
        raise HTTPException(404, "engineer not found")
    last = db.scalar(select(AuditLog.at).where(AuditLog.entity == "engineer", AuditLog.entity_id == engineer_id,
                                               AuditLog.action == "matched").order_by(AuditLog.id.desc()))
    out = EngineerOut.model_validate(eng)
    out.last_matched_at = last
    return out


@router.post("/{engineer_id}/match", status_code=status.HTTP_202_ACCEPTED, response_model=Accepted)
def match_engineer(engineer_id: int, request: Request, db: Session = Depends(get_db)) -> Accepted:
    eng = db.get(Engineer, engineer_id)
    if eng is None:
        raise HTTPException(404, "engineer not found")
    if eng.status != "enriched":
        raise HTTPException(409, f"engineer is {eng.status}; wait for enrichment")
    audit(db, request_actor(request), "match_requested", "engineer", engineer_id)
    db.commit()
    job = enqueue(run_match, engineer_id)
    return Accepted(id=engineer_id, status="matching", job_id=job.id)


def match_rows(db: Session, engineer_id: int) -> list[Match]:
    return list(db.scalars(select(Match).where(Match.engineer_id == engineer_id).order_by(Match.judge_score.desc())))


@router.get("/{engineer_id}/matches", response_model=list[MatchOut])
def list_matches(engineer_id: int, db: Session = Depends(get_db)) -> list[MatchOut]:
    if db.get(Engineer, engineer_id) is None:
        raise HTTPException(404, "engineer not found")
    return [
        MatchOut(id=m.id, role_id=m.role_id, role_title=m.role.title, company=m.role.company.name,
                 vector_score=m.vector_score, judge_score=m.judge_score, reasons=m.reasons,
                 red_flags=m.red_flags, status=m.status)
        for m in match_rows(db, engineer_id)
    ]
