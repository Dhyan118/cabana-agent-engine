"""Matching pipeline: retrieve (pgvector) -> filter (hard conflicts) -> rerank (LLM judge) -> keep top K."""

import json
import logging
import time
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Role
from app.schemas import LEVELS, Judgment
from app.services.llm import LLM, CallMeta

log = logging.getLogger("matcher")


@dataclass
class Candidate:
    role: Role
    vector_score: float
    judgment: Judgment | None = None
    meta: CallMeta | None = None


def retrieve(db: Session, embedding: list[float], k: int) -> list[Candidate]:
    """Top-k parsed roles by cosine similarity (HNSW index on roles.embedding)."""
    distance = Role.embedding.cosine_distance(embedding)
    rows = db.execute(
        select(Role, (1 - distance).label("sim")).where(Role.status == "parsed").order_by(distance).limit(k)
    ).all()
    return [Candidate(role=r, vector_score=float(sim)) for r, sim in rows]


def hard_conflict(card: dict, req: dict) -> str | None:
    """Return a reason if the role clearly conflicts with the engineer (no LLM spend on these)."""
    e = LEVELS.index(card.get("seniority_estimate", "mid"))
    r = LEVELS.index(req.get("level", "mid"))
    if abs(e - r) >= 3:
        return f"level conflict: {LEVELS[e]} engineer vs {LEVELS[r]} role"
    loc = (card.get("location") or "").lower()
    us_markers = ("usa", "united states", ", ca", "california", "new york", "san francisco", "nyc", "sf", "seattle",
                  "austin", "boston", "texas", "remote")
    if req.get("remote") == "onsite" and loc and not any(m in loc for m in us_markers):
        # conservative: only flag when the profile clearly lists a non-US location
        if any(c in loc for c in ("india", "germany", "uk", "london", "brazil", "canada", "berlin")):
            return f"on-site role in {req.get('location') or 'the US'}; engineer is in {card.get('location')}"
    return None


def rank(db: Session, card: dict, embedding: list[float], llm: LLM,
         exclude: set[int] | None = None) -> tuple[list[Candidate], dict]:
    """Run the full pipeline and return the top candidates plus a trace for logging.

    `exclude` holds role ids Cam already decided on for this engineer, so re-runs surface new roles.
    """
    s = get_settings()
    t0 = time.perf_counter()
    candidates = retrieve(db, embedding, s.match_retrieve_k)
    kept, filtered = [], []
    for c in candidates:
        if exclude and c.role.id in exclude:
            continue
        reason = hard_conflict(card, c.role.requirements or {})
        (filtered.append({"role_id": c.role.id, "reason": reason}) if reason else kept.append(c))

    to_judge = kept[: s.match_judge_k]
    for c in to_judge:
        c.judgment, c.meta = llm.judge(card, c.role.title, c.role.requirements or {})
        log.info(json.dumps({"event": "judge", "role_id": c.role.id, "vector": round(c.vector_score, 3),
                             "score": c.judgment.score, "latency_ms": c.meta.latency_ms,
                             "tokens_in": c.meta.tokens_in, "tokens_out": c.meta.tokens_out}))

    to_judge.sort(key=lambda c: (c.judgment.score, c.vector_score), reverse=True)
    top = to_judge[: s.match_keep_k]
    trace = {
        "retrieved": len(candidates),
        "filtered": filtered,
        "judged": len(to_judge),
        "kept": [c.role.id for c in top],
        "total_ms": int((time.perf_counter() - t0) * 1000),
        "cost_usd": round(sum(c.meta.cost_usd for c in to_judge if c.meta), 6),
    }
    return top, trace
