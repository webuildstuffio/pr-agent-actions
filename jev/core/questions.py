#!/usr/bin/env python3
"""The Jev job sheet and the state bundle it is asked over.

QUESTIONS, the per-PR build_questions(), the security subset,
and the byte-budgeted state builders for both calls.
Python 3 standard library only."""

from core.rules import (
    DEP_MANIFESTS,
    repo_specialties,
    test_gap,
)


QUESTIONS = {
    "security_related": {
        "type": "noul",
        "instructions": "The pull request (its text, linked issue, and changed files) is related to security: authentication, authorization, secrets, vulnerabilities, permissions, data protection, or attack surface. Documentation, skills, runbooks, or prose ABOUT security practices, configuration baselines, WAF or firewall settings, or review policy is not itself a security change unless it also changes executable code, workflow permissions, or live configuration.",
    },
    "security_category": {
        "type": "choice",
        "instructions": "Which security area does this pull request most concern? Pick none if it is not security-related.",
        "criteria": {
            "auth": "Login, sessions, tokens, permissions, access control",
            "secrets": "Keys, credentials, encryption, leaked secrets, vulnerabilities and exploits",
            "dependencies": "Dependency manifests, lockfiles, supply chain",
            "infra-CI": "CI workflows, deploys, hosting, webhooks, infrastructure. Writing or documenting CI policy is not the same as changing a workflow's permissions, tokens, secrets access, or trust boundary",
            "data-PII": "Databases, migrations, personal data, privacy",
            "payments": "Payments, billing, checkout, subscriptions",
            "none": "Not security-related",
        },
    },
    "blast_radius": {
        "type": "score",
        "instructions": "If this change is wrong or malicious, how bad is the blast radius?",
        "criteria": [
            "1 - Cosmetic or docs only; no runtime effect",
            "2 - Small contained change; one feature or page affected",
            "3 - Moderate; a subsystem, data flow, or many users affected",
            "4 - Large; core product behavior, stored data, or security posture affected",
            "5 - Severe; credentials, payments, production access, or fleet-wide systems affected",
        ],
    },
    "change_type": {
        "type": "choice",
        "instructions": "What kind of work is this pull request primarily?",
        "criteria": {
            "bug": "Fixes broken behavior, an error, a crash, or a regression",
            "feature": "Adds new functionality or capability",
            "refactor": "Restructures code without behavior change; cleanup, dedup, tech debt",
            "security": "Hardens security, fixes a vulnerability, changes auth or permissions",
            "ci": "CI, workflows, build, deploy, or developer tooling",
            "test": "Adds or fixes tests or coverage only",
            "docs": "Documentation, README, or copy only",
            "question": "Asks a question or needs a decision; no code change intended",
            "duplicate": "Duplicates another issue or pull request",
        },
    },
    "priority": {
        "type": "choice",
        "instructions": "How urgent is this work for the repository, given its title, description, and linked issue?",
        "criteria": {
            "P0": "Critical: production down, data loss, or a critical security hole; drop everything",
            "P1": "High: important bug, security, or CI work for this week",
            "P2": "Medium: normal queued work",
            "P3": "Low: real but not soon",
            "P4": "Backlog: someday or maybe, no commitment",
        },
    },
    "theme": {
        "type": "choice",
        "instructions": "Which work lane does this pull request belong to? Pick none if no lane clearly fits.",
        "criteria": {
            "seo": "Search or AI-search visibility, sitemap, indexing, meta, llms.txt",
            "traffic": "Traffic growth, distribution, referrals",
            "analytics": "Tracking, beacons, RUM, Search Console, measurement",
            "performance": "Speed, Core Web Vitals, bundle size, caching",
            "content": "Pages, copy, blog posts, landing content",
            "revenue": "Ads, affiliate, pricing, conversion, paying users",
            "ux": "User interface, design, accessibility, mobile experience",
            "data": "Data pipelines, sources, integrity, datasets",
            "infra": "Cloudflare, deploys, runners, domains, hosting",
            "cost": "Spend: CI runners, AI or API usage, subscriptions",
            "pwa": "PWA installability, manifest, service worker",
            "mcp": "MCP servers, tools, or protocol work",
            "none": "No clear work lane",
        },
    },
    "effort": {
        "type": "choice",
        "instructions": "How much work does the linked issue or pull request represent?",
        "criteria": {
            "effort:xs": "Under 2 hours",
            "effort:s": "About half a day",
            "effort:m": "About 1-2 days",
            "effort:l": "3 or more days",
            "effort:xl": "Epic-sized; should be split",
        },
    },
    "owner_decision": {
        "type": "noul",
        "instructions": "The repository owner personally must make a direction or judgment call (product, strategy, licensing, go or no-go) before this work can proceed.",
    },
    "owner_mustdo": {
        "type": "noul",
        "instructions": "The repository owner personally must perform an action only they can do: an account, console, dashboard, sign-in, API key, purchase, or manual verification step.",
    },
    "codex_worth": {
        "type": "score",
        "instructions": "How much would a premium, deep, paid code review add beyond a standard automated review for this change?",
        "criteria": [
            "0 - Nothing; trivial or mechanical change",
            "1 - Little; small, well-understood change",
            "2 - Some; normal change with a few risky spots",
            "3 - A lot; complex logic, wide impact, subtle failure modes",
            "4 - Essential; security-critical or safety-critical logic",
        ],
    },
    "secrets_in_text": {
        "type": "noul",
        "instructions": "The pull request or issue text itself contains pasted secrets, API keys, passwords, tokens, or personal data.",
    },
    "low_risk": {
        "type": "noul",
        "instructions": "This change is low risk to merge: it cannot break production behavior (docs, copy, tests, or trivially safe edits only).",
    },
    "breakage_risk": {
        "type": "score",
        "instructions": "How likely is this change to break existing behavior in production within a week of merging? Judge from the files touched, the kind of change, and the linked issue.",
        "criteria": [
            "0 - No behavior change: docs, tests, comments, formatting or chore only",
            "1 - Isolated behavior change in one place, easily reverted",
            "2 - Behavior change in shared or user-facing code paths",
            "3 - Touches data or migrations, concurrency, payments, auth-adjacent or cross-service behavior, or is hard for a reviewer to hold in their head",
            "4 - Several of those at once, or a change whose failure would be silent (no error surfaces when it goes wrong)",
        ],
    },
    "changes_behavior": {
        "type": "noul",
        "instructions": "Does this pull request change runtime behavior at all, as opposed to only docs, tests, comments, formatting or configuration with no behavioral effect?",
    },
    "perf_risk": {
        "type": "noul",
        "instructions": "This change could degrade speed or responsiveness: slower or heavier queries or data access, larger bundle or payload, hot-path or render-path work, missing pagination or caching, or more computation per request.",
    },
    "user_impact": {
        "type": "choice",
        "instructions": "How does this change affect the product's users?",
        "criteria": {
            "invisible": "No user can see or feel any difference: internal refactor, tests, CI, or developer-only docs",
            "visible": "Users can see a difference (interface, copy, layout, content) but behavior and contracts are unchanged",
            "behavior-changing": "Behavior that users or API consumers rely on changes: flows, defaults, outputs, data, or permissions",
        },
    },
}


