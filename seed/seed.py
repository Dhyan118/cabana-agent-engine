"""Seed the 15 fictional startup roles through the API (so the role-parser worker runs).

Usage:
    python seed/seed.py                      # roles only
    python seed/seed.py --engineers          # also submit the sample-* demo engineers
    API_URL=https://... ADMIN_EMAIL=... ADMIN_PASSWORD=... python seed/seed.py
"""

import argparse
import os
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).parent
SAMPLE_ENGINEERS = ["sample-platform-eng", "sample-data-eng", "sample-ios-dev"]


def read_role(path: Path) -> dict:
    """Parse a role markdown file with a small `key: value` front-matter block."""
    text = path.read_text()
    _, front, body = text.split("---", 2)
    meta = dict(line.split(": ", 1) for line in front.strip().splitlines())
    return {"company": meta["company"], "stage": meta.get("stage"), "title": meta["title"], "jd": body.strip()}


def signed_in_client(api: str, timeout: int = 30) -> httpx.Client:
    """An HTTP client signed in as ADMIN_EMAIL / ADMIN_PASSWORD; the session cookie rides along on every call."""
    email, password = os.getenv("ADMIN_EMAIL", ""), os.getenv("ADMIN_PASSWORD", "")
    if not (email and password):
        sys.exit("Set ADMIN_EMAIL and ADMIN_PASSWORD (they are in .env; inside Docker they are already set).")
    client = httpx.Client(base_url=api, timeout=timeout)
    for _ in range(30):
        try:
            if client.get("/healthz").status_code == 200:
                break
        except httpx.HTTPError:
            pass
        time.sleep(1)
    else:
        sys.exit(f"API not reachable at {api}")
    r = client.post("/auth/login", json={"email": email, "password": password})
    if r.status_code != 200:
        sys.exit(f"Sign-in as {email} failed ({r.status_code}): {r.text}")
    return client


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--engineers", action="store_true", help="also submit sample engineers")
    args = parser.parse_args()

    api = os.getenv("API_URL", "http://localhost:8000").rstrip("/")
    client = signed_in_client(api)

    files = sorted((ROOT / "roles").glob("*.md"))
    for f in files:
        r = client.post("/roles", json=read_role(f))
        r.raise_for_status()
        print(f"role queued   {f.stem:42s} id={r.json()['id']}")

    if args.engineers:
        for user in SAMPLE_ENGINEERS:
            r = client.post("/engineers", json={"github_username": user})
            r.raise_for_status()
            print(f"engineer queued {user:40s} id={r.json()['id']}")

    print("waiting for workers to parse roles...")
    for _ in range(60):
        roles = client.get("/roles").json()
        parsed = sum(1 for x in roles if x["status"] == "parsed")
        if parsed >= len(files):
            break
        time.sleep(1)
    print(f"{parsed}/{len(roles)} roles parsed. Open {api}/ to continue.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
