"""Startup roles: paste a JD (JSON) or upload a PDF job spec (multipart)."""

import re

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import actor as request_actor
from app.api.deps import require_user
from app.db import get_db
from app.models import Company, Role
from app.queue import enqueue
from app.schemas import Accepted, RoleIn, RoleOut
from app.services.audit import audit
from app.workers.parse_role import parse_role, pdf_to_text

router = APIRouter(prefix="/roles", tags=["roles"], dependencies=[Depends(require_user)])
MAX_PDF_BYTES = 5 * 1024 * 1024


def slugify(*parts: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", " ".join(parts).lower()).strip("-")[:120]


def add_role(db: Session, data: RoleIn, source: str, actor: str, slug: str | None = None) -> tuple[Role, str]:
    """Upsert the company, create the role and enqueue parsing."""
    company = db.scalar(select(Company).where(Company.name == data.company))
    if company is None:
        company = Company(name=data.company, stage=data.stage, website=data.website)
        db.add(company)
        db.flush()
    slug = slug or slugify(data.company, data.title)
    role = db.scalar(select(Role).where(Role.slug == slug))
    if role is None:
        role = Role(company_id=company.id, slug=slug, title=data.title, raw_jd=data.jd, source=source, status="pending")
        db.add(role)
    else:
        role.raw_jd, role.title, role.status = data.jd, data.title, "pending"
    db.flush()
    audit(db, actor, "role_added", "role", role.id, {"company": data.company, "title": data.title, "source": source})
    db.commit()
    job = enqueue(parse_role, role.id, retry=True)
    db.refresh(role)
    return role, job.id


@router.post("", status_code=status.HTTP_202_ACCEPTED, response_model=Accepted)
async def create_role(request: Request, db: Session = Depends(get_db)) -> Accepted:
    ctype = request.headers.get("content-type", "")
    if ctype.startswith("multipart/form-data"):
        form = await request.form()
        upload = form.get("file")
        if upload is None or not hasattr(upload, "read"):
            raise HTTPException(422, "multipart upload needs a 'file' field (PDF)")
        data = await upload.read()
        if len(data) > MAX_PDF_BYTES:
            raise HTTPException(413, "PDF over 5 MB")
        try:
            text = pdf_to_text(data)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(422, f"could not read PDF: {exc}") from exc
        body = RoleIn(company=str(form.get("company", "")), stage=form.get("stage") or None,
                      title=str(form.get("title", "")), jd=text or "(empty pdf)")
        role, job_id = add_role(db, body, "pdf", request_actor(request))
    else:
        body = RoleIn.model_validate(await request.json())
        role, job_id = add_role(db, body, "paste", request_actor(request))
    return Accepted(id=role.id, status=role.status, job_id=job_id)


@router.get("", response_model=list[RoleOut])
def list_roles(db: Session = Depends(get_db)) -> list[RoleOut]:
    roles = db.scalars(select(Role).order_by(Role.id)).all()
    return [RoleOut(id=r.id, company=r.company.name, title=r.title, status=r.status, requirements=r.requirements) for r in roles]
