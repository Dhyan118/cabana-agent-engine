# Cabana Agent Engine

Cabana works like a sports agent for software engineers: an engineer shares a GitHub link, the agent decides which Series A–D startups are worth their time, and Cam personally reviews every intro before it goes out. This project runs that workflow on a real platform. Engineers and job specs come in through an API, background workers build a profile card from GitHub and structured requirements from each JD, a matcher proposes the top 3 roles with a 0–100 score and a two-line reason, and nothing leaves until Cam approves it. An approval drafts a warm intro; every approve or reject becomes a label for the eval suite.

It is a thin, working slice: ingestion, workers, AI matching with explanations, a human approval gate and evals, end to end.

> Independent prototype built for Cabana's Founding Engineer, Platform application. Not affiliated with Cabana. All companies, roles and sample engineers are fictional.

## Demo

[![Watch the demo on YouTube](docs/demo-poster.jpg)](https://youtu.be/8AlR1zl-zsg)

**[▶ Watch the demo on YouTube](https://youtu.be/8AlR1zl-zsg)**: sign in → roles parsed from JDs → engineer enriched from GitHub → top 3 matches with scores and reasons → Cam approves (intro draft) or rejects (reason required) → evals.

![Matches with reasons and an approved intro draft](docs/screenshot-approve.png)

| Sign in | Roles |
|---|---|
| ![Email and password sign-in](docs/screenshot-login.png) | ![Parsed startup roles](docs/screenshot-roles.png) |

![Architecture](docs/architecture.png)

Full write-up: **[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)**

## Architecture

```mermaid
flowchart LR
    E["Engineer<br/>GitHub username"] --> API
    C["Company brief<br/>JD text or PDF"] --> API
    API["FastAPI<br/>API + admin UI"] -->|enqueue| Q[("Redis + RQ")]
    Q --> W["Workers<br/>enricher · role parser · matcher"]
    W <--> DB[("Postgres + pgvector")]
    W -->|"top 3, score, reasons"| R["Cam's review queue"]
    R -->|approve| D["Intro draft"]
    R -->|"approve / reject"| L["Labels -> evals"]
```

**Matcher:** retrieve the top 20 roles by pgvector cosine similarity (HNSW) → drop hard conflicts (level, location) with no LLM spend → LLM-as-judge at temperature 0 with a fixed rubric (stack 40, seniority 20, domain 20, repo evidence 20; a missing must-have caps the score at 60) → keep the top 3 with reasons, red flags, tokens, latency and cost.

## Design choices and trade-offs

| Layer | Choice | Why (vs alternative) |
|---|---|---|
| API | FastAPI + Pydantic v2 | typed, async, auto OpenAPI docs at `/docs` |
| DB | Postgres 16 + pgvector | one database for data and vectors, transactional (vs Pinecone + a second store) |
| Queue | Redis + RQ | simple, visible jobs with retries and backoff (vs Celery's extra moving parts) |
| LLM | provider interface: OpenAI (JSON mode) or Anthropic Claude | swap with `LLM_PROVIDER`; every response validated against Pydantic, one corrective retry on bad JSON |
| Offline mode | deterministic rubric with the same contracts | CI, tests and local demos run free and reproducibly with no API key |
| Embeddings | provider interface: `openai` (text-embedding-3-small, 384 dims), `local`, `sentence-transformers` | swap with `EMBEDDING_PROVIDER`; `python -m app.reembed` re-indexes |
| Migrations | Alembic | |
| Review UI | Jinja2 + HTMX inside the same app | no separate frontend to build or deploy |
| Auth | email + password accounts, scrypt hashes, signed session cookie | no third-party auth service; standard library hashing |
| Tracing | structured JSON logs, audit table | every worker step and judge call is inspectable |
| Packaging | Docker Compose: api, 2 workers, postgres, redis | one command to start |
| CI | GitHub Actions: ruff + pytest against real pgvector | |

Boundaries: LinkedIn URLs are stored only, never scraped. No emails are sent; approvals create drafts. Seed data uses fictional companies.

## Run it

**Quick start (macOS, no API key needed):** with Docker Desktop running, double-click `start-offline.command`
(or run `./start-offline.command`). On first run it creates `.env` with a random `SECRET_KEY` and admin password, starts the stack,
seeds data, runs the smoke test and tests, then prints the email and password to sign in with.

Manual setup:

```bash
cp .env.example .env              # set SECRET_KEY, ADMIN_EMAIL, ADMIN_PASSWORD (OPENAI_API_KEY optional)
make up                           # docker compose: api, 2 workers, postgres+pgvector, redis
make seed                         # 15 fictional roles + 3 sample engineers, parsed by the workers
make smoke                        # end-to-end check; GITHUB=<username> make smoke to try a real profile
open http://localhost:8000        # sign in with ADMIN_EMAIL / ADMIN_PASSWORD
```

Then: **Engineers** → submit any GitHub username → **Find top 3 roles** → **Review queue** → approve or reject → **Intro drafts** → **Evals**.

```bash
make evals    # writes evals/report.md, shown on the Evals page
make logs     # structured JSON logs per job
```

- `LLM_PROVIDER=auto` uses OpenAI when `OPENAI_API_KEY` is set, Anthropic when `ANTHROPIC_API_KEY` is set, and otherwise an **offline mode** (deterministic rubric, $0) so the stack always runs.
- `sample-*` usernames load synthetic GitHub fixtures; any real username uses the live GitHub API.
- Optional deploy: `render.yaml` is a Render Blueprint (web, worker, Postgres 16, Redis).

<details><summary>Without Docker</summary>

```bash
pip install -r requirements-dev.txt
# Postgres 16 with pgvector and Redis running locally; set DATABASE_URL and REDIS_URL in .env
alembic upgrade head
uvicorn app.main:app --reload &
rq worker -u redis://localhost:6379/0 --with-scheduler default &
python seed/seed.py --engineers && python scripts/smoke_test.py
```
</details>

### Accounts and sign-in

- The first admin is created at startup from `ADMIN_EMAIL` / `ADMIN_PASSWORD` (only if that email has no account yet).
- More accounts, from the command line: `make user EMAIL=teammate@company.com` (prompts for a password), or
  `docker compose exec api python -m app.users {create,set-password,list,deactivate} ...`.
- Passwords are hashed with scrypt (salted, standard library). Sessions are signed with `SECRET_KEY`, HttpOnly,
  `SameSite=Lax`, 7 days by default, and `Secure` when `COOKIE_SECURE=true` (set on Render).
- 5 failed sign-ins for an email from one IP trigger a 15-minute cool-down (counted in Redis).
- Changing your password (Account page or `POST /auth/password`) signs out your other sessions.
- Every action in the audit log records the email of the person who did it.

### API

Sign in once with `POST /auth/login`; the session cookie authorizes every other route. Interactive docs at `/docs`.

```bash
curl -c jar -H 'content-type: application/json' -d '{"email":"you@company.com","password":"..."}' localhost:8000/auth/login
curl -b jar localhost:8000/roles
```

| Method | Route | |
|---|---|---|
| POST | `/auth/login` `{email, password}` | sets the session cookie |
| POST | `/auth/logout` | |
| GET | `/auth/me` | the signed-in user |
| POST | `/auth/password` `{current_password, new_password}` | |
| POST | `/engineers` `{github_username, linkedin_url?}` | 202, enqueues enrichment |
| GET | `/engineers/{id}` | profile card and status |
| POST | `/roles` | JSON JD or multipart PDF; 202, enqueues parsing |
| GET | `/roles` | |
| POST | `/engineers/{id}/match` | enqueues the matcher |
| GET | `/engineers/{id}/matches` | top 3 with scores and reasons |
| GET | `/review` | HTML review queue |
| POST | `/matches/{id}/approve` | creates the intro draft |
| POST | `/matches/{id}/reject` `{reason}` | |
| GET | `/healthz` | db, redis, LLM mode |

## Evals

`evals/golden_set.jsonl` holds 30 hand-labelled engineer-role pairs (6 synthetic engineer profiles x 5 seeded roles). `run_evals.py` runs the real retrieve → filter → judge pipeline:

| Metric (offline rubric, local embeddings) | Value |
|---|---|
| precision@3 (labelled roles in the top 3 that are good) | 0.92 |
| hit@3 (engineers with a good role in their top 3) | 1.00 |
| judge agreement with labels (score >= 60 = good) | 30/30 |
| mean latency per full match run | ~4 ms |
| cost per match run | $0 |

Caveat: the golden set is small and the offline rubric was built alongside it, so these numbers prove the harness works more than they prove the judge. The numbers that matter are the hosted-LLM judge on a larger set, and agreement with Cam's live decisions, which the report also tracks from `evals/feedback.jsonl`.

## Tests

```bash
pytest   # 37 tests: matcher ranking, must-have logic, hard filters, JSON schema validation,
         # OpenAI JSON mode + temperature fallback + retry, Claude retry, GitHub rate-limit backoff,
         # PDF upload, API happy paths, sign-in (hashing, sessions, redirects, throttling,
         # password change, open-redirect guard, bootstrap admin, users CLI)
```

LLM providers and GitHub are mocked; tests run against a real Postgres with pgvector.

## Repo layout

```
app/
  main.py  config.py  db.py  models.py  schemas.py  queue.py  users.py (accounts CLI)
  api/        auth.py engineers.py roles.py review.py ui.py deps.py
  workers/    enrich_engineer.py parse_role.py run_match.py
  services/   auth.py github.py llm.py embeddings.py matcher.py email_draft.py skills.py audit.py
  templates/  Jinja2 + HTMX pages
evals/        golden_set.jsonl run_evals.py report.md
seed/         roles/*.md (15 fictional roles) github_fixtures/ seed.py
scripts/      smoke_test.py (end-to-end check)
migrations/   Alembic
tests/
```

## What I'd build next

1. **Dedup**: one engineer across GitHub, LinkedIn and referrals.
2. **Roles and invites**: admin vs reviewer permissions, email invites and password reset links.
3. **Multi-tenant companies**: founders submit briefs and see only their own pipeline.
4. **Feedback-tuned ranking**: calibrate the judge and learn ranking weights from Cam's approve/reject labels.
5. **Slack alerts for Cam**: high-score matches land in Slack with approve/reject buttons.
6. **Rate limits at scale**: GitHub App tokens, per-source token buckets, caching unchanged repos.

## About me

Dhyan Patel, AI Engineer at MindSpark (K-12 learning platform), where I build LLM agents and LLM-as-judge evals in production. Before that, data engineering at Arizona State University. Python, Docker, Redis, PyTorch, RL. [github.com/Dhyan118](https://github.com/Dhyan118)