def build_questions(bundle):
    """The job sheet for this run: the fixed QUESTIONS, plus the
    linked-issue readiness question when there is one, plus (when
    the live label list has specialties) a dynamic choice question
    whose criteria ARE those labels plus a none option."""
    questions = dict(QUESTIONS)
    # Test-coverage noul (v2.3.0): asked only in the middle case,
    # when both source and test files moved; the hard gap (source
    # moved, no tests) is a Layer 1 fact, not a question.
    gap = test_gap(bundle)
    if gap["behavior_files"] > 0 and gap["test_files"] > 0:
        questions["tests_cover_change"] = {
            "type": "noul",
            "instructions": "Do the test changes in this pull request plausibly exercise the behavior this pull request changes, judging from the test file names, the changed source files, and the pull request description?",
        }
    if bundle.get("issue"):
        questions["issue_ready"] = {
            "type": "noul",
            "instructions": "The linked issue is specified well enough for someone to act on without guessing: it states the problem or goal, the expected behavior or acceptance criteria, and enough context, scope, or reproduction detail.",
        }
    catalog = repo_specialties(bundle.get("repo_labels"))
    if catalog:
        criteria = {
            name: (desc or "Repo-specific label")
            for name, desc in sorted(catalog.items())
        }
        criteria["none"] = "No repo specialty label fits this change"
        questions["specialty_labels"] = {
            "type": "choice",
            "instructions": (
                "Which of this repository's specialty "
                "labels best fit this pull request? Pick "
                "from the listed labels only; pick none "
                "if no specialty label clearly applies."
            ),
            "criteria": criteria,
        }
    return questions


SECURITY_QUESTION_KEYS = (
    "security_related",
    "security_category",
    "blast_radius",
    "secrets_in_text",
)


def security_questions(bundle):
    """The security-only job sheet for the dedicated call: the same
    question definitions as the main sheet (hard negatives
    included), restricted to the security keys."""
    sheet = build_questions(bundle)
    return {k: sheet[k] for k in SECURITY_QUESTION_KEYS if k in sheet}


# State assembly: the bundle the questions are asked over.
# Formerly a separate module; it exists only to feed the
# job sheet above.


STATE_BUDGET = 27000  # bytes; Jev long-context mode starts ~32k


def trunc_bytes(text, limit):
    """Truncate a string to at most `limit` UTF-8 bytes, safely."""
    if text is None:
        return ""
    raw = text.encode("utf-8", "ignore")
    if len(raw) <= limit:
        return text
    marker = "\n[truncated]"
    keep = max(0, limit - len(marker.encode("utf-8")))
    return raw[:keep].decode("utf-8", "ignore") + marker


