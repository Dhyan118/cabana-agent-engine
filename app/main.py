"""FastAPI entrypoint: JSON API, HTMX admin UI and health check."""

import json
import logging
import secrets
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlencode

from fastapi import FastAPI, Request
from fastapi.responses import RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from starlette.middleware.sessions import SessionMiddleware

from app.api import auth, engineers, review, roles, ui
from app.api.deps import LoginRequired
from app.config import get_settings
from app.db import SessionLocal, engine
from app.logging_setup import setup_logging
from app.services.auth import ensure_bootstrap_admin

setup_logging()
log = logging.getLogger("app")


def _secret_key() -> str:
    key = get_settings().secret_key
    if not key:
        log.warning(json.dumps({"event": "no_secret_key", "hint": "set SECRET_KEY; sessions reset on every restart"}))
        key = secrets.token_urlsafe(48)
    return key


@asynccontextmanager
async def lifespan(_: FastAPI):
    """Create the first admin from ADMIN_EMAIL / ADMIN_PASSWORD if needed."""
    try:
        with SessionLocal() as db:
            ensure_bootstrap_admin(db)
    except Exception as exc:  # noqa: BLE001 - e.g. migrations not applied yet; the app still starts
        log.error(json.dumps({"event": "bootstrap_admin_failed", "error": f"{exc.__class__.__name__}: {exc}"}))
    yield


s = get_settings()
app = FastAPI(
    title="Cabana Agent Engine",
    version="0.2.0",
    description="Engineer intake, AI matching with explanations, and a human review gate for warm intros. "
                "Sign in with POST /auth/login (email + password); the session cookie authorizes every other route.",
    lifespan=lifespan,
)
app.add_middleware(SessionMiddleware, secret_key=_secret_key(), session_cookie="cabana_session",
                   max_age=s.session_max_age_hours * 3600, same_site="lax", https_only=s.cookie_secure)
app.mount("/static", StaticFiles(directory=str(Path(__file__).parent / "static")), name="static")
app.include_router(auth.router)
app.include_router(engineers.router)
app.include_router(roles.router)
app.include_router(review.router)
app.include_router(ui.public)
app.include_router(ui.router)


@app.exception_handler(LoginRequired)
async def to_login(request: Request, __: LoginRequired):
    """Send signed-out visitors to /login, then back to where they were going."""
    target = request.url.path + (f"?{request.url.query}" if request.url.query else "")
    login_url = "/login" if target == "/" else f"/login?{urlencode({'next': target})}"
    if request.headers.get("HX-Request") == "true":
        return Response(status_code=204, headers={"HX-Redirect": login_url})
    return RedirectResponse(login_url, status_code=303)


@app.get("/healthz", tags=["ops"])
def healthz() -> dict:
    s = get_settings()
    status = {"db": "ok", "redis": "ok"}
    try:
        with engine.connect() as conn:
            conn.execute(text("select 1"))
    except Exception as exc:  # noqa: BLE001
        status["db"] = f"error: {exc.__class__.__name__}"
    if s.queue_async:
        try:
            from app.queue import get_queue

            get_queue().connection.ping()
        except Exception as exc:  # noqa: BLE001
            status["redis"] = f"error: {exc.__class__.__name__}"
    status["mode"] = s.llm_label
    status["embeddings"] = s.embedding_provider
    return status
