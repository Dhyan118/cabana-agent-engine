"""Re-embed every engineer and role with the current EMBEDDING_PROVIDER.

Run after switching providers (e.g. local -> openai), since vectors from different
models are not comparable:  python -m app.reembed
"""

from sqlalchemy import select

from app.db import session_scope
from app.models import Engineer, Role
from app.services.embeddings import get_embedder, profile_text, role_text


def main() -> None:
    emb = get_embedder()
    with session_scope() as db:
        roles = db.scalars(select(Role).where(Role.status == "parsed")).all()
        for r in roles:
            r.embedding = emb.embed(role_text(r.title, r.requirements or {}))
        engineers = db.scalars(select(Engineer).where(Engineer.status == "enriched")).all()
        for e in engineers:
            e.embedding = emb.embed(profile_text(e.profile_card or {}))
    print(f"re-embedded {len(roles)} roles and {len(engineers)} engineers with {emb.name}")


if __name__ == "__main__":
    main()
