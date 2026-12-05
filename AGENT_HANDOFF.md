# Agent handoff: Cabana Agent Engine

You are taking over a working codebase. Your job is to **get it running end to end on this machine with the OpenAI API, prove it with the smoke test, and (optionally) push it to GitHub and deploy it.** Do not rewrite it from scratch; everything is implemented and tested. Read this file top to bottom before running anything.

---

## 0. Fill these in (from the human)

| Value | Where it goes | Required |
|---|---|---|
| `OPENAI_API_KEY` | `.env` | no: without it the app runs in offline mode |
| `SECRET_KEY` (long random string; signs session cookies) | `.env` | yes |
| `ADMIN_EMAIL` / `ADMIN_PASSWORD` (first sign-in account, 8+ char password) | `.env` | yes |
| `GITHUB_TOKEN` (fine-grained, public repos read-only) | `.env` | recommended (60 → 5,000 GitHub requests/hour) |
| GitHub repo URL, e.g. `https://github.com/Dhyan118/cabana-agent-engine` | step 6 | only to publish |
| Deploy target: Render (blueprint included) or none | step 7 | optional |

Never commit `.env` or print the keys. `.gitignore` already excludes `.env`.

---

## 1. What this is

Cabana is an invite-only recruiting service that acts like a sports agent for software engineers: engineers share a GitHub link, Cabana introduces them to Series A–D startups, and the founder (Cam) personally approves every intro. This app runs that workflow on a platform:

1. Admin adds startup roles (paste a JD or upload a PDF).
2. An engineer is submitted by GitHub username (LinkedIn URL stored only, never scraped).
3. Background workers enrich the engineer from GitHub into a profile card, and parse each JD into structured requirements. Both are embedded.
4. The matcher returns the top 3 roles: pgvector retrieval (top 20) → hard-conflict filter → LLM-as-judge (0–100 score, exactly 2 reason lines, red flags) → top 3.
5. Cam's review queue: **Approve** creates a warm intro email draft (never sent); **Reject** requires a reason. Both are audited and appended to `evals/feedback.jsonl` as labels.
6. `evals/run_evals.py` reports precision@3, hit@3, judge agreement, latency and cost per match against a 30-pair labelled golden set.

## 2. Architecture

![Architecture](docs/architecture.png)

```
Engineer (GitHub) ──┐                                   ┌─ enrich_engineer ─┐
                    ├─> FastAPI (API + HTMX UI) ─> Redis/RQ ─┼─ parse_role ──────┼─> Postgres 16 + pgvector
Startup JD / PDF ───┘                                   └─ run_match ───────┘        (HNSW cosine indexes)
                                                              │
                                        top 3 + score + 2 reasons
                                                              v
                                    Review queue (Cam) ─ approve ─> intro draft
                                              └─ approve/reject ─> feedback.jsonl ─> evals
```

| Layer | Choice |
|---|---|
| API + UI | FastAPI, Pydantic v2, Jinja2 + HTMX (vendored, no CDN) |
| DB | Postgres 16 + pgvector 0.6+, Alembic migrations, HNSW indexes |
| Queue | Redis 7 + RQ, retries with backoff (5s/15s/60s), `--with-scheduler` |
| LLM | `LLM_PROVIDER=auto`: OpenAI (Chat Completions, JSON mode) → Anthropic → offline rubric |
| Embeddings | `EMBEDDING_PROVIDER=openai` (text-embedding-3-small at 384 dims) or `local` |
| Packaging | Docker Compose: `api`, `worker` x2, `postgres` (pgvector/pgvector:pg16), `redis` |
| CI | GitHub Actions: ruff + pytest against a pgvector service container |

Full design notes: `docs/ARCHITECTURE.md`.

## 3. Prerequisites

- Docker Desktop (or Docker Engine + Compose v2) running
- `git`, `make` (optional; each make target is one `docker compose` command, see `Makefile`)
- Ports 8000, 5432, 6379 free (or edit `docker-compose.yml`)

## 4. Run it (copy exactly)

