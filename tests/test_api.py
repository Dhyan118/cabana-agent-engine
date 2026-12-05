"""API happy paths: roles -> engineer -> match -> approve/reject, plus auth and PDF upload."""

import json
from pathlib import Path

from tests.helpers import minimal_pdf, seed_roles


def test_healthz(client):
    r = client.get("/healthz")
    assert r.status_code == 200
    assert r.json()["db"] == "ok"
    assert r.json()["mode"] == "offline"


def test_api_requires_sign_in(anon_client):
    assert anon_client.get("/roles").status_code == 401


def test_roles_are_parsed(client):
    n = seed_roles(client)
    roles = client.get("/roles").json()
    assert len(roles) == n
    assert all(r["status"] == "parsed" for r in roles)
    quill = next(r for r in roles if r["company"] == "Quillmark AI")
    assert quill["requirements"]["level"] == "senior"
    assert quill["requirements"]["remote"] == "onsite"
    assert "postgres" in quill["requirements"]["stack"]


def test_pdf_upload(client):
    jd = "Senior Backend Engineer\nRequirements:\n- Go and Postgres\n- Kafka\nRemote (US)"
    r = client.post(
        "/roles",
        data={"company": "Testco", "title": "Senior Backend Engineer"},
        files={"file": ("spec.pdf", minimal_pdf(jd), "application/pdf")},
    )
    assert r.status_code == 202, r.text
    role = next(x for x in client.get("/roles").json() if x["company"] == "Testco")
    assert role["status"] == "parsed"
    assert {"go", "postgres", "kafka"} <= set(role["requirements"]["stack"])


def test_engineer_to_intro_draft(client):
    seed_roles(client)
    r = client.post("/engineers", json={"github_username": "sample-platform-eng",
                                        "linkedin_url": "https://www.linkedin.com/in/someone"})
    assert r.status_code == 202
    eid = r.json()["id"]

    eng = client.get(f"/engineers/{eid}").json()
    assert eng["status"] == "enriched"
    assert eng["linkedin_url"].startswith("https://www.linkedin.com/")
    assert eng["profile_card"]["seniority_estimate"] in {"mid", "senior", "staff"}

    assert client.post(f"/engineers/{eid}/match").status_code == 202
    matches = client.get(f"/engineers/{eid}/matches").json()
    assert len(matches) == 3
    assert matches[0]["company"] == "Quillmark AI"
    assert all(0 <= m["judge_score"] <= 100 and len(m["reasons"].split("\n")) == 2 for m in matches)

    # approve -> draft from Cam, under 120 words, mentions 2 concrete repos
    r = client.post(f"/matches/{matches[0]['id']}/approve")
    assert r.status_code == 200
    draft = r.json()["draft"]
    assert len(draft["body"].split()) < 120
    card = eng["profile_card"]
    assert sum(repo["name"] in draft["body"] for repo in card["notable_repos"][:2]) == 2
    assert client.post(f"/matches/{matches[0]['id']}/approve").status_code == 409

    # reject needs a reason
    assert client.post(f"/matches/{matches[1]['id']}/reject", json={"reason": ""}).status_code == 422
    r = client.post(f"/matches/{matches[1]['id']}/reject", json={"reason": "Wants remote only"})
    assert r.json()["status"] == "rejected"

    # both decisions became labels
    import os

    labels = [json.loads(x) for x in Path(os.environ["FEEDBACK_PATH"]).read_text().splitlines()]
    assert [x["label"] for x in labels[-2:]] == ["good", "bad"]


def test_unknown_github_user_fails_cleanly(client):
    r = client.post("/engineers", json={"github_username": "no-such-user-xyz"})
    eng = client.get(f"/engineers/{r.json()['id']}").json()
    assert eng["status"] == "failed"
    assert "GitHubNotFound" in eng["error"]


def test_match_requires_enriched(client):
    r = client.post("/engineers", json={"github_username": "no-such-user-xyz"})
    assert client.post(f"/engineers/{r.json()['id']}/match").status_code == 409


def test_ui_login_and_review_page(client):
    from fastapi.testclient import TestClient

    from app.main import app

    anon = TestClient(app)
    assert anon.get("/review", follow_redirects=False).status_code == 303
    from tests.conftest import TEST_EMAIL, TEST_PASSWORD

    r = anon.post("/login", data={"email": TEST_EMAIL, "password": TEST_PASSWORD}, follow_redirects=False)
    assert r.status_code == 303
    assert anon.get("/review").status_code == 200
