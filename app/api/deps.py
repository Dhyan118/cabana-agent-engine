"""Shared API dependencies: the signed-in user comes from the session cookie (email + password sign-in)."""

import hashlib

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import User

SESSION_USER = "uid"
SESSION_PW = "pwv"  # fingerprint of the password hash: changing the password ends other sessions


class LoginRequired(Exception):
    """Raised by UI routes so the app can redirect to /login."""


def current_user(request: Request, db: Session) -> User | None:
    """The active user stored in this request's session, if any. Also sets request.state.user."""
    uid = request.session.get(SESSION_USER)
    user = db.get(User, uid) if isinstance(uid, int) else None
    if user is not None and (not user.is_active or request.session.get(SESSION_PW) != _pw_fingerprint(user)):
        user = None
    if user is None and uid is not None:
        request.session.clear()
    request.state.user = user
    return user


def require_user(request: Request, db: Session = Depends(get_db)) -> User:
    """API routes: 401 unless signed in (POST /auth/login first; the client keeps the cookie)."""
    user = current_user(request, db)
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "sign in first: POST /auth/login with email and password")
    return user


def require_user_ui(request: Request, db: Session = Depends(get_db)) -> User:
    """UI routes: redirect to the sign-in page unless signed in."""
    user = current_user(request, db)
    if user is None:
        raise LoginRequired()
    return user


def actor(request: Request) -> str:
    """Who to record in the audit log for this request."""
    user = getattr(request.state, "user", None)
    return user.email if user else "system"


def _pw_fingerprint(user: User) -> str:
    return hashlib.sha256(user.password_hash.encode()).hexdigest()[:16]


def sign_in(request: Request, user: User) -> None:
    request.session.clear()  # fresh session on every sign-in
    request.session[SESSION_USER] = user.id
    request.session[SESSION_PW] = _pw_fingerprint(user)


def sign_out(request: Request) -> None:
    request.session.clear()


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def is_htmx(request: Request) -> bool:
    return request.headers.get("HX-Request") == "true"