```bash
unzip cabana-agent-engine.zip && cd cabana-agent-engine
cp .env.example .env
# edit .env: set SECRET_KEY, ADMIN_EMAIL, ADMIN_PASSWORD (optional: OPENAI_API_KEY, GITHUB_TOKEN). Leave DATABASE_URL and REDIS_URL as they are for Docker.

make up        # = docker compose up --build -d   (api runs `alembic upgrade head` on start)
make seed      # = docker compose exec api python seed/seed.py --engineers
make smoke     # = docker compose exec api python scripts/smoke_test.py
```

`make seed` queues 15 fictional roles and 3 `sample-*` engineers and waits until roles are parsed (about 1 minute with OpenAI). `make smoke` must end with **All checks passed**. Then:

```bash
GITHUB=Dhyan118 make smoke   # also enrich + match a real GitHub profile (needs GitHub API access)
make evals                   # ~90 LLM calls, a few minutes, roughly $0.05–0.20; writes evals/report.md
```

Open http://localhost:8000 and sign in with `ADMIN_EMAIL` / `ADMIN_PASSWORD`. On macOS, `start-offline.command` does all of the above with no API key. API docs: http://localhost:8000/docs.

## 5. Acceptance checklist (all must be true)

- [ ] `curl localhost:8000/healthz` → `{"db":"ok","redis":"ok","mode":"openai:gpt-5.4-mini","embeddings":"openai"}`
- [ ] `make smoke` prints **All checks passed**
- [ ] UI: Roles page shows 15 roles with status `parsed`, level, stack, location
- [ ] UI: Engineers → submit a real GitHub username → profile card appears (summary, skills, notable repos, seniority)
- [ ] UI: **Find top 3 roles** → 3 cards, each with a score, 2 reason lines, red flags if any
- [ ] UI: Review queue → Approve shows an intro draft under 120 words naming 2 repos; Reject without a reason is refused
- [ ] UI: Evals page shows the report; `evals/feedback.jsonl` grows with each decision
- [ ] `docker compose logs worker` shows JSON lines: `enrich_done`, `parse_done`, `judge`, `match_done`
- [ ] UI: signing in with a wrong password is refused; the right email + password opens the dashboard
- [ ] `docker compose exec api pytest -q` → 37 passed (tests use a `cabana_test` database they create themselves)

If any box fails, fix the cause; do not weaken the check.

## 6. Publish to GitHub (only if the human gave a repo URL)

```bash
git init -b main && git add -A && git status   # confirm .env is NOT listed
git commit -m "Cabana Agent Engine: intake, workers, matcher, review queue, evals"
git remote add origin <REPO_URL> && git push -u origin main
```

CI runs automatically on push (`.github/workflows/ci.yml`) and needs no secrets: tests mock OpenAI and GitHub.

## 7. Deploy (optional, only if asked)

**Render:** New → Blueprint → pick the repo → `render.yaml` creates the web service, worker, Postgres 16 and Redis. Set `ADMIN_EMAIL`, `ADMIN_PASSWORD` and `OPENAI_API_KEY` when prompted (`SECRET_KEY` is generated). After the first deploy, open a shell on the web service and run `python seed/seed.py --engineers`. Render Postgres supports `CREATE EXTENSION vector` (the first migration runs it). `DATABASE_URL` in `postgres://` form is accepted as-is.

## 8. Configuration reference (`.env`)

| Variable | Default | Notes |
|---|---|---|
| `SECRET_KEY` | | signs session cookies; random per process if empty (sessions reset on restart) |
| `ADMIN_EMAIL` / `ADMIN_PASSWORD` / `ADMIN_NAME` | | first account, created at startup if missing |
| `COOKIE_SECURE` | `false` | `true` behind HTTPS |
| `SESSION_MAX_AGE_HOURS` | 168 | |
| `LOGIN_MAX_ATTEMPTS` / `LOGIN_WINDOW_SECONDS` | 5 / 900 | failed sign-ins per email+IP before a cool-down |
| `DATABASE_URL` | Docker service URL | `postgres://` and `postgresql://` are normalized to psycopg 3 |
| `REDIS_URL` | `redis://redis:6379/0` | |
| `LLM_PROVIDER` | `auto` | `auto`, `openai`, `anthropic`, `offline` |
| `OPENAI_API_KEY` | | enables OpenAI |
| `OPENAI_MODEL` | `gpt-5.4-mini` | any Chat Completions model with JSON mode; reasoning models work (temperature is dropped automatically if the model rejects it) |
| `OPENAI_BASE_URL` | `https://api.openai.com/v1` | any OpenAI-compatible endpoint |
| `OPENAI_COST_IN_PER_MTOK` / `OPENAI_COST_OUT_PER_MTOK` | 0.75 / 4.5 | only used for cost reporting; set to your model's price |
| `EMBEDDING_PROVIDER` | `openai` in `.env.example` | after changing it, run `make reembed` |
| `EMBEDDING_DIM` | 384 | must match the migration; do not change without a new migration |
| `GITHUB_TOKEN` | | raises the GitHub rate limit |
| `MATCH_RETRIEVE_K` / `MATCH_JUDGE_K` / `MATCH_KEEP_K` | 20 / 10 / 3 | retrieval depth, judge budget, results kept |

