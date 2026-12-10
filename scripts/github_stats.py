#!/usr/bin/env python3
"""The live figures on the profile card, from the GitHub GraphQL API.

    GITHUB_TOKEN=... python scripts/github_stats.py [login]

repos          public repositories the account owns, forks left out
commits        commit contributions, summed over every year the account has contributed
pull_requests  pull requests opened, summed the same way

Only public data is read, so the workflow's own GITHUB_TOKEN is enough. Standard library only.
"""
from __future__ import annotations

import json
import os
import sys
import urllib.request
from datetime import datetime, timezone

API = "https://api.github.com/graphql"
LOGIN = "Kushal-Sachdeva78"


def graphql(query: str, variables: dict, token: str) -> dict:
    body = json.dumps({"query": query, "variables": variables}).encode()
    req = urllib.request.Request(API, data=body, method="POST", headers={
        "Authorization": f"bearer {token}",
        "Content-Type": "application/json",
        "User-Agent": "profile-card",
    })
    with urllib.request.urlopen(req, timeout=60) as resp:
        out = json.load(resp)
    if out.get("errors"):
        raise RuntimeError(json.dumps(out["errors"], indent=2))
    return out["data"]


def fetch(login: str, token: str, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    user = graphql("""
        query($login: String!) {
          user(login: $login) {
            repositories(ownerAffiliations: OWNER, privacy: PUBLIC, isFork: false) { totalCount }
            contributionsCollection { contributionYears }
          }
        }""", {"login": login}, token)["user"]

    # A contributions window may span at most one year, so ask for each year separately.
    windows = []
    for year in sorted(user["contributionsCollection"]["contributionYears"]):
        start = datetime(year, 1, 1, tzinfo=timezone.utc)
        end = min(datetime(year, 12, 31, 23, 59, 59, tzinfo=timezone.utc), now)
        windows.append(f'y{year}: contributionsCollection(from: "{start:%Y-%m-%dT%H:%M:%SZ}", '
                       f'to: "{end:%Y-%m-%dT%H:%M:%SZ}") '
                       "{ totalCommitContributions totalPullRequestContributions }")
    commits = pull_requests = 0
    if windows:
        years = graphql("query($login: String!) { user(login: $login) { %s } }" % " ".join(windows),
                        {"login": login}, token)["user"]
        commits = sum(y["totalCommitContributions"] for y in years.values())
        pull_requests = sum(y["totalPullRequestContributions"] for y in years.values())
    return {"repos": user["repositories"]["totalCount"], "commits": commits, "pull_requests": pull_requests}


def token_from_env() -> str:
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if not token:
        raise SystemExit("set GITHUB_TOKEN (in a workflow: secrets.GITHUB_TOKEN; locally: gh auth token)")
    return token


if __name__ == "__main__":
    print(json.dumps(fetch(sys.argv[1] if len(sys.argv) > 1 else LOGIN, token_from_env()), indent=2))
