"""LLM layer: profile cards, JD parsing, the match judge and intro drafts.

Three interchangeable backends behind one contract (LLM_PROVIDER=auto|openai|anthropic|offline):
- OpenAILLM: OpenAI Chat Completions in JSON mode, validated against Pydantic, one retry on bad JSON.
- ClaudeLLM: Anthropic Claude, same validation and retry.
- OfflineLLM: deterministic rubric with the same contracts, used when no API key is set
  (keeps the demo, tests and CI free and reproducible).
Every call returns (result, CallMeta) so latency, tokens and cost are logged and stored.
"""

import json
import logging
import re
import time
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from functools import lru_cache
from typing import Protocol, TypeVar

import httpx
from pydantic import BaseModel, ValidationError

from app.config import get_settings
from app.schemas import LEVELS, EmailDraft, Judgment, ProfileCard, Requirements
from app.services.skills import extract_domains, extract_skills, normalize

log = logging.getLogger("llm")
T = TypeVar("T", bound=BaseModel)


@dataclass
class CallMeta:
    model: str
    latency_ms: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0


class LLM(Protocol):
    model: str

    def profile_card(self, raw: dict) -> tuple[ProfileCard, CallMeta]: ...
    def parse_role(self, title: str, jd: str) -> tuple[Requirements, CallMeta]: ...
    def judge(self, card: dict, title: str, req: dict) -> tuple[Judgment, CallMeta]: ...
    def intro_email(self, card: dict, username: str, title: str, company: str,
                    req: dict | None = None) -> tuple[EmailDraft, CallMeta]: ...


# --------------------------------------------------------------------------- prompts

PROFILE_PROMPT = """You are a technical recruiter's research assistant. From this GitHub data, write a profile card.
Only use evidence present in the data. Return JSON only, matching:
{"summary": str (2-3 sentences), "top_languages": [str], "skills": [str], "notable_repos": [{"name": str, "why": str, "stars": int}],
 "seniority_estimate": "junior"|"mid"|"senior"|"staff", "domains": [str], "location": str|null}"""

ROLE_PROMPT = """Extract structured requirements from this job description. Return JSON only, matching:
{"must_haves": [str], "nice_to_haves": [str], "stack": [str], "level": "junior"|"mid"|"senior"|"staff",
 "domains": [str], "location": str|null, "remote": "remote"|"hybrid"|"onsite", "comp": str|null}
Treat "founding" roles as at least "senior" unless the text says otherwise."""

JUDGE_PROMPT = """You are Cabana's matching judge. Decide whether this engineer is worth introducing to this role.
Score 0-100 with this rubric:
- stack overlap with must-haves and stack (40)
- seniority fit (20)
- domain fit (20)
- concrete evidence in their repos (20)
Be strict: a missing must-have caps the score at 60. Return JSON only:
{"score": int, "reasons": [line1, line2], "red_flags": [str]}
reasons: exactly 2 short lines. Line 1 = why it fits, citing evidence. Line 2 = the main gap or risk."""

EMAIL_PROMPT = """Write a short, warm, specific intro email from Cam (Cabana) to the startup's founder,
introducing the engineer for the role. Mention exactly 2 concrete things from their GitHub, chosen for relevance
to the role requirements, and the skills they share with it. Under 120 words.
No placeholders, no em dashes. Return JSON only: {"subject": str, "body": str}"""


def _json_block(text: str) -> str:
    m = re.search(r"\{.*\}", text, re.S)
    return m.group(0) if m else text


# --------------------------------------------------------------------------- hosted LLMs


