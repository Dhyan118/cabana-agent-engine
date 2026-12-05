"""GitHub REST client: profile, top repos, languages and truncated READMEs."""

import base64
import json
import logging
import time
from pathlib import Path

import httpx

from app.config import get_settings

log = logging.getLogger(__name__)
API = "https://api.github.com"
README_CHARS = 1500


class GitHubNotFound(Exception):
    """The username does not exist."""


class GitHubClient:
    def __init__(self, token: str | None = None, transport: httpx.BaseTransport | None = None) -> None:
        headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        self.http = httpx.Client(base_url=API, headers=headers, timeout=20, transport=transport)

    def _get(self, path: str, params: dict | None = None, retries: int = 3) -> httpx.Response:
        """GET with exponential backoff on rate limits (403/429 with remaining=0) and 5xx."""
        delay = 2.0
        for attempt in range(retries + 1):
            r = self.http.get(path, params=params)
            limited = r.status_code in (403, 429) and r.headers.get("x-ratelimit-remaining") == "0"
            if (limited or r.status_code >= 500) and attempt < retries:
                reset = r.headers.get("x-ratelimit-reset")
                wait = min(max(int(reset) - time.time(), delay), 60) if (limited and reset) else delay
                log.warning(json.dumps({"event": "github_backoff", "path": path, "status": r.status_code, "wait_s": round(wait, 1)}))
                time.sleep(wait)
                delay *= 2
                continue
            return r
        return r

    def fetch_profile(self, username: str) -> dict:
        """Collect the raw data the enricher needs; raises GitHubNotFound or httpx errors."""
        u = self._get(f"/users/{username}")
        if u.status_code == 404:
            raise GitHubNotFound(username)
        u.raise_for_status()
        user = u.json()

        r = self._get(f"/users/{username}/repos", params={"per_page": 100, "sort": "pushed"})
        r.raise_for_status()
        repos = [x for x in r.json() if not x.get("fork")]
        repos.sort(key=lambda x: (x.get("stargazers_count", 0), x.get("pushed_at") or ""), reverse=True)
        top = repos[:10]

        out_repos = []
        for repo in top:
            name = repo["name"]
            langs = self._get(f"/repos/{username}/{name}/languages")
            readme = self._get(f"/repos/{username}/{name}/readme")
            text = ""
            if readme.status_code == 200:
                text = base64.b64decode(readme.json().get("content", "")).decode("utf-8", "ignore")[:README_CHARS]
            out_repos.append(
                {
                    "name": name,
                    "description": repo.get("description"),
                    "stars": repo.get("stargazers_count", 0),
                    "topics": repo.get("topics", []),
                    "pushed_at": repo.get("pushed_at"),
                    "languages": langs.json() if langs.status_code == 200 else {},
                    "readme": text,
                }
            )
        return {
            "login": user.get("login"),
            "name": user.get("name"),
            "bio": user.get("bio"),
            "location": user.get("location"),
            "company": user.get("company"),
            "followers": user.get("followers", 0),
            "public_repos": user.get("public_repos", 0),
            "created_at": user.get("created_at"),
            "repos": out_repos,
            "source": "github_api",
        }


def load_fixture(username: str) -> dict | None:
    path = Path(get_settings().github_fixtures_dir) / f"{username.lower()}.json"
    if path.exists():
        data = json.loads(path.read_text())
        data["source"] = "fixture"
        return data
    return None


def fetch_github(username: str, client: GitHubClient | None = None) -> dict:
    """Live API first; fall back to a local fixture when the network or API is unavailable."""
    if username.lower().startswith("sample-"):
        fixture = load_fixture(username)  # synthetic demo profiles never hit the API
        if fixture:
            return fixture
    client = client or GitHubClient(get_settings().github_token)
    try:
        return client.fetch_profile(username)
    except GitHubNotFound:
        fixture = load_fixture(username)
        if fixture:
            return fixture
        raise
    except httpx.HTTPError as exc:
        fixture = load_fixture(username)
        if fixture:
            log.warning(json.dumps({"event": "github_fallback_fixture", "user": username, "error": str(exc)[:200]}))
            return fixture
        raise
