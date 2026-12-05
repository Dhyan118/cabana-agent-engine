"""Evaluate match quality against the labelled golden set (and Cam's live feedback).

Prints and writes evals/report.md with:
- precision@3: of the top-3 roles the full pipeline proposes, the share labelled good (labelled roles only)
- hit@3: share of engineers whose best labelled-good role shows up in their top 3
- judge agreement: judge score >= threshold vs the human label, over all 30 pairs
- mean latency per judge call and per full match run
- cost per match (judge tokens x price; $0 in offline mode)

Requires seeded, parsed roles: run `python seed/seed.py` first.
"""

import json
import statistics
import sys
import time
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.models import Role  # noqa: E402
from app.services.embeddings import get_embedder, profile_text  # noqa: E402
from app.services.llm import get_llm  # noqa: E402
from app.services.matcher import rank  # noqa: E402

THRESHOLD = 60
HERE = Path(__file__).parent


def load_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()] if path.exists() else []


def main() -> int:
    s = get_settings()
    llm, embedder = get_llm(), get_embedder()
    golden = load_jsonl(HERE / "golden_set.jsonl")
    db = SessionLocal()
    roles = {r.slug: r for r in db.scalars(select(Role).where(Role.status == "parsed"))}
    missing = {g["role_slug"] for g in golden} - roles.keys()
    if missing:
        print(f"Missing parsed roles: {sorted(missing)}. Run `python seed/seed.py` first.")
        return 1

    # ---- judge agreement over every labelled pair
    rows, judge_ms, judge_cost = [], [], []
    for g in golden:
        role = roles[g["role_slug"]]
        j, meta = llm.judge(g["profile_card"], role.title, role.requirements)
        pred = "good" if j.score >= THRESHOLD else "bad"
        rows.append({**g, "score": j.score, "pred": pred, "agree": pred == g["label"]})
        judge_ms.append(meta.latency_ms)
        judge_cost.append(meta.cost_usd)
    agreement = sum(r["agree"] for r in rows) / len(rows)
    tp = sum(r["pred"] == "good" and r["label"] == "good" for r in rows)
    fp = sum(r["pred"] == "good" and r["label"] == "bad" for r in rows)
    fn = sum(r["pred"] == "bad" and r["label"] == "good" for r in rows)
    tn = len(rows) - tp - fp - fn

    # ---- full pipeline (retrieve -> filter -> judge) per engineer: precision@3 and hit@3
    labels: dict[str, dict[str, str]] = defaultdict(dict)
    cards: dict[str, dict] = {}
    for g in golden:
        labels[g["engineer"]][g["role_slug"]] = g["label"]
        cards[g["engineer"]] = g["profile_card"]
    per_eng, run_ms, run_cost = [], [], []
    for eid, card in cards.items():
        t0 = time.perf_counter()
        top, trace = rank(db, card, embedder.embed(profile_text(card)), llm)
        run_ms.append((time.perf_counter() - t0) * 1000)
        run_cost.append(trace["cost_usd"])
        slugs = [c.role.slug for c in top]
        labelled = [x for x in slugs if x in labels[eid]]
        good = [x for x in labelled if labels[eid][x] == "good"]
        per_eng.append({
            "engineer": eid, "top3": slugs, "precision": (len(good) / len(labelled)) if labelled else None,
            "hit": any(labels[eid].get(x) == "good" for x in slugs),
        })
    precs = [p["precision"] for p in per_eng if p["precision"] is not None]
    precision_at_3 = statistics.mean(precs) if precs else 0.0
    hit_at_3 = sum(p["hit"] for p in per_eng) / len(per_eng)

    # ---- live labels from the review queue
    feedback = load_jsonl(Path(s.feedback_path))
    fb_agree = None
    if feedback:
        fb_agree = sum(("good" if f["judge_score"] >= THRESHOLD else "bad") == f["label"] for f in feedback) / len(feedback)
    db.close()

    mode = "offline rubric (no API key)" if s.offline else s.llm_label
    lines = [
        "# Match quality report",
        "",
        f"Generated {datetime.now(UTC):%Y-%m-%d %H:%M UTC} · judge: {mode} · embeddings: {s.embedding_provider}",
        f"Golden set: {len(golden)} labelled engineer-role pairs, {len(cards)} engineers, {len(roles)} roles",
        "",
        "| Metric | Value |",
        "|---|---|",
        f"| precision@3 (labelled roles in top 3 that are good) | {precision_at_3:.2f} |",
        f"| hit@3 (engineers with a good role in top 3) | {hit_at_3:.2f} |",
        f"| judge agreement with labels (score >= {THRESHOLD} = good) | {agreement:.2f} ({sum(r['agree'] for r in rows)}/{len(rows)}) |",
        f"| judge confusion (TP / FP / FN / TN) | {tp} / {fp} / {fn} / {tn} |",
        f"| mean latency per judge call | {statistics.mean(judge_ms):.0f} ms |",
        f"| mean latency per full match run | {statistics.mean(run_ms):.0f} ms |",
        f"| cost per match run | ${statistics.mean(run_cost):.4f} |",
        f"| live review labels (feedback.jsonl) | {len(feedback)}" + (f", judge agreement {fb_agree:.2f}" if fb_agree is not None else "") + " |",
        "",
        "## Top 3 per engineer",
        "",
    ]
    for p in per_eng:
        marks = [f"{x} ({labels[p['engineer']].get(x, 'unlabelled')})" for x in p["top3"]]
        lines.append(f"- **{p['engineer']}**: " + ", ".join(marks))
    disagreements = [r for r in rows if not r["agree"]]
    lines += ["", "## Judge disagreements", ""]
    lines += [f"- {r['engineer']} x {r['role_slug']}: label {r['label']}, score {r['score']}" for r in disagreements] or ["- none"]

    report = "\n".join(lines) + "\n"
    out = Path(s.eval_report_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(report)
    print(report)
    return 0


if __name__ == "__main__":
    sys.exit(main())
