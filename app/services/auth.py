"""Email + password accounts: scrypt hashing, sign-in checks, the bootstrap admin and login throttling.

Passwords are stored as `scrypt$n$r$p$<salt>$<hash>` (base64), using only the standard library.
"""

import base64
import hashlib
import hmac
import json
import logging
import secrets
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import User

log = logging.getLogger("auth")

MIN_PASSWORD_LEN = 8
_N, _R, _P, _DKLEN = 2**14, 8, 1, 32
_MAX_PASSWORD_BYTES = 1024  # cap the work an attacker can make us do per attempt


class AuthError(ValueError):
    """Bad input for an account operation (shown to the user as-is)."""


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode()


def hash_password(password: str) -> str:
    """Return a salted scrypt hash string for storage."""
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode()[:_MAX_PASSWORD_BYTES], salt=salt, n=_N, r=_R, p=_P, dklen=_DKLEN)
    return f"scrypt${_N}${_R}${_P}${_b64(salt)}${_b64(digest)}"


def verify_password(password: str, stored: str) -> bool:
    """Constant-time check of a password against a stored hash; False for any malformed hash."""
    try:
        algo, n, r, p, salt_b64, hash_b64 = stored.split("$")
        if algo != "scrypt":
            return False
        expected = base64.b64decode(hash_b64)
        digest = hashlib.scrypt(password.encode()[:_MAX_PASSWORD_BYTES], salt=base64.b64decode(salt_b64),
                                n=int(n), r=int(r), p=int(p), dklen=len(expected))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(digest, expected)


# A real hash to compare against when the email is unknown, so both paths take the same time.
_DUMMY_HASH = hash_password(secrets.token_urlsafe(16))


def normalize_email(email: str) -> str:
    return email.strip().lower()


def validate_email(email: str) -> str:
    email = normalize_email(email)
    local, _, domain = email.partition("@")
    if not local or "." not in domain or len(email) > 254 or " " in email:
        raise AuthError("Enter a valid email address.")
    return email


def validate_password(password: str) -> str:
    if len(password) < MIN_PASSWORD_LEN:
        raise AuthError(f"Password must be at least {MIN_PASSWORD_LEN} characters.")
    if len(password.encode()) > _MAX_PASSWORD_BYTES:
        raise AuthError("Password is too long.")
    return password


def get_user_by_email(db: Session, email: str) -> User | None:
    return db.scalar(select(User).where(User.email == normalize_email(email)))


def authenticate(db: Session, email: str, password: str) -> User | None:
    """Return the active user for these credentials, else None. Records the sign-in time."""
    user = get_user_by_email(db, email)
    ok = verify_password(password, user.password_hash if user else _DUMMY_HASH)
    if not (user and ok and user.is_active):
        return None
    user.last_login_at = datetime.now(UTC)
    db.commit()
    return user


def create_user(db: Session, email: str, password: str, name: str = "") -> User:
    """Create an account; raises AuthError if the email is taken or inputs are invalid."""
    email = validate_email(email)
    validate_password(password)
    if get_user_by_email(db, email):
        raise AuthError(f"A user with email {email} already exists.")
    user = User(email=email, name=name.strip()[:100], password_hash=hash_password(password))
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def set_password(db: Session, user: User, new_password: str) -> None:
    validate_password(new_password)
    user.password_hash = hash_password(new_password)
    db.commit()


def ensure_bootstrap_admin(db: Session) -> User | None:
    """Create ADMIN_EMAIL / ADMIN_PASSWORD as the first account if that email has no user yet."""
    s = get_settings()
    if not (s.admin_email and s.admin_password):
        if not db.scalar(select(func.count(User.id))):
            log.warning(json.dumps({"event": "no_users",
                                    "hint": "set ADMIN_EMAIL and ADMIN_PASSWORD or run python -m app.users create"}))
        return None
    if get_user_by_email(db, s.admin_email):
        return None
    user = create_user(db, s.admin_email, s.admin_password, s.admin_name)
    log.info(json.dumps({"event": "admin_created", "email": user.email}))
    return user


# ------------------------------------------------------------------ throttling


def _throttle_key(email: str, ip: str) -> str:
    return f"login-fail:{normalize_email(email)}:{ip}"


def _redis():
    from app.queue import get_queue

    return get_queue().connection


def login_blocked(email: str, ip: str) -> bool:
    """True once an email+IP pair has used up its failed attempts for the window."""
    try:
        count = _redis().get(_throttle_key(email, ip))
    except Exception:  # noqa: BLE001 - never lock people out because Redis is down
        return False
    return int(count or 0) >= get_settings().login_max_attempts


def record_failed_login(email: str, ip: str) -> None:
    try:
        r, key = _redis(), _throttle_key(email, ip)
        if r.incr(key) == 1:
            r.expire(key, get_settings().login_window_seconds)
    except Exception:  # noqa: BLE001
        pass


def clear_failed_logins(email: str, ip: str) -> None:
    try:
        _redis().delete(_throttle_key(email, ip))
    except Exception:  # noqa: BLE001
        pass
