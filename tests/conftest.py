"""Test setup: a throwaway Postgres database, inline jobs, offline LLM and no network."""

import os
import tempfile


def _test_db_url() -> str:
    """TEST_DATABASE_URL, else DATABASE_URL pointed at a `cabana_test` database, else localhost."""
    if os.environ.get("TEST_DATABASE_URL"):
        return os.environ["TEST_DATABASE_URL"]
    if os.environ.get("DATABASE_URL"):
        url = os.environ["DATABASE_URL"].replace("postgres://", "postgresql+psycopg://", 1)
        url = url.replace("postgresql://", "postgresql+psycopg://", 1)
        return url.rsplit("/", 1)[0] + "/cabana_test"
    return "postgresql+psycopg://postgres:postgres@localhost:5432/cabana_test"


BASE_URL = _test_db_url()
_tmp = tempfile.mkdtemp()
os.environ.update({
    "DATABASE_URL": BASE_URL,
    "QUEUE_ASYNC": "false",
    "SECRET_KEY": "test-secret-key",
    "ADMIN_EMAIL": "",
    "ADMIN_PASSWORD": "",
    "ANTHROPIC_API_KEY": "",
    "OPENAI_API_KEY": "",
    "LLM_PROVIDER": "auto",
    "EMBEDDING_PROVIDER": "local",
    "GITHUB_TOKEN": "",
    "FEEDBACK_PATH": f"{_tmp}/feedback.jsonl",
    "EVAL_REPORT_PATH": f"{_tmp}/report.md",
})

import psycopg  # noqa: E402
import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import text  # noqa: E402


def _ensure_database() -> None:
    url = BASE_URL.replace("postgresql+psycopg://", "postgresql://")
    admin_url, dbname = url.rsplit("/", 1)
    with psycopg.connect(f"{admin_url}/postgres", autocommit=True) as conn:
        if not conn.execute("select 1 from pg_database where datname=%s", (dbname,)).fetchone():
            conn.execute(f'create database "{dbname}"')


_ensure_database()

from app.db import engine  # noqa: E402
from app.models import Base  # noqa: E402


@pytest.fixture(autouse=True)
def clean_db():
    with engine.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    from app.queue import get_queue

    get_queue().connection.flushall()  # login throttle counters live in (fake) Redis
    yield


TEST_EMAIL, TEST_PASSWORD = "cam@cabana.test", "correct-horse-battery"


@pytest.fixture
def user():
    from app.db import SessionLocal
    from app.services.auth import create_user

    with SessionLocal() as db:
        return create_user(db, TEST_EMAIL, TEST_PASSWORD, "Cam")


@pytest.fixture
def anon_client():
    from app.main import app

    return TestClient(app)


@pytest.fixture
def client(user):
    """Signed in through the real /auth/login endpoint; the TestClient keeps the session cookie."""
    from app.main import app

    c = TestClient(app)
    r = c.post("/auth/login", json={"email": TEST_EMAIL, "password": TEST_PASSWORD})
    assert r.status_code == 200, r.text
    return c


@pytest.fixture(autouse=True)
def no_github_network(monkeypatch):
    """Route every GitHub lookup to the local sample fixtures."""
    from app.services import github

    def fake_fetch(username, client=None):
        data = github.load_fixture(username)
        if data is None:
            raise github.GitHubNotFound(username)
        return data

    monkeypatch.setattr("app.workers.enrich_engineer.fetch_github", fake_fetch)
