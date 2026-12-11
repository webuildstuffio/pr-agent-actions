#!/usr/bin/env python3
"""Fetch stage: build the PR bundle every later stage reads.

One GitHub pass: the PR, its files, the linked issue, the repo
tier and label list, and the README and AGENTS excerpts from
the local checkout. No decisions happen here.
Python 3 standard library only."""

import os
import re
import sys

from core.rules import (
    TIERS,
)

from transport.api import (
    GhError,
)


def warn(msg):
    print(f"::warning::jev-tag: {msg}", file=sys.stderr)


def parse_linked_issue(body):
    """First Closes/Fixes/Resolves #N, else first Refs #N, else None."""
    if not body:
        return None
    m = re.search(
        r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\b\s*:?\s*#(\d+)",
        body,
        re.IGNORECASE,
    )
    if m:
        return int(m.group(1))
    m = re.search(r"\brefs?\b\s*:?\s*#(\d+)", body, re.IGNORECASE)
    return int(m.group(1)) if m else None


def fetch_bundle(gh, repo, pr_number, workdir):
    """Collect everything the decision needs. Raises GhError on failure."""
    pr = gh.call("GET", f"/repos/{repo}/pulls/{pr_number}")
    files = gh.get_all(f"/repos/{repo}/pulls/{pr_number}/files")
    bundle = {
        "repo": repo,
        "pr_number": pr_number,
        # The files API caps at 3,000 entries; a full-cap result may
        # be incomplete, which the decision record must say out loud.
        "files_truncated": len(files) >= 3000,
        "pr_title": pr.get("title") or "",
        "pr_created_at": pr.get("created_at") or "",
        "pr_body": pr.get("body") or "",
        "pr_author": (pr.get("user") or {}).get("login") or "",
        "pr_labels": [lab["name"] for lab in pr.get("labels") or []],
        "files": [
            {
                "path": f.get("filename") or "",
                "additions": f.get("additions") or 0,
                "deletions": f.get("deletions") or 0,
                "patch": f.get("patch") or "",
            }
            for f in files
        ],
        "issue": None,
        "tier": "casual",
        "readme": "",
        "agents": "",
    }
    issue_no = parse_linked_issue(bundle["pr_body"])
    if not issue_no:
        # Fleet convention also puts the Refs reference in the title
        # (repo-review #488 carried it only there and its linked
        # issue silently got no labels).
        issue_no = parse_linked_issue(bundle["pr_title"])
    if issue_no and issue_no != pr_number:
        issue = gh.call("GET", f"/repos/{repo}/issues/{issue_no}", ok_missing=True)
        if issue and "pull_request" not in issue:
            bundle["issue"] = {
                "number": issue_no,
                "title": issue.get("title") or "",
                "body": issue.get("body") or "",
                "labels": [lab["name"] for lab in issue.get("labels") or []],
            }
    props = gh.call("GET", f"/repos/{repo}/properties/values", ok_missing=True)
    if isinstance(props, list):
        for prop in props:
            if prop.get("property_name") == "rr-tier":
                val = prop.get("value")
                if isinstance(val, list):
                    val = val[0] if val else None
                if isinstance(val, str) and val.lower() in TIERS:
                    bundle["tier"] = val.lower()
    for key, name in (("readme", "README.md"), ("agents", "AGENTS.md")):
        path = os.path.join(workdir, name)
        try:
            with open(path, encoding="utf-8", errors="ignore") as fh:
                bundle[key] = fh.read()
        except OSError:
            bundle[key] = ""
    # The repo's live label list, fetched ONCE per run: it feeds the
    # Jev prompt (specialty picks may only come from it), decide()'s
    # specialty intersection, and the apply-side label guard. A failed
    # fetch is fail-open: repo_labels stays None and every consumer
    # falls back to the generic v4.2 set with no guard filtering.
    bundle["repo_labels"] = None
    try:
        raw_labels = gh.get_all(f"/repos/{repo}/labels")
        bundle["repo_labels"] = [
            {"name": lab.get("name") or "", "description": lab.get("description") or ""}
            for lab in raw_labels
            if lab.get("name")
        ]
    except GhError as exc:
        warn(f"label list fetch failed (fail-open): {exc}")
    return bundle
