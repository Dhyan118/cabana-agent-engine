"""JSON schema validation, the Claude retry-on-bad-JSON path and GitHub backoff, all mocked."""

import json
from types import SimpleNamespace

import httpx
import pytest
from pydantic import ValidationError

from app.schemas import Judgment, ProfileCard, Requirements
from app.services.github import GitHubClient, GitHubNotFound
from app.services.llm import ClaudeLLM, OfflineLLM


def test_profile_card_rejects_unknown_seniority():
    with pytest.raises(ValidationError):
        ProfileCard(summary="A valid summary here.", seniority_estimate="wizard")


def test_judgment_needs_exactly_two_reasons_and_bounded_score():
    with pytest.raises(ValidationError):
        Judgment(score=50, reasons=["only one"])
    with pytest.raises(ValidationError):
        Judgment(score=101, reasons=["a", "b"])


def test_requirements_defaults():
    r = Requirements(level="mid")
    assert r.remote == "onsite" and r.stack == []


class FakeMessages:
    def __init__(self, outputs):
        self.outputs, self.calls = list(outputs), []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        text = self.outputs.pop(0)
        return SimpleNamespace(content=[SimpleNamespace(type="text", text=text)],
                               usage=SimpleNamespace(input_tokens=100, output_tokens=40))


def _claude(outputs) -> tuple[ClaudeLLM, FakeMessages]:
    llm = ClaudeLLM.__new__(ClaudeLLM)
    fake = FakeMessages(outputs)
    llm.client, llm.model, llm.cost_in, llm.cost_out = SimpleNamespace(messages=fake), "claude-test", 3.0, 15.0
    return llm, fake


def test_claude_retries_once_on_bad_json():
    good = json.dumps({"score": 82, "reasons": ["Strong Python and Postgres.", "No Kubernetes."], "red_flags": []})
    llm, fake = _claude(["not json at all", good])
    j, meta = llm.judge({"skills": ["python"]}, "Platform", {"level": "senior"})
    assert j.score == 82 and len(fake.calls) == 2
    assert fake.calls[0]["temperature"] == 0
    assert meta.tokens_in == 200 and meta.cost_usd > 0


def test_claude_gives_up_after_second_bad_json():
    llm, _ = _claude(["{}", '{"score": 500}'])
    with pytest.raises(ValidationError):
        llm.judge({}, "Platform", {})


def test_offline_profile_card_from_raw_github():
    raw = {"login": "x", "created_at": "2015-01-01T00:00:00Z", "followers": 10, "location": "SF",
           "repos": [{"name": "queue", "description": "Redis queue in Python", "stars": 300, "topics": ["redis"],
                      "languages": {"Python": 1000}, "readme": "docker compose"}]}
    card, _ = OfflineLLM().profile_card(raw)
    assert card.seniority_estimate == "senior"
    assert {"redis", "python", "docker"} <= set(card.skills)


def test_github_backoff_on_rate_limit(monkeypatch):
    calls = {"n": 0}
    monkeypatch.setattr("app.services.github.time.sleep", lambda s: None)

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/users/octo":
            calls["n"] += 1
            if calls["n"] == 1:
                return httpx.Response(403, headers={"x-ratelimit-remaining": "0"})
            return httpx.Response(200, json={"login": "octo", "created_at": "2020-01-01T00:00:00Z"})
        if path == "/users/octo/repos":
            return httpx.Response(200, json=[{"name": "r", "fork": False, "stargazers_count": 3}])
        if path.endswith("/languages"):
            return httpx.Response(200, json={"Go": 10})
        return httpx.Response(404)

    data = GitHubClient(transport=httpx.MockTransport(handler)).fetch_profile("octo")
    assert calls["n"] == 2
    assert data["repos"][0]["languages"] == {"Go": 10}


def test_github_404_raises_not_found():
    client = GitHubClient(transport=httpx.MockTransport(lambda r: httpx.Response(404)))
    with pytest.raises(GitHubNotFound):
        client.fetch_profile("ghost")
