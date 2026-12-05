"""Server-rendered admin UI (Jinja2 + HTMX): intake, matches, review queue, drafts, evals."""

from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.auth import check_credentials
from app.api.deps import actor, require_user_ui, sign_in, sign_out
from app.api.engineers import match_rows, submit_engineer
from app.api.roles import MAX_PDF_BYTES, add_role
from app.config import get_settings
from app.db import get_db
from app.models import AuditLog, Engineer, IntroDraft, Match, Role
from app.queue import enqueue
from app.schemas import EngineerIn, RoleIn
from app.services.audit import audit
from app.templating import templates
from app.workers.parse_role import pdf_to_text
from app.workers.run_match import run_match

public = APIRouter(include_in_schema=False)
router = APIRouter(include_in_schema=False, dependencies=[Depends(require_user_ui)])


# ------------------------------------------------------------------ auth


def safe_next(target: str | None) -> str:
    """Only allow same-site relative paths after sign-in (no open redirects)."""
    if target and target.startswith("/") and not target.startswith("//") and "\\" not in target:
        return target
    return "/"


def _login_page(request: Request, error: str | None = None, email: str = "", next_url: str = "/", code: int = 200):
    return templates.TemplateResponse(request, "login.html", {"error": error, "email": email, "next": next_url},
                                      status_code=code)


@public.get("/login", response_class=HTMLResponse)
def login_page(request: Request, next: str | None = None, db: Session = Depends(get_db)):
    from app.api.deps import current_user

    if current_user(request, db):
        return RedirectResponse(safe_next(next), status_code=303)
    return _login_page(request, next_url=safe_next(next))


@public.post("/login")
def login(request: Request, email: str = Form(..., max_length=254), password: str = Form(..., max_length=1024),
          next: str = Form("/"), db: Session = Depends(get_db)):
    try:
        user = check_credentials(request, db, email, password)
    except HTTPException as exc:
        return _login_page(request, exc.detail, email.strip(), safe_next(next), exc.status_code)
    sign_in(request, user)
    return RedirectResponse(safe_next(next), status_code=303)


@public.post("/logout")
def logout(request: Request):
    sign_out(request)
    return RedirectResponse("/login", status_code=303)


@router.get("/account", response_class=HTMLResponse)
def account_page(request: Request):
    return templates.TemplateResponse(request, "account.html", {"nav": "account", "error": None, "ok": None})


@router.post("/account/password", response_class=HTMLResponse)
def account_password(request: Request, current_password: str = Form(..., max_length=1024),
                     new_password: str = Form(..., max_length=1024), confirm_password: str = Form(..., max_length=1024),
                     db: Session = Depends(get_db)):
    from app.services.auth import AuthError, set_password, verify_password

    user = request.state.user
    error = None
    if not verify_password(current_password, user.password_hash):
        error = "Current password is incorrect."
    elif new_password != confirm_password:
        error = "The new passwords do not match."
    else:
        try:
            set_password(db, user, new_password)
        except AuthError as exc:
            error = str(exc)
    if error:
        return templates.TemplateResponse(request, "account.html", {"nav": "account", "error": error, "ok": None},
                                          status_code=422)
    audit(db, user.email, "password_changed", "user", user.id)
    db.commit()
    sign_in(request, user)
    return templates.TemplateResponse(request, "account.html", {"nav": "account", "error": None, "ok": "Password updated."})


# ------------------------------------------------------------------ dashboard


def _counts(db: Session) -> dict:
    def c(stmt):
        return db.scalar(stmt) or 0

    return {
        "roles": c(select(func.count(Role.id))),
        "roles_parsed": c(select(func.count(Role.id)).where(Role.status == "parsed")),
        "engineers": c(select(func.count(Engineer.id))),
        "proposed": c(select(func.count(Match.id)).where(Match.status == "proposed")),
        "approved": c(select(func.count(Match.id)).where(Match.status == "approved")),
        "rejected": c(select(func.count(Match.id)).where(Match.status == "rejected")),
    }


@router.get("/", response_class=HTMLResponse)
def dashboard(request: Request, db: Session = Depends(get_db)):
    return templates.TemplateResponse(request, "dashboard.html", {"counts": _counts(db), "nav": "home"})


@router.get("/ui/activity", response_class=HTMLResponse)
def activity(request: Request, db: Session = Depends(get_db)):
    rows = db.scalars(select(AuditLog).order_by(AuditLog.id.desc()).limit(25)).all()
    return templates.TemplateResponse(request, "partials/activity.html", {"rows": rows})


# ------------------------------------------------------------------ roles


def _roles_ctx(db: Session, **extra) -> dict:
    roles = db.scalars(select(Role).order_by(Role.id.desc())).all()
    return {"roles": roles, "nav": "roles", "error": None, **extra}


@router.get("/ui/roles", response_class=HTMLResponse)
def roles_page(request: Request, db: Session = Depends(get_db)):
    return templates.TemplateResponse(request, "roles.html", _roles_ctx(db))


@router.get("/ui/roles/table", response_class=HTMLResponse)
def roles_table(request: Request, db: Session = Depends(get_db)):
    return templates.TemplateResponse(request, "partials/roles_table.html", _roles_ctx(db))


@router.post("/ui/roles")
def roles_paste(request: Request, company: str = Form(...), stage: str = Form(""), title: str = Form(...),
                jd: str = Form(...), db: Session = Depends(get_db)):
    try:
        body = RoleIn(company=company, stage=stage or None, title=title, jd=jd)
    except Exception as exc:  # noqa: BLE001
        return templates.TemplateResponse(request, "roles.html", _roles_ctx(db, error=str(exc)), status_code=422)
    add_role(db, body, "paste", actor(request))
    return RedirectResponse("/ui/roles", status_code=303)


