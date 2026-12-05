"""OpenAI provider: JSON mode, temperature fallback for reasoning models, retry and cost; all mocked."""

import json

import httpx

from app.config import Settings
from app.services.llm import OpenAILLM


def _reply(content: str, tin: int = 120, tout: int = 30) -> httpx.Response:
    return httpx.Response(200, json={"choices": [{"message": {"content": content}}],
                                     "usage": {"prompt_tokens": tin, "completion_tokens": tout}})


GOOD = json.dumps({"score": 88, "reasons": ["Python, Postgres and Redis in two repos.", "No Kubernetes."], "red_flags": []})


def test_openai_json_mode_and_cost():
    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(json.loads(req.content))
        return _reply(GOOD)

    llm = OpenAILLM("sk-test", "gpt-test", transport=httpx.MockTransport(handler))
    j, meta = llm.judge({"skills": ["python"]}, "Platform", {"level": "senior"})
    assert j.score == 88
    assert seen[0]["response_format"] == {"type": "json_object"}
    assert seen[0]["temperature"] == 0
    assert seen[0]["messages"][0]["role"] == "system"
    assert meta.tokens_in == 120 and meta.cost_usd > 0


def test_openai_drops_temperature_for_reasoning_models():
    bodies = []

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content)
        bodies.append(body)
        if "temperature" in body:
            return httpx.Response(400, json={"error": {"message": "Unsupported value: 'temperature'"}})
        return _reply(GOOD)

    llm = OpenAILLM("sk-test", "reasoning-model", transport=httpx.MockTransport(handler))
    j, _ = llm.judge({}, "Platform", {})
    assert j.score == 88 and len(bodies) == 2 and "temperature" not in bodies[1]
    llm.judge({}, "Platform", {})
    assert "temperature" not in bodies[-1]  # remembered for later calls


def test_openai_retries_once_on_invalid_json():
    outputs = iter(['{"score": 300}', GOOD])
    llm = OpenAILLM("sk-test", "gpt-test", transport=httpx.MockTransport(lambda r: _reply(next(outputs))))
    j, meta = llm.judge({}, "Platform", {})
    assert j.score == 88 and meta.tokens_in == 240


def test_provider_resolution():
    assert Settings(openai_api_key="sk", anthropic_api_key=None, _env_file=None).resolved_llm_provider == "openai"
    assert Settings(openai_api_key=None, anthropic_api_key="a", _env_file=None).resolved_llm_provider == "anthropic"
    assert Settings(openai_api_key=None, anthropic_api_key=None, _env_file=None).resolved_llm_provider == "offline"
    assert Settings(openai_api_key="sk", llm_provider="offline", _env_file=None).resolved_llm_provider == "offline"
