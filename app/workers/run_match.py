"""Worker: run the matcher for one engineer and store the top 3 as proposed intros."""

import json
import logging

from sqlalchemy import delete

from app.db import session_scope
from app.models import Engineer, Match
from app.services.audit import audit
from app.services.llm import get_llm
from app.services.matcher import rank

log = logging.getLogger("worker.match")


def run_match(engineer_id: int) -> list[int]:
    with session_scope() as db:
        eng = db.get(Engineer, engineer_id)
        if eng is None or eng.status != "enriched" or eng.embedding is None:
            log.warning(json.dumps({"event": "match_skipped", "engineer_id": engineer_id}))
            return []
        # re-running replaces earlier undecided proposals; approved/rejected ones are kept as history
        db.execute(delete(Match).where(Match.engineer_id == engineer_id, Match.status == "proposed"))
        decided = {m.role_id for m in db.query(Match).filter(Match.engineer_id == engineer_id)}
        top, trace = rank(db, eng.profile_card, list(eng.embedding), get_llm(), exclude=decided)
        ids = []
        for c in top:
            m = Match(
                engineer_id=engineer_id, role_id=c.role.id, vector_score=round(c.vector_score, 4),
                judge_score=c.judgment.score, reasons="\n".join(c.judgment.reasons), red_flags=c.judgment.red_flags,
                judge_model=c.meta.model, latency_ms=c.meta.latency_ms, tokens_in=c.meta.tokens_in,
                tokens_out=c.meta.tokens_out, cost_usd=c.meta.cost_usd, status="proposed",
            )
            db.add(m)
            db.flush()
            ids.append(m.id)
        audit(db, "worker", "matched", "engineer", engineer_id, trace)
    log.info(json.dumps({"event": "match_done", "engineer_id": engineer_id, **trace}))
    return ids
