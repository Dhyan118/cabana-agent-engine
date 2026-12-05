"""Audit log and feedback-label helpers."""

import json
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import AuditLog


def audit(db: Session, actor: str, action: str, entity: str, entity_id: int | None, payload: dict | None = None) -> None:
    """Append an audit row; committed with the caller's transaction."""
    db.add(AuditLog(actor=actor, action=action, entity=entity, entity_id=entity_id, payload=payload or {}))


def append_feedback(record: dict) -> None:
    """Every review decision becomes a new eval label in evals/feedback.jsonl."""
    path = Path(get_settings().feedback_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    record = {**record, "at": datetime.now(UTC).isoformat()}
    with path.open("a") as f:
        f.write(json.dumps(record) + "\n")
