"""Matcher ranking, hard filters and the judge rubric."""

from app.db import SessionLocal
from app.services.embeddings import get_embedder, profile_text
from app.services.llm import OfflineLLM
from app.services.matcher import hard_conflict, rank
from tests.helpers import seed_roles

PLATFORM = {
    "summary": "Backend and platform engineer building Python services, queues and LLM infrastructure.",
    "top_languages": ["Python"], "skills": ["python", "fastapi", "postgres", "redis", "docker", "ci/cd", "llm", "rag"],
    "notable_repos": [{"name": "queue-service", "why": "Redis job queue in Python", "stars": 100}],
    "seniority_estimate": "senior", "domains": ["ai infrastructure"], "location": "San Francisco, CA",
}
IOS = {
    "summary": "iOS engineer shipping consumer fintech apps in Swift.", "top_languages": ["Swift"], "skills": ["swift"],
    "notable_repos": [{"name": "budget-swift", "why": "Finance app in Swift", "stars": 50}],
    "seniority_estimate": "senior", "domains": ["fintech"], "location": "New York, NY",
}


def _top(card):
    db = SessionLocal()
    try:
        top, trace = rank(db, card, get_embedder().embed(profile_text(card)), OfflineLLM())
        return [c.role.company.name for c in top], [c.judgment.score for c in top], trace
    finally:
        db.close()


def test_ranking_puts_best_fit_first(client):
    seed_roles(client)
    names, scores, trace = _top(PLATFORM)
    assert names[0] == "Quillmark AI"
    assert scores == sorted(scores, reverse=True)
    assert trace["retrieved"] <= 20 and len(trace["kept"]) == 3

    names, _, _ = _top(IOS)
    assert names[0] == "Mintbridge"


def test_missing_must_have_caps_score():
    req = {"must_haves": ["Go or Java in production", "Kafka"], "stack": ["go", "java", "kafka"], "level": "senior",
           "domains": ["fintech"], "remote": "remote"}
    j, _ = OfflineLLM().judge(IOS, "Backend", req)
    assert j.score <= 60
    assert any("missing must-haves" in f for f in j.red_flags)


def test_or_must_have_needs_only_one():
    card = {**PLATFORM, "skills": ["java", "kafka"]}
    req = {"must_haves": ["Go or Java in production"], "stack": ["go", "java"], "level": "senior", "remote": "remote"}
    j, _ = OfflineLLM().judge(card, "Backend", req)
    assert not any("missing" in f for f in j.red_flags)


def test_hard_conflict_filters_level_and_location():
    assert hard_conflict({"seniority_estimate": "staff"}, {"level": "junior"})
    assert hard_conflict({"seniority_estimate": "senior", "location": "Berlin, Germany"}, {"level": "senior", "remote": "onsite"})
    assert hard_conflict({"seniority_estimate": "senior", "location": "Austin, TX"}, {"level": "senior", "remote": "onsite"}) is None
