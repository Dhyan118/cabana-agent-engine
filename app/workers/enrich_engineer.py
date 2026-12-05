"""Worker: GitHub -> profile card (LLM) -> embedding."""

import json
import logging

from app.db import session_scope
from app.models import Engineer
from app.services.audit import audit
from app.services.embeddings import get_embedder, profile_text
from app.services.github import GitHubNotFound, fetch_github
from app.services.llm import get_llm

log = logging.getLogger("worker.enrich")


def enrich_engineer(engineer_id: int) -> str:
    with session_scope() as db:
        eng = db.get(Engineer, engineer_id)
        if eng is None:
            return "missing"
        username = eng.github_username
    log.info(json.dumps({"event": "enrich_start", "engineer_id": engineer_id, "github": username}))

    try:
        raw = fetch_github(username)
        card, meta = get_llm().profile_card(raw)
        embedding = get_embedder().embed(profile_text(card.model_dump()))
    except Exception as exc:  # noqa: BLE001 - record any failure, then let RQ retry transient ones
        with session_scope() as db:
            eng = db.get(Engineer, engineer_id)
            eng.status, eng.error = "failed", f"{type(exc).__name__}: {exc}"[:500]
            audit(db, "worker", "enrich_failed", "engineer", engineer_id, {"error": eng.error})
        log.error(json.dumps({"event": "enrich_failed", "engineer_id": engineer_id, "error": str(exc)[:300]}))
        if isinstance(exc, GitHubNotFound):
            return "failed"
        raise

    with session_scope() as db:
        eng = db.get(Engineer, engineer_id)
        eng.raw_github, eng.profile_card, eng.embedding = raw, card.model_dump(), embedding
        eng.status, eng.error = "enriched", None
        audit(db, "worker", "enriched", "engineer", engineer_id,
              {"source": raw.get("source"), "model": meta.model, "latency_ms": meta.latency_ms,
               "repos": len(raw.get("repos", []))})
    log.info(json.dumps({"event": "enrich_done", "engineer_id": engineer_id, "source": raw.get("source"),
                         "seniority": card.seniority_estimate, "skills": card.skills[:6], "latency_ms": meta.latency_ms}))
    return "enriched"
