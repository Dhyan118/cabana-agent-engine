"""Skill and domain vocabulary used by offline mode and the local embedder.

Maps free text (READMEs, repo topics, job descriptions) to canonical skill
and domain names so both sides of a match speak the same language.
"""

import re

SKILLS: dict[str, list[str]] = {
    "python": ["python", "py", "django", "flask", "pandas"],
    "fastapi": ["fastapi"],
    "django": ["django"],
    "typescript": ["typescript", "ts"],
    "javascript": ["javascript", "js", "node", "nodejs", "node.js"],
    "react": ["react", "nextjs", "next.js"],
    "go": ["go", "golang"],
    "rust": ["rust"],
    "java": ["java", "spring"],
    "kotlin": ["kotlin"],
    "swift": ["swift", "ios"],
    "c++": ["c++", "cpp"],
    "ruby": ["ruby", "rails"],
    "sql": ["sql"],
    "postgres": ["postgres", "postgresql", "pgvector"],
    "redis": ["redis"],
    "kafka": ["kafka"],
    "docker": ["docker", "container", "containers", "compose"],
    "kubernetes": ["kubernetes", "k8s", "helm"],
    "terraform": ["terraform", "iac"],
    "aws": ["aws", "lambda", "s3", "ec2", "ecs"],
    "gcp": ["gcp", "bigquery"],
    "ci/cd": ["ci/cd", "ci", "github actions", "cicd"],
    "observability": ["observability", "opentelemetry", "tracing", "prometheus", "grafana", "monitoring"],
    "distributed systems": ["distributed", "distributed systems", "consensus", "queues", "queue"],
    "llm": ["llm", "llms", "gpt", "claude", "anthropic", "openai", "prompt"],
    "rag": ["rag", "retrieval", "embeddings", "vector", "pinecone"],
    "agents": ["agent", "agents", "langgraph", "langchain", "tool calling", "mcp"],
    "evals": ["eval", "evals", "evaluation", "llm-as-judge"],
    "pytorch": ["pytorch", "torch"],
    "machine learning": ["ml", "machine learning", "model", "models", "training", "inference"],
    "reinforcement learning": ["rl", "reinforcement learning"],
    "data pipelines": ["etl", "pipeline", "pipelines", "spark", "pyspark", "airflow", "dbt"],
    "graphql": ["graphql"],
    "payments": ["payments", "stripe", "billing", "ledger"],
}

DOMAINS: dict[str, list[str]] = {
    "ai infrastructure": ["llm", "agents", "rag", "evals", "inference", "ml platform"],
    "developer tools": ["developer", "devtools", "cli", "sdk", "compiler"],
    "fintech": ["fintech", "payments", "banking", "ledger", "trading"],
    "healthcare": ["health", "healthcare", "clinical", "medical", "pharmacy", "medication"],
    "edtech": ["education", "learning platform", "learning products", "students", "teachers", "tutor", "k-12", "edtech"],
    "data platform": ["data platform", "warehouse", "etl", "analytics", "streaming"],
    "security": ["security", "auth", "identity", "compliance"],
    "marketplaces": ["marketplace", "two-sided", "logistics"],
    "smb software": ["small business", "smb", "small-business"],
    "robotics": ["robot", "robotics", "drone", "autonomy"],
}

_WORD = re.compile(r"[a-z0-9+#./-]+")


def _phrases(text: str) -> set[str]:
    words = _WORD.findall(text.lower())
    grams = set(words)
    grams.update(" ".join(words[i : i + 2]) for i in range(len(words) - 1))
    return grams


def extract(text: str, vocab: dict[str, list[str]]) -> list[str]:
    """Return canonical names from `vocab` mentioned in `text`, most frequent first."""
    lowered = text.lower()
    grams = _phrases(text)
    hits: dict[str, int] = {}
    for canon, aliases in vocab.items():
        n = 0
        for alias in aliases:
            if alias in grams:
                n += max(1, lowered.count(alias))
        if n:
            hits[canon] = n
    return [k for k, _ in sorted(hits.items(), key=lambda kv: -kv[1])]


def extract_skills(text: str) -> list[str]:
    return extract(text, SKILLS)


def extract_domains(text: str) -> list[str]:
    return extract(text, DOMAINS)


def normalize(items: list[str]) -> set[str]:
    """Map a list of free-form skill names onto canonical names."""
    out: set[str] = set()
    for item in items:
        found = extract_skills(item)
        out.update(found if found else [item.strip().lower()])
    return out
