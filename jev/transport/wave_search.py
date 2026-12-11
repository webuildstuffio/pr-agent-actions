#!/usr/bin/env python3
"""Wave dedupe: org search for an earlier same-wave PR.

If that PR already posted a Codex escalation, this one does
not post again. Also identifies trigger deliveries and their
authors.
Python 3 standard library only."""

import urllib.parse
from datetime import datetime, timedelta

from core.decide import pick_wave_leader
from output.sticky import find_marker, standalone_delivered

from transport.api import GhError


def find_wave_leader(gh, bundle, mention_login=None):
    """Production adapter for pick_wave_leader (v2.3.0, G8):
    org-wide title search for same-title PRs, then per-candidate
    file-set and marker checks. The caller passes the widest
    credential it has (the mention PAT client when wired, else
    the workflow token): a repo-scoped GITHUB_TOKEN cannot read
    other repos, so cross-repo discovery only reaches as far as
    that credential does, and unreadable candidates are skipped
    individually (one bad candidate never aborts the search).
    Fail-open: any API failure reads as no leader, so the post
    proceeds as before."""
    repo = bundle["repo"]
    org = repo.split("/", 1)[0]
    title = bundle.get("pr_title") or ""
    if not title or not bundle.get("pr_created_at"):
        return None
    try:
        self_time = datetime.fromisoformat(
            bundle["pr_created_at"].replace("Z", "+00:00")
        )
    except ValueError:
        return None
    since = (self_time - timedelta(hours=24)).date().isoformat()
    q = urllib.parse.quote(
        f'"{title}" in:title type:pr org:{org} created:>={since}', safe=""
    )
    resp = gh.call("GET", f"/search/issues?q={q}")
    items = (resp or {}).get("items") or []
    # Window-filter BEFORE the cap: a recurring title can have
    # many historical matches, and taking the oldest 10 first
    # would crowd out the current wave's sibling entirely.
    cutoff = self_time - timedelta(hours=24)
    fresh = []
    for item in items:
        try:
            t = datetime.fromisoformat(
                (item.get("created_at") or "").replace("Z", "+00:00")
            )
        except ValueError:
            continue
        if t >= cutoff:
            fresh.append(item)
    items = sorted(fresh, key=lambda i: i.get("created_at") or "")[:10]
    paths = [f["path"] for f in bundle.get("files") or []]
    candidates = []
    for item in items:
        rurl = item.get("repository_url") or ""
        crepo = rurl.split("/repos/", 1)[-1] if "/repos/" in rurl else ""
        number = item.get("number")
        if not crepo or not number or (crepo == repo and number == bundle["pr_number"]):
            continue
        try:
            files = gh.get_all(f"/repos/{crepo}/pulls/{number}/files")
            comments = gh.get_all(f"/repos/{crepo}/issues/{number}/comments")
        except GhError:
            continue
        _, st = find_marker(comments, [mention_login] if mention_login else ())
        candidates.append(
            {
                "repo": crepo,
                "number": number,
                "title": item.get("title") or "",
                "paths": [f.get("filename") or "" for f in files],
                "created_at": item.get("created_at") or "",
                "posted": standalone_delivered(comments, st),
            }
        )
    return pick_wave_leader(
        candidates, (repo, bundle["pr_number"]), title, paths, bundle["pr_created_at"]
    )