## 9. Code map

```
app/main.py                 FastAPI app, JSON logging, /healthz
app/config.py               settings + provider resolution
app/models.py               engineers, companies, roles, matches, intro_drafts, audit_log (pgvector columns, HNSW)
app/schemas.py              LLM output contracts (ProfileCard, Requirements, Judgment, EmailDraft) + API schemas
app/api/auth.py             POST /auth/login, /auth/logout, /auth/password, GET /auth/me
app/api/engineers.py        POST /engineers, GET /engineers/{id}, POST /engineers/{id}/match, GET .../matches
app/api/roles.py            POST /roles (JSON or multipart PDF), GET /roles
app/api/review.py           POST /matches/{id}/approve, /reject (JSON or HTMX)
app/api/ui.py               admin pages: login, account, dashboard, roles, engineers, review, drafts, evals
app/services/auth.py        scrypt password hashing, sign-in checks, bootstrap admin, login throttling
app/users.py                accounts CLI: create, set-password, list, deactivate
app/workers/                enrich_engineer, parse_role, run_match (RQ jobs)
app/services/llm.py         OpenAILLM, ClaudeLLM, OfflineLLM + prompts and judge rubric
app/services/matcher.py     retrieve -> filter -> judge -> top K
app/services/github.py      GitHub REST client with rate-limit backoff; sample-* fixtures
app/services/embeddings.py  openai / local / sentence-transformers
app/reembed.py              re-embed everything after switching embedding provider
evals/                      golden_set.jsonl (30 pairs), run_evals.py, report.md
seed/                       15 fictional roles (markdown), sample GitHub fixtures, seed.py
scripts/smoke_test.py       end-to-end acceptance test against the running stack
tests/                      37 pytest tests (OpenAI, Claude and GitHub mocked)
docs/                       ARCHITECTURE.md, architecture.png, screenshot
```

## 10. Rules

- Do not commit secrets. Do not log API keys.
- Do not send real emails; approvals create drafts only.
- Do not scrape LinkedIn; store the URL only.
- Seed data stays fictional. Do not add real Cabana clients.
- Keep the judge rubric (stack 40 / seniority 20 / domain 20 / repo evidence 20, missing must-have caps at 60). If you change prompts or scoring, run `make evals` and report before/after numbers.
- Keep functions small with type hints and docstrings. Run `ruff check .` and `pytest` before every commit.

## 11. Troubleshooting

| Symptom | Fix |
|---|---|
| `healthz` shows `"mode":"offline"` | `OPENAI_API_KEY` not reaching the container: check `.env`, then `docker compose up -d --force-recreate` |
| Roles stuck at `pending` | workers not running: `docker compose ps`, `make logs` |
| Engineer `failed` with `GitHubNotFound` | username does not exist |
| Engineer `failed` with HTTP 403 | GitHub rate limit: set `GITHUB_TOKEN` |
| `OpenAI 404 ... model` | set `OPENAI_MODEL` to a model your key can use |
| `OpenAI 401` | bad key or no billing on the OpenAI project |
| Match results look random after switching embeddings | `make reembed` |
| Port already in use | change the left side of `ports:` in `docker-compose.yml` |
| Start over with an empty database | `make reset && make up && make seed` |

## 12. Report back to the human

When done, reply with: the `healthz` output, the last 10 lines of `make smoke`, the metrics table from `evals/report.md`, the repo URL (if pushed) and the public URL (if deployed).