@router.post("/ui/roles/upload")
async def roles_upload(request: Request, company: str = Form(...), stage: str = Form(""), title: str = Form(...),
                       file: UploadFile = File(...), db: Session = Depends(get_db)):
    data = await file.read()
    try:
        if len(data) > MAX_PDF_BYTES:
            raise ValueError("PDF over 5 MB")
        body = RoleIn(company=company, stage=stage or None, title=title, jd=pdf_to_text(data))
    except Exception as exc:  # noqa: BLE001
        return templates.TemplateResponse(request, "roles.html", _roles_ctx(db, error=f"Upload failed: {exc}"), status_code=422)
    add_role(db, body, "pdf", actor(request))
    return RedirectResponse("/ui/roles", status_code=303)


# ------------------------------------------------------------------ engineers


@router.get("/ui/engineers", response_class=HTMLResponse)
def engineers_page(request: Request, db: Session = Depends(get_db)):
    engineers = db.scalars(select(Engineer).order_by(Engineer.id.desc())).all()
    return templates.TemplateResponse(request, "engineers.html", {"engineers": engineers, "nav": "engineers", "error": None})


@router.post("/ui/engineers")
def engineers_submit(request: Request, github_username: str = Form(...), linkedin_url: str = Form(""),
                     db: Session = Depends(get_db)):
    try:
        body = EngineerIn(github_username=github_username.strip().lstrip("@"), linkedin_url=linkedin_url or None)
    except Exception:  # noqa: BLE001
        engineers = db.scalars(select(Engineer).order_by(Engineer.id.desc())).all()
        return templates.TemplateResponse(request, "engineers.html", {
            "engineers": engineers, "nav": "engineers",
            "error": "Enter a valid GitHub username and, optionally, a full LinkedIn URL."}, status_code=422)
    eng, _ = submit_engineer(db, body.github_username, str(body.linkedin_url) if body.linkedin_url else None, actor(request))
    return RedirectResponse(f"/ui/engineers/{eng.id}", status_code=303)


def _panel_ctx(db: Session, eng: Engineer, since: int | None = None) -> dict:
    matching = False
    if since is not None:
        done = db.scalar(select(AuditLog.id).where(AuditLog.entity == "engineer", AuditLog.entity_id == eng.id,
                                                   AuditLog.action == "matched", AuditLog.id > since))
        matching = done is None
    trace = db.scalar(select(AuditLog).where(AuditLog.entity == "engineer", AuditLog.entity_id == eng.id,
                                             AuditLog.action == "matched").order_by(AuditLog.id.desc()))
    return {"e": eng, "matches": match_rows(db, eng.id), "matching": matching, "since": since,
            "trace": trace.payload if trace else None}


@router.get("/ui/engineers/{engineer_id}", response_class=HTMLResponse)
def engineer_page(engineer_id: int, request: Request, db: Session = Depends(get_db)):
    eng = db.get(Engineer, engineer_id)
    if eng is None:
        return RedirectResponse("/ui/engineers", status_code=303)
    return templates.TemplateResponse(request, "engineer.html", {**_panel_ctx(db, eng), "nav": "engineers"})


@router.get("/ui/engineers/{engineer_id}/panel", response_class=HTMLResponse)
def engineer_panel(engineer_id: int, request: Request, since: int | None = None, db: Session = Depends(get_db)):
    eng = db.get(Engineer, engineer_id)
    return templates.TemplateResponse(request, "partials/engineer_panel.html", _panel_ctx(db, eng, since))


@router.post("/ui/engineers/{engineer_id}/match", response_class=HTMLResponse)
def engineer_match(engineer_id: int, request: Request, db: Session = Depends(get_db)):
    eng = db.get(Engineer, engineer_id)
    since = db.scalar(select(func.max(AuditLog.id))) or 0
    if eng.status == "enriched":
        audit(db, actor(request), "match_requested", "engineer", engineer_id)
        db.commit()
        enqueue(run_match, engineer_id)
    return templates.TemplateResponse(request, "partials/engineer_panel.html", _panel_ctx(db, eng, since))


# ------------------------------------------------------------------ review, drafts, evals


@router.get("/review", response_class=HTMLResponse)
def review_page(request: Request, db: Session = Depends(get_db)):
    proposed = db.scalars(select(Match).where(Match.status == "proposed")
                          .order_by(Match.judge_score.desc(), Match.created_at)).all()
    decided = db.scalars(select(Match).where(Match.status != "proposed")
                         .order_by(Match.decided_at.desc()).limit(10)).all()
    return templates.TemplateResponse(request, "review.html", {"proposed": proposed, "decided": decided, "nav": "review"})


@router.get("/ui/drafts", response_class=HTMLResponse)
def drafts_page(request: Request, db: Session = Depends(get_db)):
    drafts = db.scalars(select(IntroDraft).order_by(IntroDraft.id.desc())).all()
    return templates.TemplateResponse(request, "drafts.html", {"drafts": drafts, "nav": "drafts"})


@router.get("/ui/evals", response_class=HTMLResponse)
def evals_page(request: Request):
    s = get_settings()
    report = Path(s.eval_report_path)
    fb = Path(s.feedback_path)
    feedback = fb.read_text().count("\n") if fb.exists() else 0
    return templates.TemplateResponse(request, "evals.html", {
        "report": report.read_text() if report.exists() else None, "feedback": feedback, "nav": "evals"})
