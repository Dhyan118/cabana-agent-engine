"""Pydantic schemas: LLM output contracts and API input/output."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator

Seniority = Literal["junior", "mid", "senior", "staff"]
LEVELS: list[str] = ["junior", "mid", "senior", "staff"]


# ---------- LLM output contracts (validated; bad JSON is retried once) ----------


def _clip_list(v, n: int):
    if v is None:
        return []
    if isinstance(v, str):
        v = [x.strip() for x in v.split(",") if x.strip()]
    return list(v)[:n]


def _level(v):
    """Accept 'Senior', 'Sr.', 'principal', 'entry-level', etc. from model output."""
    t = str(v or "mid").strip().lower()
    if any(k in t for k in ("staff", "principal", "lead")):
        return "staff"
    if "sen" in t or t.startswith("sr"):
        return "senior"
    if any(k in t for k in ("jun", "entry", "intern", "new grad")):
        return "junior"
    return "mid"


class NotableRepo(BaseModel):
    name: str
    why: str = ""
    stars: int = 0

    @field_validator("why", mode="before")
    @classmethod
    def clip(cls, v):
        return str(v or "")[:200]


class ProfileCard(BaseModel):
    summary: str = Field(min_length=10)
    top_languages: list[str] = Field(default_factory=list)
    skills: list[str] = Field(default_factory=list)
    notable_repos: list[NotableRepo] = Field(default_factory=list)
    seniority_estimate: Seniority
    domains: list[str] = Field(default_factory=list)
    location: str | None = None

    @field_validator("summary", mode="after")
    @classmethod
    def clip_summary(cls, v: str) -> str:
        return v[:600]

    @field_validator("top_languages", "domains", mode="before")
    @classmethod
    def clip8(cls, v):
        return _clip_list(v, 8)

    @field_validator("skills", mode="before")
    @classmethod
    def clip25(cls, v):
        return _clip_list(v, 25)

    @field_validator("notable_repos", mode="before")
    @classmethod
    def clip5(cls, v):
        return _clip_list(v, 5)

    @field_validator("seniority_estimate", mode="before")
    @classmethod
    def norm_level(cls, v):
        if str(v).strip().lower() not in LEVELS and not any(k in str(v).lower() for k in ("sen", "sr", "jun", "staff", "mid",
                                                                                          "principal", "lead", "entry")):
            raise ValueError("seniority_estimate must be junior, mid, senior or staff")
        return _level(v)


class Requirements(BaseModel):
    must_haves: list[str] = Field(default_factory=list)
    nice_to_haves: list[str] = Field(default_factory=list)
    stack: list[str] = Field(default_factory=list)
    level: Seniority
    domains: list[str] = Field(default_factory=list)
    location: str | None = None
    remote: Literal["remote", "hybrid", "onsite"] = "onsite"
    comp: str | None = None

    @field_validator("must_haves", "nice_to_haves", mode="before")
    @classmethod
    def clip12(cls, v):
        return _clip_list(v, 12)

    @field_validator("stack", mode="before")
    @classmethod
    def clip20(cls, v):
        return [str(x).lower() for x in _clip_list(v, 20)]

    @field_validator("domains", mode="before")
    @classmethod
    def clip8(cls, v):
        return _clip_list(v, 8)

    @field_validator("level", mode="before")
    @classmethod
    def norm_level(cls, v):
        return _level(v)

    @field_validator("remote", mode="before")
    @classmethod
    def norm_remote(cls, v):
        t = str(v or "onsite").lower()
        return "hybrid" if "hybrid" in t else ("remote" if "remote" in t else "onsite")


class Judgment(BaseModel):
    score: int = Field(ge=0, le=100)
    reasons: list[str] = Field(min_length=2, max_length=2)
    red_flags: list[str] = Field(default_factory=list)

    @field_validator("reasons", mode="before")
    @classmethod
    def two_lines(cls, v):
        if isinstance(v, str):
            v = [x for x in v.splitlines() if x.strip()]
        v = list(v or [])
        return v[:2] if len(v) > 2 else v

    @field_validator("reasons")
    @classmethod
    def short_lines(cls, v: list[str]) -> list[str]:
        return [line.strip()[:220] for line in v]

    @field_validator("red_flags", mode="before")
    @classmethod
    def clip5(cls, v):
        return _clip_list(v, 5)


class EmailDraft(BaseModel):
    subject: str
    body: str

    @field_validator("subject", mode="after")
    @classmethod
    def clip_subject(cls, v: str) -> str:
        return v[:200]


# ---------- API ----------


class EngineerIn(BaseModel):
    github_username: str = Field(min_length=1, max_length=39, pattern=r"^[A-Za-z0-9-]+$")
    linkedin_url: HttpUrl | None = None


class EngineerOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    github_username: str
    linkedin_url: str | None
    status: str
    profile_card: dict | None
    error: str | None
    created_at: datetime
    last_matched_at: datetime | None = None


class RoleIn(BaseModel):
    company: str = Field(min_length=1, max_length=200)
    stage: str | None = None
    website: str | None = None
    title: str = Field(min_length=1, max_length=200)
    jd: str = Field(min_length=20)


class RoleOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    company: str
    title: str
    status: str
    requirements: dict | None


class MatchOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    role_id: int
    role_title: str
    company: str
    vector_score: float
    judge_score: int
    reasons: str
    red_flags: list | None
    status: str


class RejectIn(BaseModel):
    reason: str = Field(min_length=3, max_length=500)


class Accepted(BaseModel):
    id: int
    status: str
    job_id: str | None = None
