"""Provider-agnostic embeddings. Switch with EMBEDDING_PROVIDER; no code changes.

- local: hashed skill/word features, no network or key (default, deterministic)
- sentence-transformers: all-MiniLM-L6-v2 running locally (384 dims)
- openai: text-embedding-3-small with dimensions=EMBEDDING_DIM
"""

import hashlib
import math
from functools import lru_cache
from typing import Protocol

from app.config import get_settings
from app.services.skills import _phrases, extract_domains, extract_skills


class Embedder(Protocol):
    name: str

    def embed(self, text: str) -> list[float]: ...


def _l2(vec: list[float]) -> list[float]:
    norm = math.sqrt(sum(x * x for x in vec)) or 1.0
    return [x / norm for x in vec]


class LocalHashEmbedder:
    """Feature hashing over canonical skills (weighted), domains and word n-grams."""

    name = "local-hash"

    def __init__(self, dim: int) -> None:
        self.dim = dim

    def _add(self, vec: list[float], token: str, weight: float) -> None:
        h = int(hashlib.md5(token.encode()).hexdigest(), 16)
        vec[h % self.dim] += weight if (h >> 64) & 1 else -weight

    def embed(self, text: str) -> list[float]:
        vec = [0.0] * self.dim
        for skill in extract_skills(text):
            self._add(vec, f"skill:{skill}", 3.0)
        for domain in extract_domains(text):
            self._add(vec, f"domain:{domain}", 2.0)
        for gram in _phrases(text):
            if len(gram) > 2:
                self._add(vec, f"w:{gram}", 0.15)
        return _l2(vec)


class SentenceTransformerEmbedder:
    name = "all-MiniLM-L6-v2"

    def __init__(self) -> None:
        from sentence_transformers import SentenceTransformer  # optional dependency

        self.model = SentenceTransformer("sentence-transformers/all-MiniLM-L6-v2")

    def embed(self, text: str) -> list[float]:
        return self.model.encode(text, normalize_embeddings=True).tolist()


class OpenAIEmbedder:
    name = "text-embedding-3-small"

    def __init__(self, api_key: str, dim: int, base_url: str = "https://api.openai.com/v1") -> None:
        import httpx

        self.client = httpx.Client(base_url=base_url, headers={"Authorization": f"Bearer {api_key}"}, timeout=30)
        self.dim = dim

    def embed(self, text: str) -> list[float]:
        r = self.client.post("/embeddings", json={"model": self.name, "input": text[:8000], "dimensions": self.dim})
        r.raise_for_status()
        return r.json()["data"][0]["embedding"]


@lru_cache
def get_embedder() -> Embedder:
    s = get_settings()
    if s.embedding_provider == "sentence-transformers":
        return SentenceTransformerEmbedder()
    if s.embedding_provider == "openai":
        if not s.openai_api_key:
            raise RuntimeError("EMBEDDING_PROVIDER=openai needs OPENAI_API_KEY")
        return OpenAIEmbedder(s.openai_api_key, s.embedding_dim, s.openai_base_url)
    return LocalHashEmbedder(s.embedding_dim)


def profile_text(card: dict) -> str:
    """Text that represents an engineer for embedding: summary plus skills."""
    parts = [card.get("summary", "")]
    parts += card.get("skills", []) + card.get("top_languages", []) + card.get("domains", [])
    parts += [f"{r.get('name', '')} {r.get('why', '')}" for r in card.get("notable_repos", [])]
    return " \n".join(parts)


def role_text(title: str, req: dict) -> str:
    """Text that represents a role for embedding: title plus structured requirements."""
    parts = [title] + req.get("must_haves", []) + req.get("stack", []) + req.get("nice_to_haves", [])
    parts += req.get("domains", [])
    return " \n".join(parts)
