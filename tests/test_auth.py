"""Email + password sign-in: hashing, sessions, UI redirects, throttling, password changes, bootstrap admin."""

import pytest

from app.services.auth import AuthError, create_user, hash_password, verify_password
from tests.conftest import TEST_EMAIL, TEST_PASSWORD


def test_password_hash_roundtrip():
    h = hash_password("s3cret-pass")
    assert h.startswith("scrypt$") and "s3cret-pass" not in h
    assert verify_password("s3cret-pass", h)
    assert not verify_password("wrong-pass", h)
    assert hash_password("s3cret-pass") != h  # salted
    assert not verify_password("x", "garbage")


def test_create_user_validates():
    from app.db import SessionLocal

    with SessionLocal() as db:
        with pytest.raises(AuthError):
            create_user(db, "not-an-email", "longenough")
        with pytest.raises(AuthError):
            create_user(db, "a@b.co", "short")
        create_user(db, "A@B.co", "longenough")
        with pytest.raises(AuthError):
            create_user(db, "a@b.co ", "longenough")  # same email, case and spaces ignored


def test_api_login_me_logout(anon_client, user):
    assert anon_client.get("/auth/me").status_code == 401
    r = anon_client.post("/auth/login", json={"email": TEST_EMAIL.upper(), "password": TEST_PASSWORD})
    assert r.status_code == 200 and r.json()["email"] == TEST_EMAIL
    assert "cabana_session" in r.headers["set-cookie"] and "httponly" in r.headers["set-cookie"].lower()
    assert anon_client.get("/auth/me").json()["email"] == TEST_EMAIL
    assert anon_client.get("/roles").status_code == 200
    assert anon_client.post("/auth/logout").status_code == 204
    assert anon_client.get("/roles").status_code == 401


def test_wrong_password_and_unknown_email(anon_client, user):
    assert anon_client.post("/auth/login", json={"email": TEST_EMAIL, "password": "nope-nope"}).status_code == 401
    assert anon_client.post("/auth/login", json={"email": "who@x.io", "password": "nope-nope"}).status_code == 401


def test_ui_redirects_and_form_login(anon_client, user):
    r = anon_client.get("/ui/roles", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/login?next=%2Fui%2Froles"
    page = anon_client.get("/login")
    assert 'name="email"' in page.text and 'name="password"' in page.text and "token" not in page.text.lower()

    bad = anon_client.post("/login", data={"email": TEST_EMAIL, "password": "wrong-one", "next": "/"})
    assert bad.status_code == 401 and "Incorrect email or password" in bad.text

    ok = anon_client.post("/login", data={"email": TEST_EMAIL, "password": TEST_PASSWORD, "next": "/ui/roles"},
                          follow_redirects=False)
    assert ok.status_code == 303 and ok.headers["location"] == "/ui/roles"
    dash = anon_client.get("/")
    assert dash.status_code == 200 and TEST_EMAIL in dash.text

    anon_client.post("/logout")
    assert anon_client.get("/", follow_redirects=False).status_code == 303


def test_no_open_redirect(anon_client, user):
    for target in ("https://evil.example", "//evil.example", "/\\evil.example"):
        r = anon_client.post("/login", data={"email": TEST_EMAIL, "password": TEST_PASSWORD, "next": target},
                             follow_redirects=False)
        assert r.headers["location"] == "/"
        anon_client.post("/logout")


def test_htmx_gets_hx_redirect(anon_client):
    r = anon_client.get("/ui/activity", headers={"HX-Request": "true"}, follow_redirects=False)
    assert r.status_code == 204 and r.headers["HX-Redirect"].startswith("/login")


def test_throttle_after_repeated_failures(anon_client, user):
    for _ in range(5):
        assert anon_client.post("/auth/login", json={"email": TEST_EMAIL, "password": "bad-guess"}).status_code == 401
    r = anon_client.post("/auth/login", json={"email": TEST_EMAIL, "password": TEST_PASSWORD})
    assert r.status_code == 429  # even the right password waits out the cool-down


def test_change_password_ends_other_sessions(client, anon_client):
    other = anon_client
    assert other.post("/auth/login", json={"email": TEST_EMAIL, "password": TEST_PASSWORD}).status_code == 200
    bad = client.post("/auth/password", json={"current_password": "wrong", "new_password": "new-password-1"})
    assert bad.status_code == 400
    short = client.post("/auth/password", json={"current_password": TEST_PASSWORD, "new_password": "short"})
    assert short.status_code == 422
    ok = client.post("/auth/password", json={"current_password": TEST_PASSWORD, "new_password": "new-password-1"})
    assert ok.status_code == 204
    assert client.get("/auth/me").status_code == 200  # this session stays signed in
    assert other.get("/auth/me").status_code == 401  # the other one is signed out
    assert other.post("/auth/login", json={"email": TEST_EMAIL, "password": "new-password-1"}).status_code == 200


def test_account_page_password_form(client):
    r = client.post("/account/password", data={"current_password": TEST_PASSWORD, "new_password": "brand-new-pass",
                                                "confirm_password": "different-pass"})
    assert r.status_code == 422 and "do not match" in r.text
    r = client.post("/account/password", data={"current_password": TEST_PASSWORD, "new_password": "brand-new-pass",
                                                "confirm_password": "brand-new-pass"})
    assert r.status_code == 200 and "Password updated" in r.text


def test_audit_records_who_decided(client):
    from sqlalchemy import select

    from app.db import SessionLocal
    from app.models import AuditLog

    client.post("/engineers", json={"github_username": "sample-platform-eng"})
    with SessionLocal() as db:
        actors = set(db.scalars(select(AuditLog.actor).where(AuditLog.action.in_(["engineer_submitted", "login"]))))
    assert actors == {TEST_EMAIL}


def test_bootstrap_admin(monkeypatch):
    from app.config import get_settings
    from app.db import SessionLocal
    from app.services.auth import authenticate, ensure_bootstrap_admin

    monkeypatch.setenv("ADMIN_EMAIL", "Boss@Cabana.test")
    monkeypatch.setenv("ADMIN_PASSWORD", "boss-password-1")
    get_settings.cache_clear()
    try:
        with SessionLocal() as db:
            assert ensure_bootstrap_admin(db) is not None
            assert ensure_bootstrap_admin(db) is None  # idempotent
            assert authenticate(db, "boss@cabana.test", "boss-password-1") is not None
    finally:
        get_settings.cache_clear()


def test_users_cli(capsys):
    from app.users import main

    assert main(["create", "cli@cabana.test", "--password", "cli-password-1", "--name", "CLI"]) == 0
    assert main(["create", "cli@cabana.test", "--password", "cli-password-1"]) == 1
    assert main(["set-password", "cli@cabana.test", "--password", "cli-password-2"]) == 0
    assert main(["list"]) == 0
    assert "cli@cabana.test" in capsys.readouterr().out