class JsonLLM:
    """Shared logic for hosted models: JSON in, Pydantic-validated JSON out, one corrective retry."""

    model: str
    cost_in: float
    cost_out: float

    def _complete(self, system: str, messages: list[dict], max_tokens: int) -> tuple[str, int, int]:
        """Return (text, input_tokens, output_tokens). Implemented per provider."""
        raise NotImplementedError

    def _call(self, system: str, user: str, schema: type[T], max_tokens: int = 800) -> tuple[T, CallMeta]:
        meta = CallMeta(model=self.model)
        messages = [{"role": "user", "content": user}]
        for attempt in range(2):
            t0 = time.perf_counter()
            text, tin, tout = self._complete(system, messages, max_tokens)
            meta.latency_ms += int((time.perf_counter() - t0) * 1000)
            meta.tokens_in += tin
            meta.tokens_out += tout
            meta.cost_usd = round(meta.tokens_in / 1e6 * self.cost_in + meta.tokens_out / 1e6 * self.cost_out, 6)
            log.info(json.dumps({"event": "llm_call", "schema": schema.__name__, "attempt": attempt,
                                 "prompt": user[:500], "response": text[:500], **asdict(meta)}))
            try:
                return schema.model_validate_json(_json_block(text)), meta
            except ValidationError as exc:
                if attempt == 1:
                    raise
                messages += [
                    {"role": "assistant", "content": text or "{}"},
                    {"role": "user", "content": f"That JSON failed validation: {exc.errors()[:3]}. Return corrected JSON only."},
                ]
        raise RuntimeError("unreachable")

    def profile_card(self, raw: dict) -> tuple[ProfileCard, CallMeta]:
        return self._call(PROFILE_PROMPT, json.dumps(raw)[:24000], ProfileCard)

    def parse_role(self, title: str, jd: str) -> tuple[Requirements, CallMeta]:
        return self._call(ROLE_PROMPT, f"Title: {title}\n\n{jd[:16000]}", Requirements)

    def judge(self, card: dict, title: str, req: dict) -> tuple[Judgment, CallMeta]:
        user = f"ENGINEER PROFILE CARD:\n{json.dumps(card)}\n\nROLE: {title}\nREQUIREMENTS:\n{json.dumps(req)}"
        return self._call(JUDGE_PROMPT, user, Judgment, max_tokens=400)

    def intro_email(self, card: dict, username: str, title: str, company: str,
                    req: dict | None = None) -> tuple[EmailDraft, CallMeta]:
        user = f"Engineer (github.com/{username}):\n{json.dumps(card)}\n\nRole: {title} at {company}"
        if req:
            user += f"\nRole requirements: {json.dumps(req)}"
        return self._call(EMAIL_PROMPT, user, EmailDraft, max_tokens=400)


class ClaudeLLM(JsonLLM):
    """Anthropic Claude via the Messages API, temperature 0."""

    def __init__(self, api_key: str, model: str) -> None:
        import anthropic

        self.client = anthropic.Anthropic(api_key=api_key)
        self.model = model
        s = get_settings()
        self.cost_in, self.cost_out = s.llm_cost_in_per_mtok, s.llm_cost_out_per_mtok

    def _complete(self, system: str, messages: list[dict], max_tokens: int) -> tuple[str, int, int]:
        resp = self.client.messages.create(model=self.model, max_tokens=max_tokens, temperature=0,
                                           system=system, messages=messages)
        text = "".join(b.text for b in resp.content if getattr(b, "type", "") == "text")
        return text, resp.usage.input_tokens, resp.usage.output_tokens


class OpenAILLM(JsonLLM):
    """OpenAI via Chat Completions with JSON mode.

    Reasoning models reject a custom temperature: the first 400 that names `temperature`
    switches it off for the rest of the process. Reasoning tokens count against the
    completion budget, so the budget is padded.
    """

    def __init__(self, api_key: str, model: str, base_url: str = "https://api.openai.com/v1",
                 transport: httpx.BaseTransport | None = None) -> None:
        self.http = httpx.Client(base_url=base_url, headers={"Authorization": f"Bearer {api_key}"},
                                 timeout=90, transport=transport)
        self.model = model
        s = get_settings()
        self.cost_in, self.cost_out = s.openai_cost_in_per_mtok, s.openai_cost_out_per_mtok
        self.send_temperature = True

    def _complete(self, system: str, messages: list[dict], max_tokens: int) -> tuple[str, int, int]:
        body = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, *messages],
            "response_format": {"type": "json_object"},
            "max_completion_tokens": max_tokens + 3000,
        }
        if self.send_temperature:
            body["temperature"] = 0
        for _ in range(3):
            r = self.http.post("/chat/completions", json=body)
            if r.status_code == 400 and "temperature" in r.text and "temperature" in body:
                self.send_temperature = False
                body.pop("temperature")
                continue
            if r.status_code in (429, 500, 502, 503):
                time.sleep(2)
                continue
            break
        if r.status_code >= 400:
            raise RuntimeError(f"OpenAI {r.status_code}: {r.text[:300]}")
        data = r.json()
        usage = data.get("usage") or {}
        text = data["choices"][0]["message"].get("content") or ""
        return text, usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0)


