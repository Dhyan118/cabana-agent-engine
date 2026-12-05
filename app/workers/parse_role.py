"""Worker: job description -> structured requirements (LLM) -> embedding."""

import io
import json
import logging

from pypdf import PdfReader

from app.db import session_scope
from app.models import Role
from app.services.audit import audit
from app.services.embeddings import get_embedder, role_text
from app.services.llm import get_llm

log = logging.getLogger("worker.parse_role")


def pdf_to_text(data: bytes) -> str:
    """Extract text from an uploaded PDF job spec."""
    reader = PdfReader(io.BytesIO(data))
    return "\n".join((page.extract_text() or "") for page in reader.pages).strip()


def parse_role(role_id: int) -> str:
    with session_scope() as db:
        role = db.get(Role, role_id)
        if role is None:
            return "missing"
        title, jd = role.title, role.raw_jd
    log.info(json.dumps({"event": "parse_start", "role_id": role_id, "title": title}))

    try:
        req, meta = get_llm().parse_role(title, jd)
        embedding = get_embedder().embed(role_text(title, req.model_dump()))
    except Exception as exc:  # noqa: BLE001
        with session_scope() as db:
            role = db.get(Role, role_id)
            role.status, role.error = "failed", f"{type(exc).__name__}: {exc}"[:500]
            audit(db, "worker", "parse_failed", "role", role_id, {"error": role.error})
        raise

    with session_scope() as db:
        role = db.get(Role, role_id)
        role.requirements, role.embedding, role.status, role.error = req.model_dump(), embedding, "parsed", None
        audit(db, "worker", "parsed", "role", role_id, {"model": meta.model, "level": req.level, "stack": req.stack[:8]})
    log.info(json.dumps({"event": "parse_done", "role_id": role_id, "level": req.level, "stack": req.stack[:6],
                         "latency_ms": meta.latency_ms}))
    return "parsed"
