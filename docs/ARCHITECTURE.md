# Cabana Agent Engine: architecture

How Cabana's agent workflow (engineer intake, company briefs, matching, Cam's review, warm intro) can run on a real platform without taking the human out of the loop.

![Architecture](architecture.png)

## The flow

```mermaid
flowchart LR
    E["Engineer<br/>GitHub username<br/>(LinkedIn URL stored only)"] --> API
    C["Company brief<br/>JD text or PDF spec"] --> API
    API["FastAPI service<br/>typed API + admin UI"] -->|enqueue| Q[("Redis queue<br/>RQ jobs, retries")]
    Q --> W1["Profile enricher<br/>GitHub API -> profile card"]
    Q --> W2["Role parser<br/>JD -> requirements"]
    Q --> W3["Matcher"]
    W1 --> DB[("Postgres + pgvector<br/>profiles, roles, embeddings,<br/>matches, audit log")]
    W2 --> DB
    DB --> W3
    W3 -->|"top 3 + score + 2-line reason"| R["Review queue<br/>(Cam)"]
    R -->|approve| D["Warm intro draft"]
    R -->|"approve / reject + reason"| L["Labels -> evals"]
    L -.->|"tunes judge and ranking"| W3
```

## Matching: retrieve, filter, judge

```mermaid
flowchart LR
    P["Engineer profile card<br/>+ embedding"] --> R1["1. Retrieve<br/>pgvector cosine, HNSW<br/>top 20 roles"]
    R1 --> R2["2. Filter<br/>hard conflicts: level, location<br/>(no LLM spend)"]
    R2 --> R3["3. Judge<br/>LLM-as-judge, temperature 0<br/>rubric: stack 40 / seniority 20 /<br/>domain 20 / repo evidence 20"]
    R3 --> R4["4. Keep top 3<br/>score 0-100, 2-line reason,<br/>red flags, tokens, latency, cost"]
```

- **Retrieve** keeps cost flat as the role count grows: only ~20 roles reach the judge, whatever the catalog size.
- **Filter** removes obvious mismatches before any LLM call (a staff engineer for a new-grad role, an on-site role for someone abroad).
- **Judge** reads the structured profile card and the structured requirements, not raw text, and must return JSON that validates (one retry on bad output). A missing must-have caps the score at 60. Every call logs prompt, response, tokens and latency.
- **Explain**: line 1 says why it fits with evidence from their repos; line 2 names the main gap or risk, which is what Cam probes on the call.

## Human in the loop

Nothing goes out automatically. Each proposed intro waits in Cam's queue:

- **Approve** writes a short, specific intro draft from Cam to the founder (two concrete things from the engineer's GitHub, under 120 words). It is a draft, not a send.
- **Reject** requires a reason.
- Both decisions are written to the audit log and appended to `evals/feedback.jsonl`, so Cam's judgment becomes the labelled data that measures and improves the matcher.

## Data model

| Table | Holds |
|---|---|
| engineers | GitHub username, LinkedIn URL (stored only), raw GitHub data, profile card (summary, languages, notable repos, seniority, domains), embedding, status |
| companies | name, stage (Seed to Series D), website |
| roles | title, raw JD, structured requirements (must-haves, nice-to-haves, stack, level, location, remote, comp), embedding, status |
| matches | engineer, role, vector score, judge score, reasons, red flags, judge model, tokens, latency, cost, status, reject reason |
| intro_drafts | subject and body per approved match |
| audit_log | who did what to which record, with a JSON payload |

HNSW indexes (cosine) on both embedding columns.

## Evals

`evals/run_evals.py` runs the real pipeline against a labelled golden set (30 engineer-role pairs) and reports:

- **precision@3**: share of the proposed top 3 that a human labelled good
- **judge agreement**: judge score >= 60 vs the human label
- **mean latency** per judge call and per match run
- **cost per match**
- agreement with Cam's live approve/reject labels

## Reliability and operations

- Jobs are idempotent per record and retried with backoff (5s, 15s, 60s). GitHub rate limits back off until the reset time.
- A failed job marks the record `failed` with the error and writes an audit entry; nothing fails silently.
- Structured JSON logs for every worker step and judge call; `/healthz` checks Postgres and Redis.
- The LLM and embedding providers sit behind interfaces: OpenAI or Claude for profile cards, JD parsing, judging and drafts, with a deterministic offline mode for CI and local runs. Embeddings switch between a local model and a hosted one with one env var.
- One admin token guards the API and UI. LinkedIn profiles are never scraped.

## Stack

| Layer | Choice | Why |
|---|---|---|
| API | FastAPI + Pydantic v2 | typed, async, OpenAPI docs for free |
| Database | Postgres 16 + pgvector | one store for records and vectors; transactions across both |
| Queue | Redis + RQ | simple, visible jobs and retries |
| LLM | OpenAI or Anthropic Claude (pluggable) | structured JSON output for parsing and judging, validated with Pydantic |
| Embeddings | pluggable (OpenAI, local, sentence-transformers) | swap without code changes |
| Migrations | Alembic | |
| Review UI | Jinja2 + HTMX in the same app | no separate frontend to run |
| Packaging | Docker Compose (api, worker x2, postgres, redis) | one-command start |
| CI | GitHub Actions: ruff + pytest against pgvector | |

## What comes next at Cabana's scale

1. **Dedup and identity**: merge the same engineer across GitHub, LinkedIn and referrals.
2. **Multi-tenant companies**: company users submit briefs and see only their own pipeline.
3. **Feedback-tuned ranking**: use Cam's approve/reject labels to calibrate the judge and learn ranking weights.
4. **Slack alerts for Cam**: new high-score matches land where he already works, with approve/reject buttons.
5. **Rate limits at scale**: per-source token buckets, GitHub App installation tokens, and caching of unchanged repos.
