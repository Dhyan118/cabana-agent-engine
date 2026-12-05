"""End-to-end smoke test against a running stack. Exits non-zero on the first failure.

    docker compose exec api python scripts/smoke_test.py
    docker compose exec api python scripts/smoke_test.py --github torvalds   # also try a real GitHub user

Checks: health -> sign-in (wrong password refused) -> roles seeded and parsed -> engineer enriched -> top 3 matches with
scores and 2-line reasons -> approve creates a short draft -> reject needs a reason ->
evals report written.
"""

import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from seed.seed import read_role, signed_in_client  # noqa: E402

PASS, FAIL = "\033[32mPASS\033[0m", "\033[31mFAIL\033[0m"


def check(ok: bool, label: str, detail: str = "") -> None:
    print(f"  {PASS if ok else FAIL}  {label}{(' · ' + detail) if detail else ''}")
    if not ok:
        sys.exit(1)


def wait_for(fn, timeout: int, every: float = 1.5):
    end = time.time() + timeout
    while time.time() < end:
        out = fn()
        if out:
            return out
        time.sleep(every)
    return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--github", help="also enrich and match a real GitHub username")
    args = ap.parse_args()

    api = os.getenv("API_URL", "http://localhost:8000").rstrip("/")
    anon = httpx.Client(base_url=api, timeout=60)

    print("1. Health")
    h = wait_for(lambda: anon.get("/healthz").json() if anon.get("/healthz").status_code == 200 else None, 60)
    check(bool(h) and h["db"] == "ok" and h["redis"] == "ok", "postgres and redis reachable", str(h))
    print(f"       llm: {h['mode']} · embeddings: {h['embeddings']}")
    check(anon.get("/roles").status_code == 401, "API refuses requests without a session")
    check(anon.get("/", follow_redirects=False).headers.get("location", "").startswith("/login"), "UI redirects to sign-in")
    bad = anon.post("/auth/login", json={"email": os.getenv("ADMIN_EMAIL", ""), "password": "not-the-password"})
    check(bad.status_code == 401, "wrong password refused")
    c = signed_in_client(api, timeout=60)
    me = c.get("/auth/me")
    check(me.status_code == 200, "signed in with email + password", me.json().get("email", ""))

    print("2. Roles")
    files = sorted((ROOT / "seed" / "roles").glob("*.md"))
    if len(c.get("/roles").json()) < len(files):
        for f in files:
            c.post("/roles", json=read_role(f)).raise_for_status()
    roles = wait_for(lambda: (r := c.get("/roles").json()) and all(x["status"] != "pending" for x in r) and r, 300)
    check(bool(roles), "role parser workers finished")
    parsed = [r for r in roles if r["status"] == "parsed"]
    check(len(parsed) >= len(files), f"{len(parsed)} roles parsed into structured requirements",
          ", ".join(f"{r['company']}:{r['status']}" for r in roles if r["status"] != "parsed"))

    users = ["sample-platform-eng"] + ([args.github] if args.github else [])
    for user in users:
        print(f"3. Engineer {user}")
        eid = c.post("/engineers", json={"github_username": user}).json()["id"]
        eng = wait_for(lambda eid=eid: (e := c.get(f"/engineers/{eid}").json())["status"] != "pending" and e, 180)
        check(bool(eng) and eng["status"] == "enriched", "enriched into a profile card", (eng or {}).get("error") or "")
        card = eng["profile_card"]
        print(f"       {card['seniority_estimate']} · {', '.join(card['skills'][:6])}")

        print("4. Match")
        before = c.get(f"/engineers/{eid}").json().get("last_matched_at")
        c.post(f"/engineers/{eid}/match").raise_for_status()
        done = wait_for(lambda eid=eid, before=before: c.get(f"/engineers/{eid}").json().get("last_matched_at") != before, 300, every=2)
        check(bool(done), "matcher job finished")
        matches = c.get(f"/engineers/{eid}/matches").json()
        proposed = [m for m in matches if m["status"] == "proposed"]
        check(len(proposed) >= 1, f"{len(proposed)} new proposals ({len(matches) - len(proposed)} earlier decisions kept)")
        for m in proposed[:3]:
            lines = m["reasons"].split("\n")
            check(0 <= m["judge_score"] <= 100 and len(lines) == 2,
                  f"{m['judge_score']:>3} {m['company']} · {m['role_title']}", lines[0][:90])

        print("5. Review gate")
        if proposed:
            r = c.post(f"/matches/{proposed[0]['id']}/approve")
            check(r.status_code == 200, "approve creates an intro draft")
            words = len(r.json()["draft"]["body"].split())
            check(words <= 130, f"draft is short ({words} words)", r.json()["draft"]["subject"])
        if len(proposed) > 1:
            check(c.post(f"/matches/{proposed[1]['id']}/reject", json={"reason": ""}).status_code == 422, "reject without reason refused")
            check(c.post(f"/matches/{proposed[1]['id']}/reject", json={"reason": "smoke test"}).status_code == 200, "reject with reason saved")

    print("6. Evals")
    out = subprocess.run([sys.executable, str(ROOT / "evals" / "run_evals.py")], capture_output=True, text=True, cwd=ROOT)
    check(out.returncode == 0, "evals ran and wrote evals/report.md", out.stderr.strip()[-200:])
    for line in out.stdout.splitlines():
        if line.startswith("| precision") or line.startswith("| judge agreement") or line.startswith("| cost"):
            print("      ", line)

    print(f"\nAll checks passed. Open {api} and sign in with ADMIN_EMAIL / ADMIN_PASSWORD from .env.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