def build_state(bundle, l1):
    """Assemble the Jev `state` text, capped under the long-context
    threshold (~32k bytes). Bodies are trimmed first."""
    issue = bundle["issue"] or {}
    parts = []
    parts.append(f"Repository: {bundle['repo']} (fleet tier: {bundle['tier']})")
    parts.append(
        f"Pull request #{bundle['pr_number']} by {bundle['pr_author']}: {bundle['pr_title']}"
    )
    parts.append(
        "PR description:\n" + trunc_bytes(bundle["pr_body"] or "(empty)", 6000)
    )
    if issue:
        parts.append(f"Linked issue #{issue['number']}: {issue['title']}")
        parts.append(
            "Issue description:\n" + trunc_bytes(issue["body"] or "(empty)", 6000)
        )
    lines = [
        f"{f['path']} (+{f['additions']} -{f['deletions']})" for f in bundle["files"]
    ]
    files_text = "\n".join(lines) if lines else "(none)"
    if bundle.get("files_truncated"):
        files_text += "\n(note: file list hit the API cap; may be incomplete)"
    parts.append("Changed files:\n" + trunc_bytes(files_text, 6000))
    evidence = l1.get("evidence") or {}
    if evidence:
        lines = [
            f"- {cat}: {', '.join(paths)}" for cat, paths in sorted(evidence.items())
        ]
        parts.append(
            "Deterministic evidence (facts only: these changed-file "
            "paths matched deterministic path categories (security, "
            "data, infra, dependencies); they are not conclusions, "
            "whether the change is actually security-related is "
            "for the questions to judge):\n" + "\n".join(lines)
        )
    else:
        parts.append(
            "Deterministic evidence: no changed file matched a "
            "security-relevant path category."
        )
    if bundle["readme"]:
        parts.append(
            "Repository README excerpt:\n" + trunc_bytes(bundle["readme"], 2500)
        )
    if bundle["agents"]:
        parts.append(
            "Repository AGENTS.md excerpt:\n" + trunc_bytes(bundle["agents"], 2500)
        )
    catalog = repo_specialties(bundle.get("repo_labels"))
    if catalog:
        # The FULL specialty list from the repo's live labels (the
        # only specialty labels Jev may pick). Descriptions are
        # dropped first if the section would crowd out the budget.
        head = (
            "Repository specialty labels (repo-specific; the only "
            "non-generic labels that exist in this repo):\n"
        )
        section = head + "\n".join(
            f"- {n}: {d}" if d else f"- {n}" for n, d in sorted(catalog.items())
        )
        if len(section.encode("utf-8")) > 5000:
            section = head + "\n".join(sorted(catalog))
        parts.append(trunc_bytes(section, 5000))
    return trunc_bytes("\n\n".join(parts), STATE_BUDGET)


SNIPPET_TOTAL_BUDGET = 8000  # bytes of patch text, security call
SNIPPET_PER_FILE = 2000  # bytes per file


def _security_relevant(path, l1):
    """A file whose patch belongs in the security call's state:
    a workflow file, a dependency manifest, or any file with a
    Layer 1 category hit."""
    comps = [c for c in path.lower().split("/") if c]
    if comps[:2] == [".github", "workflows"]:
        return True
    if comps and comps[-1] in DEP_MANIFESTS:
        return True
    evidence = (l1 or {}).get("evidence") or {}
    return any(path in paths for paths in evidence.values())


def build_security_state(bundle, l1):
    """State for the dedicated security call: the main state
    trimmed so the total stays under STATE_BUDGET, plus a patch
    snippet section (security-relevant files only, deletions
    included, capped per file and in total)."""
    base = build_state(bundle, l1)
    room = STATE_BUDGET - SNIPPET_TOTAL_BUDGET - 200
    base = trunc_bytes(base, room)
    snippets = []
    used = 0
    for f in bundle.get("files") or []:
        patch = f.get("patch")
        if not patch or not _security_relevant(f["path"], l1):
            continue
        if used >= SNIPPET_TOTAL_BUDGET:
            break
        cap = min(SNIPPET_PER_FILE, SNIPPET_TOTAL_BUDGET - used)
        text = trunc_bytes(patch, cap)
        block = f"--- {f['path']}\n{text}"
        snippets.append(block)
        # Count the header line too: `used` must bound the whole
        # snippet section, not just patch bytes (Qodo, PR 64).
        used += len(block.encode("utf-8")) + 1
    if not snippets:
        return base
    return trunc_bytes(
        base
        + (
            "\n\nPatch snippets for security-relevant files "
            "(unified diff excerpts; judge what the change "
            "actually does, not just the path):\n" + "\n".join(snippets)
        ),
        STATE_BUDGET,
    )
