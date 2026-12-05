"""JSON sign-in API for scripts and API clients. The browser UI uses the /login form instead."""

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import client_ip, require_user, sign_in, sign_out
from app.db import get_db
from app.models import User
from app.services.audit import audit
from app.services.auth import (
    AuthError,
    authenticate,
    clear_failed_logins,
    login_blocked,
    record_failed_login,
    set_password,
    verify_password,
)

router = APIRouter(prefix="/auth", tags=["auth"])


class LoginIn(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=1024)


class PasswordChangeIn(BaseModel):
    current_password: str = Field(max_length=1024)
    new_password: str = Field(max_length=1024)


class UserOut(BaseModel):
    id: int
    email: str
    name: str


def _out(user: User) -> UserOut:
    return UserOut(id=user.id, email=user.email, name=user.name)


def check_credentials(request: Request, db: Session, email: str, password: str) -> User:
    """Shared by the API and the form: throttle, authenticate, audit. Raises HTTPException on failure."""
    ip = client_ip(request)
    if login_blocked(email, ip):
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many failed sign-ins. Try again in a few minutes.")
    user = authenticate(db, email, password)
    if user is None:
        record_failed_login(email, ip)
        audit(db, "system", "login_failed", "user", None, {"email": email.strip().lower()[:254], "ip": ip})
        db.commit()
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Incorrect email or password.")
    clear_failed_logins(email, ip)
    audit(db, user.email, "login", "user", user.id, {"ip": ip})
    db.commit()
    return user


@router.post("/login", response_model=UserOut)
def login(body: LoginIn, request: Request, db: Session = Depends(get_db)) -> UserOut:
    """Sign in with email and password; the response sets the session cookie."""
    user = check_credentials(request, db, body.email, body.password)
    sign_in(request, user)
    return _out(user)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(request: Request) -> None:
    sign_out(request)


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(require_user)) -> UserOut:
    return _out(user)


@router.post("/password", status_code=status.HTTP_204_NO_CONTENT)
def change_password(body: PasswordChangeIn, request: Request, user: User = Depends(require_user),
                    db: Session = Depends(get_db)) -> None:
    if not verify_password(body.current_password, user.password_hash):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Current password is incorrect.")
    try:
        set_password(db, user, body.new_password)
    except AuthError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    audit(db, user.email, "password_changed", "user", user.id)
    db.commit()
    sign_in(request, user)