# --------------------------------------------------------------------------- Offline

_CITIES = ["San Francisco", "SF", "New York", "NYC", "Austin", "Seattle", "Boston", "Los Angeles", "Denver", "Chicago"]


class OfflineLLM:
    """Deterministic, rule-based stand-in with the same contracts as ClaudeLLM."""

    model = "offline-rubric-v1"

    # ---- profile card
    def profile_card(self, raw: dict) -> tuple[ProfileCard, CallMeta]:
        t0 = time.perf_counter()
        repos = raw.get("repos", [])
        corpus = " ".join(
            [raw.get("bio") or ""]
            + [f"{r['name'].replace('-', ' ')} {r.get('description') or ''} {' '.join(r.get('topics', []))} {r.get('readme', '')}" for r in repos]
        )
        lang_bytes: dict[str, int] = {}
        for r in repos:
            for lang, n in (r.get("languages") or {}).items():
                lang_bytes[lang] = lang_bytes.get(lang, 0) + n
        top_languages = [k for k, _ in sorted(lang_bytes.items(), key=lambda kv: -kv[1])][:5]
        skills = list(dict.fromkeys(extract_skills(corpus) + [s.lower() for s in top_languages]))[:20]

        stars = sum(r.get("stars", 0) for r in repos)
        years = 0.0
        if raw.get("created_at"):
            created = datetime.fromisoformat(raw["created_at"].replace("Z", "+00:00"))
            years = (datetime.now(UTC) - created).days / 365
        followers = raw.get("followers", 0)
        if stars >= 2000 or followers >= 1000:
            level = "staff"
        elif years >= 6 or stars >= 200 or followers >= 150:
            level = "senior"
        elif years >= 2 or stars >= 20:
            level = "mid"
        else:
            level = "junior"

        def repo_text(r: dict) -> str:
            return f"{r['name'].replace('-', ' ')} {r.get('description') or ''} {' '.join(r.get('topics', []))} {r.get('readme', '')}"

        def repo_rank(r: dict) -> tuple:
            # stars first; on ties prefer repos with real engineering signal and a description
            return (r.get("stars", 0), len(extract_skills(repo_text(r))), bool(r.get("description")), r.get("pushed_at") or "")

        login = (raw.get("login") or "").lower()
        showcase = [r for r in repos if r["name"].lower() != login]  # skip the profile-README repo
        notable = []
        for r in sorted(showcase or repos, key=repo_rank, reverse=True)[:3]:
            hits = extract_skills(repo_text(r))
            why = (r.get("description") or "").strip() or f"Built with {', '.join(hits[:3]) or 'no listed stack'}"
            notable.append({"name": r["name"], "why": why[:180], "stars": r.get("stars", 0)})

        name = raw.get("name") or raw.get("login")
        domains = extract_domains(corpus)[:5]
        summary = (
            f"{name} builds mostly in {', '.join(top_languages[:3]) or 'several languages'}, "
            f"with public work in {', '.join(skills[:4]) or 'general software'}. "
            f"Strongest repos: {', '.join(n['name'] for n in notable) or 'none public'}."
        )
        card = ProfileCard(
            summary=summary, top_languages=top_languages, skills=skills, notable_repos=notable,
            seniority_estimate=level, domains=domains, location=raw.get("location"),
        )
        return card, CallMeta(model=self.model, latency_ms=int((time.perf_counter() - t0) * 1000))

    # ---- JD parsing
    def parse_role(self, title: str, jd: str) -> tuple[Requirements, CallMeta]:
        t0 = time.perf_counter()
        must, nice, bucket = [], [], None
        for line in jd.splitlines():
            low = line.strip().lower()
            if not low:
                continue
            if re.match(r"^#+|^[a-z ].*:$", low) or low.endswith(":"):
                if any(k in low for k in ("nice", "bonus", "plus")):
                    bucket = nice
                elif any(k in low for k in ("must", "require", "you have", "what you bring", "qualifications")):
                    bucket = must
                else:
                    bucket = None
                continue
            if bucket is not None and re.match(r"^[-*•]", line.strip()):
                bucket.append(line.strip().lstrip("-*• ").strip()[:160])

        text = f"{title}\n{jd}"
        low = text.lower()
        stack = extract_skills(text)
        if not must:
            must = stack[:5]
        if re.search(r"\b(staff|principal)\b", low):
            level = "staff"
        elif re.search(r"\b(senior|sr\.?|founding|lead)\b", low):
            level = "senior"
        elif re.search(r"\b(junior|new grad|entry[- ]level|intern)\b", low):
            level = "junior"
        else:
            level = "mid"
        remote = "remote" if re.search(r"\bremote\b", low) and "not remote" not in low else "onsite"
        if "hybrid" in low:
            remote = "hybrid"
        location = next((c for c in _CITIES if re.search(rf"\b{re.escape(c.lower())}\b", low)), None)
        comp = re.search(r"\$\s?\d{2,3}\s?[kK]\s*[-–to ]+\s*\$?\s?\d{2,3}\s?[kK]", text)
        req = Requirements(
            must_haves=must[:12], nice_to_haves=nice[:12], stack=stack[:20], level=level,
            domains=extract_domains(text)[:5], location=location, remote=remote,
            comp=comp.group(0) if comp else None,
        )
        return req, CallMeta(model=self.model, latency_ms=int((time.perf_counter() - t0) * 1000))

    # ---- judge
    def judge(self, card: dict, title: str, req: dict) -> tuple[Judgment, CallMeta]:
        t0 = time.perf_counter()
        eng = normalize(card.get("skills", []) + card.get("top_languages", []))
        role_stack = normalize(req.get("stack", []))
        known = set(_known_skills())
        must: set[str] = set()
        missing_must: list[str] = []
        for line in req.get("must_haves", []):
            wanted = set(extract_skills(line)) & known
            if not wanted:
                continue
            must |= wanted
            hit = wanted & eng
            # "Go or Java" needs one of them; "Postgres and Redis" needs at least half
            ok = bool(hit) if re.search(r"\bor\b|/", line.lower()) else len(hit) * 2 >= len(wanted)
            if not ok:
                missing_must.append(" or ".join(sorted(wanted - eng)) if " or " in line.lower() else ", ".join(sorted(wanted - eng)))
        need = role_stack | must
        overlap = sorted(eng & need)
        stack_pts = 40 * len(eng & need) / max(1, len(need))

        e_lvl = LEVELS.index(card.get("seniority_estimate", "mid"))
        r_lvl = LEVELS.index(req.get("level", "mid"))
        gap = abs(e_lvl - r_lvl)
        level_pts = [20, 12, 4, 0][gap]

        e_dom, r_dom = set(card.get("domains", [])), set(req.get("domains", []))
        shared_dom = sorted(e_dom & r_dom)
        dom_pts = 20 if shared_dom else (10 if not r_dom else 4)

        evidence = []
        for repo in card.get("notable_repos", []):
            hits = normalize(extract_skills(f"{repo.get('name', '')} {repo.get('why', '')}")) & need
            if hits:
                evidence.append((repo["name"], sorted(hits)[0]))
        ev_pts = min(20, 7 * len(evidence))

        score = round(stack_pts + level_pts + dom_pts + ev_pts)
        loc = (card.get("location") or "").lower()
        loc_conflict = bool(req.get("remote") in ("onsite", "hybrid") and req.get("location") and loc
                            and not _same_city(loc, req["location"]))
        if loc_conflict:
            score -= 10
        if missing_must:
            score = min(score, 60)

        lvl = card.get("seniority_estimate", "mid")
        line1 = f"Overlap on {', '.join(overlap[:4]) or 'little of the stack'}; {lvl} profile for a {req.get('level', 'mid')} role"
        if evidence:
            line1 += f"; evidence in {evidence[0][0]} ({evidence[0][1]})"
        if shared_dom:
            line1 += f"; domain fit: {shared_dom[0]}"
        if missing_must:
            line2 = f"Gap: no public evidence of {'; '.join(missing_must[:3])}."
        elif loc_conflict:
            line2 = f"Risk: role is {req.get('remote')} in {req['location']}; engineer lists {card.get('location')}, confirm relocation."
        elif gap >= 1:
            line2 = f"Risk: seniority is {lvl} vs a {req.get('level')} role; probe scope on the call."
        else:
            line2 = "Main risk: GitHub shows code, not scope; confirm ownership of production systems on the call."

        flags = []
        if missing_must:
            flags.append(f"missing must-haves: {'; '.join(missing_must[:3])}")
        if gap >= 2:
            flags.append("seniority gap of 2+ levels")
        if loc_conflict:
            flags.append(f"{req.get('remote')} in {req['location']}; engineer lists {card.get('location')}")
        j = Judgment(score=max(0, min(100, score)), reasons=[line1 + ".", line2], red_flags=flags)
        return j, CallMeta(model=self.model, latency_ms=int((time.perf_counter() - t0) * 1000))

    # ---- intro email
    def intro_email(self, card: dict, username: str, title: str, company: str,
                    req: dict | None = None) -> tuple[EmailDraft, CallMeta]:
        """Short intro from Cam: cites the 2 repos most relevant to this role and the skills they share."""
        t0 = time.perf_counter()
        req = req or {}
        need = normalize(req.get("stack", []) + req.get("must_haves", []))
        eng = normalize(card.get("skills", []) + card.get("top_languages", []))
        shared = [s for s in card.get("skills", []) if s in need] or sorted(eng & need)

        def relevance(r: dict) -> int:
            return len(normalize(extract_skills(f"{r.get('name', '').replace('-', ' ')} {r.get('why', '')}")) & need)

        repos = sorted(card.get("notable_repos", []), key=relevance, reverse=True)[:2]
        things = [f"{r['name']} ({r['why'].rstrip('.')})" for r in repos] or ["their public GitHub work"]
        if shared:
            fit = f"Their public work covers {', '.join(shared[:3])}, which is the core of this role."
        else:
            top = ", ".join(card.get("skills", [])[:3]) or "general software"
            fit = f"Their strongest public work is in {top}, so the call should test fit for this stack."
        body = (
            f"Hi,\n\nI'd like to introduce github.com/{username} for your {title} role. "
            f"Two things stood out on their GitHub: {things[0]}"
            + (f", and {things[1]}" if len(things) > 1 else "")
            + f". {fit}\n\n"
            f"I think a 20-minute call is worth both of your time. Happy to set it up if you're interested.\n\nBest,\nCam"
        )
        draft = EmailDraft(subject=f"Intro: {username} for {title} at {company}", body=body)
        return draft, CallMeta(model=self.model, latency_ms=int((time.perf_counter() - t0) * 1000))


def _known_skills() -> list[str]:
    from app.services.skills import SKILLS

    return list(SKILLS)


def _same_city(a: str, b: str) -> bool:
    alias = {"sf": "san francisco", "nyc": "new york", "bay area": "san francisco"}
    a, b = a.lower(), b.lower()
    a = next((v for k, v in alias.items() if k in a), a)
    b = alias.get(b, b)
    return b in a or a in b


@lru_cache
def get_llm() -> LLM:
    s = get_settings()
    provider = s.resolved_llm_provider
    if provider == "openai":
        return OpenAILLM(s.openai_api_key, s.openai_model, base_url=s.openai_base_url)
    if provider == "anthropic":
        return ClaudeLLM(s.anthropic_api_key, s.llm_model)
    return OfflineLLM()
