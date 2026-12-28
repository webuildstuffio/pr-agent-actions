#!/usr/bin/env python3
"""Main behaviour suite (no network, no keys): thresholds,
labels, escalation, sticky. Run: python3 jev/tests/test_behaviour.py,
exits non-zero on any FAIL.
"""

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.decide import (
    VERSION,
    clamp_priority,
    decide,
    plan_labels,
)
from core.questions import (
    QUESTIONS,
    STATE_BUDGET,
    build_questions,
    build_security_state,
    build_state,
    security_questions,
)
from core.rules import (
    docs_only,
    layer1,
    repo_specialties,
)
from output.apply import apply_decision
from output.sticky import (
    claude_escalation_comment,
    codex_section,
    find_marker,
    marker_body,
    match_user_facing_label,
    routing_line,
)
from transport.api import (
    Gh,
    GhError,
    JevError,
    call_jev,
    classify_jev_error,
)
from transport.fetch import parse_linked_issue

from tests.scaffolding import (
    Checker,
    FakeGh,
    FakeGh2,
    RecGh,
    base_answers,
    base_bundle,
    make_crit,
    make_plain,
    marker_comment,
)


def self_test():
    _c = Checker()
    check = _c.check

    check("linked Closes", parse_linked_issue("Fixes #12\nRefs #34") == 12)
    check("linked Refs", parse_linked_issue("Refs #34") == 34)
    check("linked none", parse_linked_issue("nothing here") is None)
    b = {
        "files": [
            {"path": ".github/workflows/ci.yml", "additions": 1, "deletions": 0},
            {"path": "src/auth/login.ts", "additions": 1, "deletions": 0},
            {"path": "package.json", "additions": 1, "deletions": 0},
            {"path": "README.md", "additions": 1, "deletions": 0},
        ],
        "pr_title": "x",
        "pr_body": "",
        "issue": None,
    }
    l1 = layer1(b)
    check("layer1 any", l1["any"])
    check("layer1 cats", {"infra-CI", "auth", "dependencies"} <= set(l1["categories"]))
    b3 = {
        "files": [{"path": "src/lib/access.js", "additions": 5, "deletions": 1}],
        "pr_title": "t",
        "pr_body": "",
        "issue": None,
    }
    check("layer1 access.js auth", "auth" in layer1(b3)["categories"])
    b2 = {
        "files": [{"path": "docs/x.md", "additions": 1, "deletions": 0}],
        "pr_title": "docs",
        "pr_body": "",
        "issue": None,
    }
    check("layer1 clean", not layer1(b2)["any"])
    crit = make_crit()
    plain = make_plain()
    check("clamp casual P0->P2", clamp_priority(0, "casual", plain, "low") == 2)
    check(
        "clamp flagship crit P0 stays", clamp_priority(0, "flagship", crit, "high") == 0
    )
    check("clamp casual crit P0->P1", clamp_priority(0, "casual", crit, "high") == 1)
    adds = plan_labels(
        ["P0", "type:ci", "type:bug", "seo"], ["P1", "type:feature"], {"type:bug"}
    )
    check("plan no 2nd priority", "P0" not in adds)
    check("plan veto respected", "type:bug" not in adds)
    check("plan adds ci+seo", "type:ci" in adds and "seo" in adds)
    fake = {
        "answers": {
            "security_related": {"type": "noul", "noul": 0.9},
            "security_category": {
                "type": "choice",
                "choice": "auth",
                "probabilities": {"auth": 0.9},
            },
            "blast_radius": {"type": "score", "score": 3.4},
            "change_type": {
                "type": "choice",
                "choice": "bug",
                "probabilities": {"bug": 0.8},
            },
            "priority": {
                "type": "choice",
                "choice": "P2",
                "probabilities": {"P2": 0.7},
            },
            "theme": {
                "type": "choice",
                "choice": "infra",
                "probabilities": {"infra": 0.5, "cost": 0.35},
            },
            "effort": {
                "type": "choice",
                "choice": "effort:s",
                "probabilities": {"effort:s": 0.8},
            },
            "owner_decision": {"type": "noul", "noul": 0.2},
            "owner_mustdo": {"type": "noul", "noul": 0.95},
            "codex_worth": {"type": "score", "score": 2.0},
            "secrets_in_text": {"type": "noul", "noul": 0.01},
            "low_risk": {"type": "noul", "noul": 0.1},
        },
        "usage": {"input_tokens": 100, "cost": 0.001},
        "model": "typesafe/jev-1.14-test",
    }
    bundle = {
        "repo": "webuildstuffio/x",
        "pr_number": 1,
        "pr_title": "t",
        "pr_body": "",
        "pr_author": "a",
        "pr_labels": [],
        "files": [],
        "issue": None,
        "tier": "flagship",
        "readme": "",
        "agents": "",
    }
    d = decide(bundle, plain, fake)
    check("decide band high", d["security_band"] == "high")
    sec_bundle = dict(bundle, pr_labels=["type:security"])
    d2 = decide(sec_bundle, plain, None)
    check(
        "human security floor",
        d2["security_band"] == "high"
        and d2["codex_post"] is False
        and d2["human_security_label"] is True,
    )
    fix488 = {
        "files": [
            {
                "path": "src/components/design-tokens.css",
                "additions": 40,
                "deletions": 10,
            },
            {"path": "docs/design/tokens.md", "additions": 12, "deletions": 2},
        ],
        "pr_title": "Token usage sweep (Refs #488)",
        "issue": None,
        "pr_body": (
            "Replace hardcoded colour values with design "
            "tokens; the token budget is unchanged."
        ),
    }
    l1_488 = layer1(fix488)
    check("488 design tokens no layer1 hit", not l1_488["any"])
    check(
        "layer1 evidence by category",
        l1_488["evidence"] == {}
        and layer1(b)["evidence"].get("auth") == ["src/auth/login.ts"],
    )
    check(
        "layer1 .env is critical secrets",
        layer1(
            {
                "files": [{"path": ".env.production", "additions": 1, "deletions": 0}],
                "pr_title": "t",
                "pr_body": "",
                "issue": None,
            }
        )["critical"]
        is True,
    )
    check(
        "layer1 access.js stem word matches",
        "auth"
        in layer1(
            {
                "files": [
                    {"path": "src/lib/access.js", "additions": 5, "deletions": 1}
                ],
                "pr_title": "t",
                "pr_body": "",
                "issue": None,
            }
        )["categories"],
    )
    check(
        "layer1 no substring hits",
        not layer1(
            {
                "files": [{"path": "src/tokenizer.ts", "additions": 5, "deletions": 1}],
                "pr_title": "t",
                "pr_body": "",
                "issue": None,
            }
        )["any"],
    )
    check(
        "layer1 component whole word only",
        not layer1(
            {
                "files": [
                    {"path": "src/keyboard/x.ts", "additions": 5, "deletions": 1}
                ],
                "pr_title": "t",
                "pr_body": "",
                "issue": None,
            }
        )["any"],
    )
    check(
        "layer1 dotted compound stem hits",
        "auth"
        in layer1(
            {
                "files": [
                    {"path": "src/auth.service.ts", "additions": 5, "deletions": 1}
                ],
                "pr_title": "t",
                "pr_body": "",
                "issue": None,
            }
        )["categories"]
        and "payments"
        in layer1(
            {
                "files": [
                    {"path": "lib/payments.service.ts", "additions": 5, "deletions": 1}
                ],
                "pr_title": "t",
                "pr_body": "",
                "issue": None,
            }
        )["categories"],
    )
    check(
        "layer1 dotted stem still whole word",
        not layer1(
            {
                "files": [
                    {"path": "src/keyboard.config.ts", "additions": 5, "deletions": 1}
                ],
                "pr_title": "t",
                "pr_body": "",
                "issue": None,
            }
        )["any"],
    )
    check(
        "layer1 keyword scan gone",
        not layer1(
            {
                "files": [{"path": "src/page.tsx", "additions": 3, "deletions": 1}],
                "pr_title": "fix seo meta",
                "issue": None,
                "pr_body": ("uses the token count from the design"),
            }
        )["any"],
    )
    check(
        "layer1 design tokens keep real paths",
        layer1(
            {
                "files": [
                    {"path": "src/auth/tokens.ts", "additions": 5, "deletions": 1},
                    {"path": "certs/access-tokens.key", "additions": 1, "deletions": 0},
                    {
                        "path": ".github/workflows/rotate-tokens.yml",
                        "additions": 2,
                        "deletions": 0,
                    },
                ],
                "pr_title": "t",
                "pr_body": "",
                "issue": None,
            }
        )["categories"]
        == ["auth", "infra-CI", "secrets"],
    )
    check("layer1 path hard", layer1(b)["hard"])
    low = {
        "answers": {
            "security_related": {"type": "noul", "noul": 0.19},
            "blast_radius": {"type": "score", "score": 2.0},
            "change_type": {
                "type": "choice",
                "choice": "bug",
                "probabilities": {"bug": 0.8},
            },
            "priority": {
                "type": "choice",
                "choice": "P3",
                "probabilities": {"P3": 0.6},
            },
        }
    }
    d4 = decide(bundle, l1_488, low)
    check(
        "488 low band no post (P1 = flagship bug floor)",
        d4["security_band"] == "low"
        and d4["codex_post"] is False
        and "security" not in d4["types"]
        and d4["security_type_warranted"] is False
        and d4["priority"] == "P1",
    )
    ans488 = {
        "answers": {
            "security_related": {"type": "noul", "noul": 0.06},
            "security_category": {
                "type": "choice",
                "choice": "none",
                "probabilities": {"none": 0.9},
            },
            "blast_radius": {"type": "score", "score": 2.0},
            "change_type": {
                "type": "choice",
                "choice": "refactor",
                "probabilities": {"refactor": 0.8},
            },
            "priority": {
                "type": "choice",
                "choice": "P3",
                "probabilities": {"P3": 0.6},
            },
        }
    }
    d488 = decide(dict(bundle, files=fix488["files"]), l1_488, ans488)
    check(
        "488 fixture no security no P1",
        d488["security_band"] == "low"
        and "security" not in d488["types"]
        and d488["types"] == ["refactor"]
        and d488["priority"] == "P3"
        and d488["codex_post"] is False,
    )
    mid_none = {
        "answers": {
            "security_related": {"type": "noul", "noul": 0.53},
            "security_category": {
                "type": "choice",
                "choice": "none",
                "probabilities": {"none": 0.8},
            },
            "blast_radius": {"type": "score", "score": 3.0},
            "change_type": {
                "type": "choice",
                "choice": "refactor",
                "probabilities": {"refactor": 0.8},
            },
            "priority": {
                "type": "choice",
                "choice": "P2",
                "probabilities": {"P2": 0.7},
            },
        }
    }
    d9 = decide(bundle, plain, mid_none)
    # v2.4.0: this fixture's blast is 4, so the mid-P + blast>=4
    # post route fires with concurrence: the PR posts Codex, and
    # a fired post now warrants the type (the torontocrimescore
    # divergence fix). Pre-2.4.0 this asserted the old split.
    check(
        "3109 shape with blast 4: post fires, stamp follows",
        d9["security_band"] == "mid"
        and d9["codex_post"] is True
        and d9["security_type_warranted"] is True
        and "security" in d9["types"]
        and d9["priority"] == "P1",
    )  # flagship security floor
    mid_none_calm = {
        "answers": dict(
            mid_none["answers"], blast_radius={"type": "score", "score": 1.0}
        )
    }
    d9b = decide(bundle, plain, mid_none_calm)
    check(
        "3109 mid band category none, no post route: no type",
        d9b["security_band"] == "mid"
        and d9b["codex_post"] is False
        and d9b["security_type_warranted"] is False
        and "security" not in d9b["types"]
        and d9b["priority"] == "P2",
    )
    pick_sec = {
        "answers": dict(
            mid_none_calm["answers"],
            change_type={
                "type": "choice",
                "choice": "security",
                "probabilities": {"security": 0.7, "refactor": 0.2},
            },
        )
    }
    d11 = decide(bundle, plain, pick_sec)
    check(
        "change_type security pick needs the warrant",
        "security" not in d11["types"] and d11["security_type_warranted"] is False,
    )
    mid_cat = {
        "answers": dict(
            mid_none["answers"],
            security_category={
                "type": "choice",
                "choice": "auth",
                "probabilities": {"auth": 0.7},
            },
        )
    }
    d10 = decide(bundle, plain, mid_cat)
    check(
        "mid band with category agreement gets security type",
        d10["security_type_warranted"] is True and "security" in d10["types"],
    )
    oos = {
        "answers": dict(
            mid_none_calm["answers"],
            security_category={
                "type": "choice",
                "choice": "crypto",
                "probabilities": {"crypto": 0.7},
            },
        )
    }
    d12 = decide(bundle, plain, oos)
    check(
        "out-of-schema jev category never warrants",
        d12["security_category"] is None
        and d12["security_type_warranted"] is False
        and "security" not in d12["types"],
    )
    low4 = {
        "answers": dict(low["answers"], blast_radius={"type": "score", "score": 3.4})
    }
    d5 = decide(bundle, plain, low4)
    check(
        "low psec has no band to escalate",
        d5["security_band"] == "low" and d5["codex_post"] is False,
    )
    # folio-app #3118 (+8h audit): a data-PII hit matched ONLY by
    # tech words (d1) or the bare .sql rule is data evidence, not
    # security evidence: no high band, no security type, no post.
    fix3118 = {
        "files": [
            {
                "path": "src/lib/price-history/price-history-d1.ts",
                "additions": 90,
                "deletions": 10,
            }
        ],
        "pr_title": "fix(price-history): upsert guards",
        "pr_body": "",
        "issue": None,
    }
    l1_3118 = layer1(fix3118)
    check(
        "3118 d1 hit recorded as data evidence",
        l1_3118["any"]
        and l1_3118["hard"]
        and l1_3118["categories"] == ["data-PII"]
        and l1_3118["security_hard"] is False,
    )
    ans3118 = {
        "answers": {
            "security_related": {"type": "noul", "noul": 0.14},
            "security_category": {
                "type": "choice",
                "choice": "none",
                "probabilities": {"none": 0.8},
            },
            "blast_radius": {"type": "score", "score": 3.4},
            "change_type": {
                "type": "choice",
                "choice": "bug",
                "probabilities": {"bug": 0.85},
            },
            "priority": {
                "type": "choice",
                "choice": "P2",
                "probabilities": {"P2": 0.7},
            },
        }
    }
    d3118 = decide(dict(bundle, files=fix3118["files"]), l1_3118, ans3118)
    check(
        "3118 fixture low band no security no post",
        d3118["security_band"] == "low"
        and d3118["security_type_warranted"] is False
        and "security" not in d3118["types"]
        and d3118["codex_post"] is False,
    )
    check(
        "layer1 bare sql is tech-only data evidence",
        layer1(
            {
                "files": [
                    {"path": "migrations/0188_bars.sql", "additions": 5, "deletions": 0}
                ],
                "pr_title": "t",
                "pr_body": "",
                "issue": None,
            }
        )["security_hard"]
        is False,
    )
    check(
        "layer1 person data words stay security evidence",
        layer1(
            {
                "files": [
                    {"path": "src/users/account-d1.ts", "additions": 5, "deletions": 0}
                ],
                "pr_title": "t",
                "pr_body": "",
                "issue": None,
            }
        )["security_hard"]
        is True
        and layer1(
            {
                "files": [
                    {"path": "migrations/users.sql", "additions": 5, "deletions": 0}
                ],
                "pr_title": "t",
                "pr_body": "",
                "issue": None,
            }
        )["security_hard"]
        is True,
    )
    mid = {
        "answers": {
            "security_related": {"type": "noul", "noul": 0.6},
            "blast_radius": {"type": "score", "score": 3.4},
            "change_type": {
                "type": "choice",
                "choice": "bug",
                "probabilities": {"bug": 0.8},
            },
            "priority": {
                "type": "choice",
                "choice": "P2",
                "probabilities": {"P2": 0.6},
            },
        }
    }
    d7 = decide(bundle, plain, mid)
    check(
        "mid band blast4 posts",
        d7["security_band"] == "mid" and d7["codex_post"] is True,
    )
    d8 = decide(sec_bundle, plain, mid)
    check(
        "human floor keeps blast escalation",
        d8["security_band"] == "high" and d8["codex_post"] is True,
    )
    d6 = decide(bundle, layer1(b), None)
    check(
        "path hit without jev: band high, abstain, no post "
        "(v2.2.0: no concurrence without a model answer)",
        d6["security_band"] == "high"
        and d6["codex_post"] is False
        and d6["abstained"] is True
        and d6["labels_desired"] == ["type:security"],
    )
    prior_self = {
        "pr_applied": ["type:security"],
        "issue_applied": [],
        "issue_number": None,
    }
    d3 = decide(sec_bundle, plain, None, prior=prior_self)
    check(
        "self-applied security no floor",
        d3["human_security_label"] is False
        and d3["security_band"] == "unknown"
        and d3["codex_post"] is False,
    )
    check("decide codex post", d["codex_post"] is True)
    check("decide security type", "security" in d["types"])
    check("decide flagship floor P1", d["priority"] == "P1")
    check("decide themes 2", d["themes"] == ["infra", "cost"])
    check("decide owner-mustdo", d["owner_labels"] == ["owner-mustdo"])
    check("decide blast 4", d["blast_radius"] == 4)
    big = dict(bundle)
    big["pr_body"] = "x" * 100000
    big["readme"] = "y" * 50000
    st = build_state(big, plain)
    check("state budget", len(st.encode("utf-8")) <= STATE_BUDGET + 64)
    st_ev = build_state(big, layer1(b))
    check(
        "state evidence section",
        "Deterministic evidence (facts only" in st_ev
        and "- auth: src/auth/login.ts" in st_ev,
    )
    return _c.finish("SELF-TEST")


class PagedGh(Gh):
    """Gh with a stubbed call() serving fixed pages."""

    def __init__(self, pages):
        super().__init__("x")
        self.pages = pages

    def call(self, method, path, body=None, ok_missing=False):
        n = int(path.rsplit("page=", 1)[1])
        return self.pages[n - 1] if n <= len(self.pages) else []


def apply_tests():
    _c = Checker()
    check = _c.check

    pages = [[{}] * 100, [{}] * 100, [{}] * 37]
    got = PagedGh(pages).get_all("/x")
    check("pagination follows pages", len(got) == 237)
    full = PagedGh([[{}] * 100 for _ in range(40)]).get_all("/x")
    check("pagination cap 3000", len(full) == 3000)

    forged = [
        {
            "user": {"login": "mallory"},
            "body": '<!-- jev-tag:v1 {"pr_applied":["P0"],'
            '"issue_applied":[],"codex_posted":true,"runs":9} -->',
        }
    ]
    comment, state = find_marker(forged)
    check("marker forged ignored", comment is None and state["codex_posted"] is False)
    legit = [
        {
            "user": {"login": "github-actions[bot]"},
            "body": '<!-- jev-tag:v1 {"pr_applied":["P2"],'
            '"issue_applied":[],"codex_posted":true,"runs":2} -->',
        }
    ]
    comment, state = find_marker(legit)
    check("marker bot accepted", comment is not None and state["codex_posted"] is True)
    bundle = {"repo": "o/r", "pr_number": 7, "pr_labels": [], "issue": None}
    d = {
        "labels_desired": ["P2", "type:bug"],
        "codex_post": False,
        "security_band": "low",
        "p_security_jev": 0.1,
        "layer1": {"any": False, "hits": []},
    }
    gh = FakeGh(fail_labels=True)
    out = apply_decision(gh, bundle, dict(d))
    check("failed labels not recorded", out["pr_added"] == [] and gh.posts == [])
    gh = FakeGh()
    out = apply_decision(gh, bundle, dict(d))
    check(
        "applied labels recorded",
        out["pr_added"] == ["P2", "type:bug"]
        and len(gh.posts) == 1
        and '"pr_applied":["P2","type:bug"]' in gh.posts[0]["body"],
    )
    gh = FakeGh2(fail_comments=True)
    out = apply_decision(gh, bundle, dict(d))
    check(
        "comments failure aborts writes",
        out["errors"] != [] and gh.label_posts == {} and gh.comment_posts == [],
    )
    state5 = {
        "pr_applied": [],
        "issue_applied": ["P2"],
        "issue_number": 5,
        "codex_posted": False,
        "runs": 1,
    }
    bundle9 = {
        "repo": "o/r",
        "pr_number": 7,
        "pr_labels": [],
        "issue": {"number": 9, "title": "t", "body": "", "labels": []},
    }
    gh = FakeGh2(comments=[marker_comment(state5)])
    out = apply_decision(gh, bundle9, dict(d))
    check("issue switch not vetoed", "P2" in gh.label_posts.get(9, []))
    state9 = dict(state5, issue_number=9)
    gh = FakeGh2(comments=[marker_comment(state9)])
    out = apply_decision(gh, bundle9, dict(d))
    check("same issue veto holds", "P2" not in gh.label_posts.get(9, []))
    d_sec = {
        "labels_desired": ["P1", "type:security"],
        "codex_post": True,
        "security_band": "high",
        "p_security_jev": 0.9,
        "layer1": {"any": True, "hits": []},
    }
    codex_summary = [
        {
            "user": {"login": "chatgpt-codex-connector[bot]"},
            "body": (
                "<!-- codex-pull-request-review-summary -->\n"
                "<!-- codex-review-state:v1 {} -->\n"
                'Comment "@codex review" or '
                '"@codex security review".'
            ),
        }
    ]
    gh = FakeGh2(comments=codex_summary)
    out = apply_decision(gh, bundle, dict(d_sec))
    bodies = [(p.get("body") or "") for p in gh.comment_posts]
    check(
        "codex boilerplate does not dedupe the trigger",
        out["codex_posted_now"] is True
        and out["codex_standalone_posted"] is True
        and len(bodies) == 2
        and bodies[0] == "@codex security review"
        and "@codex security review" in bodies[1].splitlines()
        and "band `high`" in bodies[1],
    )
    human_mention = [{"user": {"login": "nichm"}, "body": "@codex security review"}]
    gh = FakeGh2(comments=human_mention)
    out = apply_decision(gh, bundle, dict(d_sec))
    check("human mention dedupes the trigger", out["codex_posted_now"] is False)
    # Regression (pr-agent-actions #2): a legacy v2.1.0 marker
    # (codex_posted true from the in-sticky mention alone,
    # codex_standalone_posted false, no standalone comment) must
    # NOT suppress the standalone post.
    legacy = {
        "pr_applied": [],
        "issue_applied": [],
        "issue_number": None,
        "codex_posted": True,
        "codex_standalone_posted": False,
        "runs": 2,
    }
    gh = FakeGh2(comments=[marker_comment(legacy)])
    out = apply_decision(gh, bundle, dict(d_sec))
    bodies = [(p.get("body") or "") for p in gh.comment_posts]
    check(
        "legacy v2.1.0 marker does not suppress standalone",
        out["codex_posted_now"] is True
        and out["codex_standalone_posted"] is True
        and "@codex security review" in bodies,
    )
    # And the standalone-specific flag itself dedupes: no repost.
    done = dict(legacy, codex_standalone_posted=True)
    gh = FakeGh2(comments=[marker_comment(done)])
    out = apply_decision(gh, bundle, dict(d_sec))
    check(
        "standalone flag dedupes the standalone post",
        out["codex_posted_now"] is False and out["codex_standalone_posted"] is False,
    )
    return _c.finish("APPLY-TEST")


def restyle_labels_tests():
    """Comment restyle, missing-issue flag, label guard, specialty
    labels, perf/readiness questions, user-impact labels, Codex
    focus text, and the record-only escalation gate."""
    _c = Checker()
    check = _c.check

    plain = make_plain(hard=True)
    labels = [
        {"name": "P2", "description": ""},
        {"name": "type:feature", "description": ""},
        {"name": "area:dashboard", "description": "Dashboard UI"},
        {"name": "area:worker", "description": "Worker code"},
        {"name": "user-facing", "description": "Touches what users see"},
    ]

    mk_bundle = base_bundle

    def mk_answers(**over):
        return base_answers({"codex_worth": {"type": "score", "score": 1.0}}, **over)

    # --- specialty labels
    check(
        "specialties exclude generics",
        set(repo_specialties(labels))
        == {"area:dashboard", "area:worker", "user-facing"},
    )
    check("specialties none when fetch failed", repo_specialties(None) == {})
    q = build_questions(mk_bundle(repo_labels=labels))
    check(
        "specialty question offered",
        "specialty_labels" in q
        and "area:dashboard" in q["specialty_labels"]["criteria"]
        and "none" in q["specialty_labels"]["criteria"],
    )
    check(
        "no specialty question without the list",
        "specialty_labels" not in build_questions(mk_bundle()),
    )
    check(
        "state lists specialty labels",
        "area:dashboard" in build_state(mk_bundle(repo_labels=labels), plain),
    )
    spec = mk_answers(
        specialty_labels={
            "type": "choice",
            "choice": "area:dashboard",
            "probabilities": {
                "area:ghost": 0.95,
                "area:dashboard": 0.8,
                "area:worker": 0.5,
                "user-facing": 0.4,
            },
        }
    )
    d = decide(mk_bundle(repo_labels=labels), plain, spec)
    check(
        "specialty picks from the list only, capped at 2",
        d["specialty_labels"] == ["area:dashboard", "area:worker"]
        and "area:ghost" not in d["labels_desired"],
    )
    d = decide(mk_bundle(), plain, spec)
    check("specialty picks dropped when list unfetched", d["specialty_labels"] == [])
    low_spec = mk_answers(
        specialty_labels={
            "type": "choice",
            "choice": "area:dashboard",
            "probabilities": {"area:dashboard": 0.2},
        }
    )
    check(
        "specialty pick below threshold dropped",
        decide(mk_bundle(repo_labels=labels), plain, low_spec)["specialty_labels"]
        == [],
    )

    # --- perf risk + issue readiness
    d = decide(mk_bundle(), plain, mk_answers(perf_risk={"type": "noul", "noul": 0.85}))
    check(
        "perf flag high",
        d["perf_flag"] is True and d["issue_extra_labels"] == ["performance"],
    )
    d = decide(mk_bundle(), plain, mk_answers(perf_risk={"type": "noul", "noul": 0.5}))
    check("perf flag low", d["perf_flag"] is False and d["issue_extra_labels"] == [])
    issue = {"number": 55, "title": "i", "body": "b", "labels": []}
    check(
        "readiness question only with an issue",
        "issue_ready" in build_questions(mk_bundle(issue=issue))
        and "issue_ready" not in build_questions(mk_bundle()),
    )
    d = decide(
        mk_bundle(issue=issue),
        plain,
        mk_answers(issue_ready={"type": "noul", "noul": 0.2}),
    )
    check(
        "readiness low flagged",
        d["issue_ready_low"] is True and d["p_issue_ready"] == 0.2,
    )
    d = decide(
        mk_bundle(), plain, mk_answers(issue_ready={"type": "noul", "noul": 0.2})
    )
    check("readiness ignored without an issue", d["issue_ready_low"] is False)

    # --- user-facing impact as a label
    check(
        "user-facing matcher finds the specialty label",
        match_user_facing_label(labels) == "user-facing",
    )
    check(
        "user-facing matcher none without a match",
        match_user_facing_label([{"name": "area:x", "description": ""}]) is None,
    )
    check(
        "user-facing matcher fail-open on no list",
        match_user_facing_label(None) is None,
    )
    d = decide(
        mk_bundle(repo_labels=labels, user_facing_label="user-facing"),
        plain,
        mk_answers(
            user_impact={
                "type": "choice",
                "choice": "visible",
                "probabilities": {"visible": 0.8},
            }
        ),
    )
    check(
        "visible impact applies the repo label",
        d["user_impact"] == "visible"
        and d["user_facing_label"] == "user-facing"
        and "user-facing" in d["labels_desired"],
    )
    d = decide(
        mk_bundle(repo_labels=labels, user_facing_label="area:ghost"),
        plain,
        mk_answers(
            user_impact={
                "type": "choice",
                "choice": "visible",
                "probabilities": {"visible": 0.8},
            }
        ),
    )
    check(
        "user-facing candidate outside the live list dropped",
        d["user_facing_label"] is None,
    )
    d = decide(
        mk_bundle(repo_labels=labels),
        plain,
        mk_answers(
            user_impact={
                "type": "choice",
                "choice": "invisible",
                "probabilities": {"invisible": 0.9},
            }
        ),
    )
    check(
        "invisible impact no label",
        d["user_impact"] == "invisible" and d["user_facing_label"] is None,
    )
    d = decide(
        mk_bundle(repo_labels=labels),
        plain,
        mk_answers(
            user_impact={
                "type": "choice",
                "choice": "visible",
                "probabilities": {"visible": 0.3},
            }
        ),
    )
    check("weak impact ignored", d["user_impact"] is None)

    # --- escalation gate (record-only)
    big = [{"path": "src/a.ts", "additions": 300, "deletions": 150}]
    d = decide(
        mk_bundle(files=big),
        plain,
        mk_answers(
            codex_worth={"type": "score", "score": 4.0},
            blast_radius={"type": "score", "score": 4.2},
        ),
    )
    esc_text = claude_escalation_comment(d)
    check(
        "escalation fires at the high bar",
        d["escalation"]["would_fire"] is True
        and d["escalation"]["mode"] == "record-only"
        and "Review only" in esc_text
        and "blast radius 5 of 5" in esc_text
        and "src" in esc_text,
    )
    d = decide(
        mk_bundle(files=big, tier="active"),
        plain,
        mk_answers(
            codex_worth={"type": "score", "score": 3.0},
            blast_radius={"type": "score", "score": 4.2},
        ),
    )
    check("escalation 3-of-4 plus blast 5 fires", d["escalation"]["would_fire"] is True)
    d = decide(
        mk_bundle(files=big),
        plain,
        mk_answers(
            codex_worth={"type": "score", "score": 3.0},
            blast_radius={"type": "score", "score": 3.4},
        ),
    )
    check(
        "escalation 3-of-4 without blast 5 held", d["escalation"]["would_fire"] is False
    )
    d = decide(
        mk_bundle(), plain, mk_answers(codex_worth={"type": "score", "score": 4.0})
    )
    check("escalation small diff held", d["escalation"]["would_fire"] is False)
    d = decide(
        mk_bundle(files=big, tier="casual"),
        plain,
        mk_answers(codex_worth={"type": "score", "score": 4.0}),
    )
    check("escalation casual tier held", d["escalation"]["would_fire"] is False)
    d = decide(
        mk_bundle(files=big),
        plain,
        mk_answers(codex_worth={"type": "score", "score": 4.0}),
        prior={"escalation_noted": True},
    )
    check("escalation prior note held", d["escalation"]["would_fire"] is False)

    # --- Codex focus text
    l1_auth = layer1(
        {
            "files": [{"path": "src/auth/login.ts", "additions": 5, "deletions": 1}],
            "pr_title": "t",
            "pr_body": "",
            "issue": None,
        }
    )
    d = decide(
        mk_bundle(),
        l1_auth,
        mk_answers(
            security_related={"type": "noul", "noul": 0.93},
            security_category={
                "type": "choice",
                "choice": "auth",
                "probabilities": {"auth": 0.9},
            },
            blast_radius={"type": "score", "score": 3.4},
            perf_risk={"type": "noul", "noul": 0.8},
        ),
    )
    l1_evil = layer1(
        {
            "files": [
                {"path": "src/auth/@someuser.ts", "additions": 5, "deletions": 1}
            ],
            "pr_title": "t",
            "pr_body": "",
            "issue": None,
        }
    )
    d = decide(
        mk_bundle(),
        l1_evil,
        mk_answers(security_related={"type": "noul", "noul": 0.93}),
    )

    # --- marker body restyle
    state = {
        "pr_applied": [],
        "issue_applied": [],
        "issue_number": None,
        "codex_posted": False,
        "runs": 1,
    }
    d = decide(mk_bundle(), plain, mk_answers())
    body = marker_body(state, d, ["P2", "type:feature"], [], False)
    visible = body.split("-->", 1)[1]
    check(
        "restyle verdict dot + bold PR labels",
        "🟢 **Jev: Ship after standard review" in body
        and "**Labels:**" in body
        and "`type:feature`" in body,
    )
    check("restyle missing-issue flag visible", "No linked issue found" in body)
    check(
        "restyle hides the raw marker JSON",
        '"pr_applied"' not in visible and "{" not in visible,
    )
    check(
        "restyle footer carries the version",
        f"<sub>jev-tag v{VERSION} · one Jev pass" in body,
    )
    body = marker_body(state, d, [], ["P2"], False, issue_number=55)
    check(
        "restyle issue labels line, no flag",
        "**Issue #55 labels:**" in body and "No linked issue found" not in body,
    )
    d_sec = decide(
        mk_bundle(),
        l1_auth,
        mk_answers(security_related={"type": "noul", "noul": 0.93}),
    )
    body = marker_body(state, d_sec, ["P1"], [], True)
    check(
        "restyle high band red dot + codex requested",
        body.startswith("<!--")
        and "🔴" in body.split("-->", 1)[1]
        and "Codex security review: standalone comment" in body,
    )
    body = marker_body(
        state, d, [], [], False, skipped=["`area:ghost` is not a label in this repo"]
    )
    check(
        "restyle footer notes skips",
        "<sub>" in body and "not a label in this repo" in body,
    )
    d_flags = decide(
        mk_bundle(issue=issue),
        plain,
        mk_answers(
            perf_risk={"type": "noul", "noul": 0.9},
            issue_ready={"type": "noul", "noul": 0.1},
            user_impact={
                "type": "choice",
                "choice": "visible",
                "probabilities": {"visible": 0.9},
            },
        ),
    )
    body = marker_body(state, d_flags, [], [], False, issue_number=55)
    check(
        "restyle perf + readiness + impact lines",
        "Perf risk flagged" in body
        and "underspecified" in body
        and "User impact: **visible**" in body
        and "no user-facing label in this repo" in body,
    )
    d_esc = decide(
        mk_bundle(files=big),
        plain,
        mk_answers(codex_worth={"type": "score", "score": 4.0}),
    )
    body = marker_body(state, d_esc, [], [], False)
    check(
        "restyle escalation footer note, no mention string",
        "would fire" in body and "@claude" not in body,
    )

    # --- apply-level: guard, issue extras, escalation persistence
    bundle = {
        "repo": "o/r",
        "pr_number": 7,
        "pr_labels": [],
        "issue": {"number": 5, "title": "t", "body": "", "labels": []},
        "repo_labels": labels,
    }
    d_apply = {
        "labels_desired": ["P2", "area:dashboard", "area:ghost"],
        "issue_extra_labels": ["performance"],
        "codex_post": False,
        "security_band": "low",
        "p_security_jev": 0.1,
        "layer1": {"any": False, "hits": []},
    }
    gh = FakeGh2()
    out = apply_decision(gh, bundle, dict(d_apply))
    check(
        "guard drops labels the repo lacks",
        "area:ghost" not in gh.label_posts.get(7, [])
        and out["missing_pr"] == ["area:ghost"]
        and out["labels_guard"] == "on",
    )
    check(
        "guard keeps real labels, perf theme issue-only",
        "area:dashboard" in gh.label_posts.get(7, [])
        and "performance" not in gh.label_posts.get(7, []),
    )
    check(
        "issue side filtered but no perf (not a repo label)",
        "performance" not in gh.label_posts.get(5, []),
    )
    bundle_perf = dict(
        bundle, repo_labels=labels + [{"name": "performance", "description": ""}]
    )
    gh = FakeGh2()
    apply_decision(gh, bundle_perf, dict(d_apply))
    check(
        "perf theme lands on the issue when it exists there",
        "performance" in gh.label_posts.get(5, [])
        and "performance" not in gh.label_posts.get(7, []),
    )
    gh = FakeGh2()
    out = apply_decision(gh, dict(bundle, repo_labels=None), dict(d_apply))
    check(
        "guard fail-open without the list",
        "area:ghost" in gh.label_posts.get(7, []) and out["labels_guard"] == "off",
    )
    cap_labels = [
        {"name": n, "description": ""}
        for n in ("P2", "type:feature", "infra", "performance")
    ]
    cap_bundle = {
        "repo": "o/r",
        "pr_number": 7,
        "pr_labels": [],
        "issue": {"number": 5, "title": "t", "body": "", "labels": []},
        "repo_labels": cap_labels,
    }
    d_cap = {
        "labels_desired": ["P2", "type:feature", "cost", "infra"],
        "issue_extra_labels": ["performance"],
        "codex_post": False,
        "security_band": "low",
        "p_security_jev": 0.1,
        "layer1": {"any": False, "hits": []},
    }
    gh = FakeGh2()
    out = apply_decision(gh, cap_bundle, dict(d_cap))
    check(
        "missing theme does not consume the theme cap",
        "performance" in gh.label_posts.get(5, [])
        and "infra" in gh.label_posts.get(5, [])
        and out["missing_issue"] == ["cost"],
    )
    d_warn = {
        "labels_desired": ["P2"],
        "issue_extra_labels": [],
        "codex_post": False,
        "security_band": "low",
        "p_security_jev": 0.1,
        "perf_flag": True,
        "p_perf_risk": 0.9,
        "layer1": {"any": False, "hits": []},
    }
    warn_bundle = {
        "repo": "o/r",
        "pr_number": 7,
        "pr_labels": ["P2"],
        "issue": None,
        "repo_labels": None,
    }
    gh = FakeGh2()
    apply_decision(gh, warn_bundle, dict(d_warn))
    check(
        "warning-only first run still posts the comment",
        any("Perf risk flagged" in (p.get("body") or "") for p in gh.comment_posts),
    )
    d_esc_apply = dict(
        d_apply,
        labels_desired=["P2"],
        issue_extra_labels=[],
        escalation={"mode": "record-only", "would_fire": True},
    )
    gh = FakeGh2()
    apply_decision(gh, bundle, d_esc_apply)
    marker_posts = [
        p for p in gh.comment_posts if "jev-tag:v1" in (p.get("body") or "")
    ]
    saved = json.loads(
        marker_posts[0]["body"].split("<!-- jev-tag:v1 ", 1)[1].split(" -->", 1)[0]
    )
    check(
        "escalation noted persisted in marker state",
        saved.get("escalation_noted") is True
        and "@claude" not in json.dumps(gh.comment_posts),
    )
    return _c.finish("V2-TEST")


def codex_mention_tests():
    """The Codex mention is a delimited section inside the
    sticky comment, and the sticky is created/PATCHed through the
    JEV_MENTION_PAT client when one is wired (workflow-token
    fallback otherwise)."""
    _c = Checker()
    check = _c.check

    check("version is 2.8.0", VERSION == "2.8.0")
    auth_hit = {
        "kind": "path",
        "match": "src/auth/login.ts",
        "category": "auth",
        "critical": False,
    }
    d_full = {
        "labels_desired": ["P1", "type:security"],
        "codex_post": True,
        "security_band": "high",
        "p_security_jev": 0.93,
        "blast_radius": 4,
        "security_category": "auth",
        "perf_flag": True,
        "p_perf_risk": 0.9,
        "themes": [],
        "effort": None,
        "layer1": {"any": True, "hits": [auth_hit]},
    }
    state0 = {
        "pr_applied": [],
        "issue_applied": [],
        "issue_number": None,
        "codex_posted": False,
        "runs": 1,
    }
    bundle = {
        "repo": "o/r",
        "pr_number": 7,
        "pr_labels": [],
        "issue": None,
        "repo_labels": None,
    }

    def owner_marker(state, login="ownerx", cid=777):
        return {
            "id": cid,
            "user": {"login": login},
            "body": "<!-- jev-tag:v1 " + json.dumps(state) + " -->\nsticky",
        }

    # --- the section itself
    section = codex_section(d_full)
    text = "\n".join(section)
    check("section trigger is an exact line", "@codex security review" in section)
    check(
        "section delimited, focus lines tailored + escaped",
        section[0] == "---"
        and "🔐 **Codex security review**" in section[1]
        and "band `high`" in text
        and "P 0.93" in text
        and "blast radius 4 of 5" in text
        and "area: `auth`" in text
        and "`src/auth/login.ts`" in text
        and "Performance risk" in text,
    )
    d_evil = {
        "security_band": "high`@x",
        "p_security_jev": 0.9,
        "blast_radius": "5`@y",
        "security_category": "auth`@z",
        "layer1": {
            "any": True,
            "hits": [
                {
                    "kind": "path",
                    "match": "src/@codex security review`.ts",
                    "category": "auth",
                    "critical": False,
                }
            ],
        },
    }
    section = codex_section(d_evil)
    text = "\n".join(section)
    check(
        "hostile values mint no second trigger line",
        [ln for ln in section if ln == "@codex security review"]
        == ["@codex security review"],
    )
    check(
        "hostile values neutralized inside code spans",
        "`src/@codex security review'.ts`" in text
        and "`auth'@z`" in text
        and "`high'@x`" in text
        and "`5'@y`" in text,
    )

    # --- marker_body integration
    body = marker_body(state0, dict(d_full, codex_post=False), [], [], False)
    check("no section when the gate never fired", "@codex security review" not in body)
    body = marker_body(state0, d_full, ["P1"], [], True, escalated=True)
    check(
        "escalated sticky: exactly one section + trigger line",
        [ln for ln in body.splitlines() if ln == "@codex security review"]
        == ["@codex security review"]
        and body.count("🔐 **Codex security review**") == 1,
    )

    # --- marker trust with the PAT owner's login
    comment, state = find_marker([owner_marker(state0)])
    check("owner marker ignored without extra authors", comment is None)
    comment, state = find_marker([owner_marker(state0)], ["ownerx"])
    check(
        "owner marker trusted with extra authors",
        comment is not None and state["runs"] == 1,
    )
    comment, state = find_marker([owner_marker(state0, login="mallory")], ["ownerx"])
    check("third-party marker still forged-ignored", comment is None)

    # --- token selection: PATCH an owner-authored sticky
    # (v2.2.0: the standalone trigger POST also goes through the
    # PAT client, before the sticky PATCH)
    main_gh, pat_gh = RecGh(), RecGh()
    out = apply_decision(
        main_gh,
        bundle,
        dict(d_full),
        comments=[owner_marker(state0)],
        mention_gh=pat_gh,
        mention_login="ownerx",
    )
    writes = pat_gh.sticky_writes()
    patches = [w for w in writes if w[0] == "PATCH"]
    check(
        "sticky PATCH goes through the PAT client",
        len(patches) == 1
        and patches[0][1] == "/repos/o/r/issues/comments/777"
        and main_gh.sticky_writes() == [],
    )
    check(
        "standalone trigger posted via PAT, exact body",
        out["codex_standalone_posted"] is True
        and any(
            w[0] == "POST" and w[2]["body"] == "@codex security review" for w in writes
        ),
    )
    check(
        "patched sticky carries the trigger exactly once",
        [
            ln
            for ln in patches[0][2]["body"].splitlines()
            if ln == "@codex security review"
        ]
        == ["@codex security review"],
    )
    check(
        "labels stay on the workflow-token client",
        len(main_gh.label_writes()) == 1 and pat_gh.label_writes() == [],
    )
    check("identity recorded as owner-pat", out["sticky_identity"] == "owner-pat")

    # --- token selection: create a fresh sticky via the PAT
    # (v2.2.0: plus the standalone trigger POST, also via the PAT)
    main_gh, pat_gh = RecGh(), RecGh()
    out = apply_decision(
        main_gh,
        bundle,
        dict(d_full),
        comments=[],
        mention_gh=pat_gh,
        mention_login="ownerx",
    )
    writes = pat_gh.sticky_writes()
    check(
        "sticky create goes through the PAT client",
        len(writes) == 2
        and all(w[0] == "POST" for w in writes)
        and any("jev-tag:v1" in w[2]["body"] for w in writes)
        and any(w[2]["body"] == "@codex security review" for w in writes)
        and main_gh.sticky_writes() == [],
    )

    # --- fallback: no PAT wired, owner marker is not trusted and
    # the sticky is (re)created on the workflow token
    main_gh = RecGh()
    out = apply_decision(main_gh, bundle, dict(d_full), comments=[owner_marker(state0)])
    writes = main_gh.sticky_writes()
    check(
        "fallback: workflow token, fresh sticky POST",
        len(writes) == 2
        and all(w[0] == "POST" for w in writes)
        and any("jev-tag:v1" in w[2]["body"] for w in writes)
        and out["sticky_identity"] == "workflow-token",
    )

    # --- re-render dedupe: a second run PATCHes the same sticky
    # and the escalation section survives exactly once
    gh1 = RecGh()
    apply_decision(gh1, bundle, dict(d_full), comments=[])
    posted = [
        w[2]["body"]
        for w in gh1.sticky_writes()
        if "jev-tag:v1" in (w[2].get("body") or "")
    ][0]
    round1 = {"id": 555, "user": {"login": "github-actions[bot]"}, "body": posted}
    gh2 = RecGh()
    out2 = apply_decision(gh2, bundle, dict(d_full), comments=[round1])
    writes = gh2.sticky_writes()
    patched = writes[0][2]["body"] if writes else ""
    check(
        "re-render PATCHes, one section, no duplicates",
        len(writes) == 1
        and writes[0][0] == "PATCH"
        and [ln for ln in patched.splitlines() if ln == "@codex security review"]
        == ["@codex security review"]
        and patched.count("🔐 **Codex security review**") == 1,
    )
    check(
        "second run does not re-fire the escalation", out2["codex_posted_now"] is False
    )

    # --- author-matched writes (Kody finding on PR #34): a legacy
    # bot-authored sticky is PATCHed through the workflow token
    # even when the PAT is wired; only its author can edit it
    bot_marker = {
        "id": 888,
        "user": {"login": "github-actions[bot]"},
        "body": "<!-- jev-tag:v1 " + json.dumps(state0) + " -->\nsticky",
    }
    main_gh, pat_gh = RecGh(), RecGh()
    out = apply_decision(
        main_gh,
        bundle,
        dict(d_full, codex_post=False),
        comments=[bot_marker],
        mention_gh=pat_gh,
        mention_login="ownerx",
    )
    writes = main_gh.sticky_writes()
    check(
        "legacy bot sticky PATCHes on the workflow token",
        len(writes) == 1
        and writes[0][0] == "PATCH"
        and writes[0][1] == "/repos/o/r/issues/comments/888"
        and pat_gh.sticky_writes() == []
        and out["sticky_identity"] == "workflow-token",
    )

    # --- escalation on a legacy bot sticky: a fresh owner sticky
    # supersedes it (a trigger in a bot comment is ignored)
    main_gh, pat_gh = RecGh(), RecGh()
    out = apply_decision(
        main_gh,
        bundle,
        dict(d_full),
        comments=[bot_marker],
        mention_gh=pat_gh,
        mention_login="ownerx",
    )
    writes = pat_gh.sticky_writes()
    sticky_body = [
        w[2]["body"] for w in writes if "jev-tag:v1" in (w[2].get("body") or "")
    ][0]
    deletes = [c for c in main_gh.calls if c[0] == "DELETE"]
    check(
        "escalation supersedes: owner POST + old sticky deleted",
        len(writes) == 2
        and all(w[0] == "POST" for w in writes)
        and any(w[2]["body"] == "@codex security review" for w in writes)
        and [ln for ln in sticky_body.splitlines() if ln == "@codex security review"]
        == ["@codex security review"]
        and len(deletes) == 1
        and deletes[0][1] == "/repos/o/r/issues/comments/888"
        and out["codex_posted_now"] is True
        and out["sticky_identity"] == "owner-pat",
    )

    # --- a failed sticky write must not claim the Codex delivery
    class FailGh(RecGh):
        def call(self, method, path, body=None, ok_missing=False):
            if method in ("POST", "PATCH", "DELETE"):
                raise GhError("403: author mismatch")
            return super().call(method, path, body, ok_missing)

    out = apply_decision(FailGh(), bundle, dict(d_full), comments=[])
    check(
        "failed sticky write: no delivery claimed, error kept",
        out["codex_posted_now"] is False and any("marker" in e for e in out["errors"]),
    )

    # --- PAT cannot write in this repo (repo-scoped token): a
    # non-escalation sticky falls back to the workflow token, an
    # escalation render keeps the failure and retries instead
    class PatFailGh(RecGh):
        def call(self, method, path, body=None, ok_missing=False):
            if method == "POST" and path.endswith("/comments"):
                raise GhError("403: resource not accessible")
            return super().call(method, path, body, ok_missing)

    main_gh, pat_gh = RecGh(), PatFailGh()
    out = apply_decision(
        main_gh,
        bundle,
        dict(d_full, codex_post=False),
        comments=[],
        mention_gh=pat_gh,
        mention_login="ownerx",
    )
    writes = main_gh.sticky_writes()
    check(
        "PAT create 403, no escalation: bot sticky fallback",
        len(writes) == 1
        and writes[0][0] == "POST"
        and out["sticky_identity"] == "workflow-token"
        and out["codex_posted_now"] is False,
    )
    main_gh, pat_gh = RecGh(), PatFailGh()
    out = apply_decision(
        main_gh,
        bundle,
        dict(d_full),
        comments=[],
        mention_gh=pat_gh,
        mention_login="ownerx",
    )
    check(
        "PAT create 403 on escalation: no bot sticky, retry kept",
        main_gh.sticky_writes() == []
        and out["codex_posted_now"] is False
        and any("marker" in e for e in out["errors"]),
    )
    return _c.finish("V21-TEST")


def gates_escalation_tests():
    """Retry + abstain, docs-only gate, Layer 1
    refinement, standalone Codex comment discipline, dedicated
    security call state, escalation concurrence."""
    _c = Checker()
    check = _c.check

    plain = make_plain(security_hard=True)

    mk_bundle = base_bundle

    def mk_answers(**over):
        return base_answers(
            {
                "security_category": {
                    "type": "choice",
                    "choice": "none",
                    "probabilities": {"none": 0.9},
                }
            },
            **over,
        )

    # --- G1: call_jev retry semantics (failure-mode coverage that
    # did not exist before v2.2.0)
    calls = {"n": 0}

    def flaky(state, key, questions, timeout):
        calls["n"] += 1
        if calls["n"] < 3:
            raise JevError("Jev HTTP 503")
        return {"answers": {}}

    out = call_jev("s", "k", QUESTIONS, _once=flaky, _sleep=lambda s: None)
    check(
        "retry succeeds on the third attempt",
        out == {"answers": {}} and calls["n"] == 3,
    )
    calls["n"] = 0

    def always_fail(state, key, questions, timeout):
        calls["n"] += 1
        raise JevError("Jev HTTP 500")

    try:
        call_jev("s", "k", QUESTIONS, _once=always_fail, _sleep=lambda s: None)
        raised = False
    except JevError:
        raised = True
    check("retry exhausts at 3 attempts then raises", raised and calls["n"] == 3)
    sleeps = []
    try:
        call_jev("s", "k", QUESTIONS, _once=always_fail, _sleep=sleeps.append)
    except JevError:
        pass
    check("retry backs off between attempts", sleeps == [2.0, 4.0])
    try:
        call_jev("s", "", QUESTIONS, _once=always_fail, _sleep=lambda s: None)
        raised = False
    except JevError:
        raised = True
    check("missing key fails before any attempt", raised)

    # --- G1: abstain on degraded runs
    d = decide(mk_bundle(), plain, None)
    check(
        "degraded run abstains: no labels at all without a Layer 1 stamp",
        d["abstained"] is True and d["labels_desired"] == [],
    )
    l1_sec = layer1(
        {
            "files": [{"path": "src/auth/login.ts", "additions": 5, "deletions": 1}],
            "pr_title": "t",
            "pr_body": "",
            "issue": None,
        }
    )
    d = decide(mk_bundle(), l1_sec, None)
    check(
        "degraded run keeps only the Layer 1 security stamp",
        d["abstained"] is True and d["labels_desired"] == ["type:security"],
    )
    state0 = {
        "pr_applied": [],
        "issue_applied": [],
        "issue_number": None,
        "codex_posted": False,
        "runs": 1,
    }
    body = marker_body(state0, d, [], [], False)
    check(
        "abstained sticky is flagged model-unavailable",
        "Model unavailable" in body and "abstained" in body,
    )

    # --- G2: docs-only gate
    doc_files = [
        {"path": "skills/fleet-cloudflare/WAF.md", "additions": 40, "deletions": 5},
        {"path": "docs/security-baseline.md", "additions": 10, "deletions": 0},
    ]
    check(
        "docs_only detects an all-prose PR",
        docs_only(mk_bundle(files=doc_files)) is True
        and docs_only(
            mk_bundle(
                files=doc_files + [{"path": "src/a.ts", "additions": 1, "deletions": 0}]
            )
        )
        is False,
    )
    check(
        "doc basename prefixes do not swallow code files",
        docs_only(
            mk_bundle(
                files=[{"path": "src/security.ts", "additions": 3, "deletions": 0}]
            )
        )
        is False
        and docs_only(
            mk_bundle(files=[{"path": "SECURITY.md", "additions": 3, "deletions": 0}])
        )
        is True,
    )
    l1_doc = layer1({"files": doc_files, "pr_title": "t", "pr_body": "", "issue": None})
    d = decide(
        mk_bundle(files=doc_files),
        l1_doc,
        mk_answers(
            security_related={"type": "noul", "noul": 0.71},
            security_category={
                "type": "choice",
                "choice": "infra-CI",
                "probabilities": {"infra-CI": 0.8},
            },
        ),
    )
    check(
        "docs gate: model route cannot stamp, band, or post",
        d["docs_only_gate"] is True
        and d["security_type_warranted"] is False
        and "security" not in d["types"]
        and d["security_band"] == "low"
        and d["codex_post"] is False,
    )
    doc_l1_files = [{"path": "docs/auth/login-flow.md", "additions": 9, "deletions": 1}]
    l1_dl = layer1(
        {"files": doc_l1_files, "pr_title": "t", "pr_body": "", "issue": None}
    )
    d = decide(
        mk_bundle(files=doc_l1_files),
        l1_dl,
        mk_answers(security_related={"type": "noul", "noul": 0.1}),
    )
    check(
        "docs gate: a Layer 1 warrant on a doc path still stamps",
        d["security_type_warranted"] is True and "security" in d["types"],
    )
    d = decide(
        mk_bundle(files=doc_files),
        l1_doc,
        mk_answers(
            security_related={"type": "noul", "noul": 0.71},
            secrets_in_text={"type": "noul", "noul": 0.9},
        ),
    )
    check(
        "docs gate lifts when pasted secrets are detected",
        d["docs_only_gate"] is False and d["security_type_warranted"] is True,
    )

    # --- G3: Layer 1 refinement
    script_patch = (
        "@@ -3,7 +3,7 @@\n"
        '   "scripts": {\n'
        '-    "build": "vite build",\n'
        '+    "build": "vite build --minify",\n'
    )
    l1_m = layer1(
        {
            "files": [
                {
                    "path": "package.json",
                    "additions": 1,
                    "deletions": 1,
                    "patch": script_patch,
                }
            ],
            "pr_title": "t",
            "pr_body": "",
            "issue": None,
        }
    )
    check(
        "manifest stays security evidence (version-diff rule "
        "dropped after replay collateral)",
        "dependencies" in l1_m["categories"] and l1_m["security_hard"] is True,
    )
    bump_patch = (
        '@@ -10,7 +10,7 @@\n-    "react": "^18.2.0",\n+    "react": "^18.3.1",\n'
    )
    l1_m2 = layer1(
        {
            "files": [
                {
                    "path": "package.json",
                    "additions": 1,
                    "deletions": 1,
                    "patch": bump_patch,
                }
            ],
            "pr_title": "t",
            "pr_body": "",
            "issue": None,
        }
    )
    check(
        "manifest version bump stays security evidence", l1_m2["security_hard"] is True
    )
    l1_m3 = layer1(
        {
            "files": [{"path": "package.json", "additions": 1, "deletions": 1}],
            "pr_title": "t",
            "pr_body": "",
            "issue": None,
        }
    )
    check(
        "manifest without a patch keeps the old behavior",
        l1_m3["security_hard"] is True,
    )
    l1_i = layer1(
        {
            "files": [
                {"path": "infrastructure/db/seed.sql", "additions": 50, "deletions": 0}
            ],
            "pr_title": "t",
            "pr_body": "",
            "issue": None,
        }
    )
    check(
        "infra directory alone demoted to evidence-only",
        "infra-CI" in l1_i["categories"] and l1_i["security_hard"] is False,
    )
    l1_i2 = layer1(
        {
            "files": [
                {
                    "path": "src/shared/infrastructure/cache.ts",
                    "additions": 5,
                    "deletions": 2,
                }
            ],
            "pr_title": "t",
            "pr_body": "",
            "issue": None,
        }
    )
    check("nested infrastructure dir also demoted", l1_i2["security_hard"] is False)
    l1_i3 = layer1(
        {
            "files": [
                {"path": "infrastructure/wrangler.toml", "additions": 5, "deletions": 1}
            ],
            "pr_title": "t",
            "pr_body": "",
            "issue": None,
        }
    )
    check(
        "infra basename inside an infra dir still counts",
        l1_i3["security_hard"] is True,
    )
    l1_s = layer1(
        {
            "files": [{"path": "tests/session.rs", "additions": 5, "deletions": 1}],
            "pr_title": "t",
            "pr_body": "",
            "issue": None,
        }
    )
    check(
        "session word scoped out of test paths",
        "auth" not in l1_s["categories"] and l1_s["security_hard"] is False,
    )
    l1_s2 = layer1(
        {
            "files": [{"path": "src/session.rs", "additions": 5, "deletions": 1}],
            "pr_title": "t",
            "pr_body": "",
            "issue": None,
        }
    )
    check(
        "session word still matches outside test paths", "auth" in l1_s2["categories"]
    )

    # --- G4: concurrence gates the post, never the label
    d = decide(
        mk_bundle(), l1_sec, mk_answers(security_related={"type": "noul", "noul": 0.2})
    )
    check(
        "low-P Layer 1 stamp: label stays, post withheld",
        "security" in d["types"]
        and d["codex_post"] is False
        and d["codex_concurrence"] is False,
    )
    d = decide(
        mk_bundle(), l1_sec, mk_answers(security_related={"type": "noul", "noul": 0.5})
    )
    check(
        "concurrence at P >= 0.40 lets the Layer 1 post fire",
        d["codex_post"] is True and d["codex_concurrence"] is True,
    )
    l1_crit = layer1(
        {
            "files": [{"path": ".env.production", "additions": 1, "deletions": 0}],
            "pr_title": "t",
            "pr_body": "",
            "issue": None,
        }
    )
    d = decide(
        mk_bundle(),
        l1_crit,
        mk_answers(security_related={"type": "noul", "noul": 0.05}),
    )
    check("critical filename posts without concurrence", d["codex_post"] is True)

    # --- G5: dedicated security call state + sheet
    q = security_questions(mk_bundle())
    check(
        "security sheet is exactly the security questions",
        set(q)
        == {"security_related", "security_category", "blast_radius", "secrets_in_text"},
    )
    wf_patch = "@@ -1,3 +1,4 @@\n+permissions:\n+  id-token: write\n"
    sec_bundle = mk_bundle(
        files=[
            {
                "path": ".github/workflows/ci.yml",
                "additions": 2,
                "deletions": 0,
                "patch": wf_patch,
            },
            {
                "path": "src/feature.ts",
                "additions": 9,
                "deletions": 0,
                "patch": "@@ -1 +1 @@\n+const x = 1\n",
            },
        ]
    )
    l1_wf = layer1(sec_bundle)
    st = build_security_state(sec_bundle, l1_wf)
    check(
        "security state carries workflow patches only",
        "id-token: write" in st
        and "const x = 1" not in st
        and len(st.encode("utf-8")) <= STATE_BUDGET + 64,
    )
    big_patch = "\n".join(f"+line {i} " + "x" * 60 for i in range(200))
    cap_bundle = mk_bundle(
        files=[
            {
                "path": ".github/workflows/a.yml",
                "additions": 200,
                "deletions": 0,
                "patch": big_patch,
            },
            {
                "path": ".github/workflows/b.yml",
                "additions": 200,
                "deletions": 0,
                "patch": big_patch,
            },
        ]
    )
    st = build_security_state(cap_bundle, layer1(cap_bundle))
    check(
        "security state stays under the state budget with huge patches",
        len(st.encode("utf-8")) <= STATE_BUDGET + 64,
    )

    # --- G13: standalone comment failure leaves the one-shot
    # unspent (no delivery claimed, error recorded)
    class StandaloneFailGh(RecGh):
        def call(self, method, path, body=None, ok_missing=False):
            if (
                method == "POST"
                and path.endswith("/comments")
                and (body or {}).get("body") == "@codex security review"
            ):
                raise GhError("403: cannot post standalone")
            return super().call(method, path, body, ok_missing)

    auth_hit = {
        "kind": "path",
        "match": "src/auth/login.ts",
        "category": "auth",
        "critical": False,
    }
    d_full = {
        "labels_desired": ["P1", "type:security"],
        "codex_post": True,
        "security_band": "high",
        "p_security_jev": 0.93,
        "blast_radius": 4,
        "security_category": "auth",
        "perf_flag": False,
        "themes": [],
        "effort": None,
        "layer1": {"any": True, "hits": [auth_hit]},
    }
    bundle7 = {
        "repo": "o/r",
        "pr_number": 7,
        "pr_labels": [],
        "issue": None,
        "repo_labels": None,
    }
    gh = StandaloneFailGh()
    out = apply_decision(gh, bundle7, dict(d_full), comments=[])
    check(
        "standalone failure: no delivery claimed, one-shot unspent, error recorded",
        out["codex_posted_now"] is False
        and out["codex_standalone_posted"] is False
        and any("standalone" in e for e in out["errors"]),
    )
    return _c.finish("V22-TEST")


def routing_tests():
    """Review routing: the routing table for all four
    outputs (Codex tier live, security scan, Qodo shadow, check
    depth shadow), the trivial-class boundaries, missing-signal
    fail-toward-run, scan never-skip exclusions, security
    precedence, general-invocation dedupe, and the sticky line."""
    _c = Checker()
    check = _c.check

    plain = make_plain(security_hard=True)

    def mk_bundle(**over):
        over.setdefault("pr_author", "nichm")
        over.setdefault(
            "files",
            [
                {"path": "src/app.ts", "additions": 30, "deletions": 5},
                {"path": "src/util.ts", "additions": 10, "deletions": 2},
                {"path": "src/page.ts", "additions": 8, "deletions": 1},
            ],
        )
        return base_bundle(**over)

    def mk_answers(**over):
        return base_answers(
            {
                "effort": {
                    "type": "choice",
                    "choice": "effort:m",
                    "probabilities": {"effort:m": 0.8},
                },
                "codex_worth": {"type": "score", "score": 2.0},
                "breakage_risk": {"type": "score", "score": 2.0},
                "changes_behavior": {"type": "noul", "noul": 0.9},
                "low_risk": {"type": "noul", "noul": 0.2},
                "perf_risk": {"type": "noul", "noul": 0.1},
            },
            **over,
        )

    def trivial_answers(**over):
        a = {
            "security_related": {"type": "noul", "noul": 0.05},
            "blast_radius": {"type": "score", "score": 0.0},
            "change_type": {
                "type": "choice",
                "choice": "refactor",
                "probabilities": {"refactor": 0.9},
            },
            "priority": {
                "type": "choice",
                "choice": "P3",
                "probabilities": {"P3": 0.8},
            },
            "effort": {
                "type": "choice",
                "choice": "effort:xs",
                "probabilities": {"effort:xs": 0.9},
            },
            "codex_worth": {"type": "score", "score": 0.0},
            "breakage_risk": {"type": "score", "score": 0.0},
            "changes_behavior": {"type": "noul", "noul": 0.02},
            "low_risk": {"type": "noul", "noul": 0.97},
            "perf_risk": {"type": "noul", "noul": 0.0},
        }
        a.update(over)
        return {"answers": a}

    tiny = [{"path": "src/label.ts", "additions": 1, "deletions": 0}]

    # --- default posture: full stack on a normal PR
    d = decide(mk_bundle(), plain, mk_answers())
    r = d["routing"]
    check(
        "routing default is general + run + standard",
        r["codex"] == "general"
        and r["qodo"] == "run"
        and r["checks"] == "standard"
        and r["security_scan"] == "standard"
        and r["trivial"] is False,
    )
    check(
        "routing record carries the signals",
        r["signals"]["diff_lines"] == 56
        and r["signals"]["files_changed"] == 3
        and r["signals"]["p_changes_behavior"] == 0.9
        and r["signals"]["breakage_risk"] == 2,
    )

    # --- the trivial class: the only skip band, all four outputs
    d = decide(mk_bundle(files=tiny), plain, trivial_answers())
    r = d["routing"]
    check(
        "trivial class skips codex, qodo (shadow), checks, scan",
        r["trivial"] is True
        and r["codex"] == "none"
        and r["qodo"] == "would-skip"
        and r["checks"] == "floor-only"
        and r["security_scan"] == "would-skip-standard"
        and r["scan_skip_excluded"] is False,
    )
    # Boundary: 11 diff lines is not trivial (cap is 10). The
    # answers carry worth 0, so the v2.8.0 worth gate, not the
    # general default, is what this PR lands on; Qodo still runs.
    d = decide(
        mk_bundle(files=[{"path": "src/label.ts", "additions": 11, "deletions": 0}]),
        plain,
        trivial_answers(),
    )
    check(
        "trivial boundary: 11 lines not trivial, worth 0 worth-skips",
        d["routing"]["trivial"] is False
        and d["routing"]["codex"] == "worth-skip"
        and d["routing"]["qodo"] == "run",
    )
    # Boundary: P(changes_behavior) at 0.10 is not below the bar.
    d = decide(
        mk_bundle(files=tiny),
        plain,
        trivial_answers(changes_behavior={"type": "noul", "noul": 0.10}),
    )
    check(
        "trivial boundary: behavior P at 0.10 routes to run",
        d["routing"]["trivial"] is False and d["routing"]["qodo"] == "run",
    )
    # Any single upward signal breaks the class: a perf flag.
    d = decide(
        mk_bundle(files=tiny),
        plain,
        trivial_answers(perf_risk={"type": "noul", "noul": 0.85}),
    )
    check(
        "trivial broken by one upward signal (perf)",
        d["routing"]["trivial"] is False
        and d["routing"]["checks"] == "extended"
        and d["routing"]["checks_adds"] == ["perf-checks"],
    )
    # A Layer 1 hit of any kind breaks the class.
    l1_hit = dict(plain, any=True, hits=[{"kind": "path", "match": "src/auth/x.ts"}])
    d = decide(mk_bundle(files=tiny), l1_hit, trivial_answers())
    check(
        "trivial broken by a layer1 hit",
        d["routing"]["trivial"] is False and d["routing"]["qodo"] == "run",
    )

    # --- missing signals fail toward RUN, never toward skip
    # (worth set high so the worth gate is not the decider here:
    # what is under test is the missing behavior signal).
    a = trivial_answers(codex_worth={"type": "score", "score": 2.0})
    del a["answers"]["changes_behavior"]
    d = decide(mk_bundle(files=tiny), plain, a)
    check(
        "missing behavior probability routes to run",
        d["routing"]["trivial"] is False
        and d["routing"]["qodo"] == "run"
        and d["routing"]["codex"] == "general",
    )
    a = trivial_answers()
    del a["answers"]["breakage_risk"]
    d = decide(mk_bundle(files=tiny), plain, a)
    check(
        "missing breakage score routes to run",
        d["routing"]["trivial"] is False and d["routing"]["qodo"] == "run",
    )
    a = trivial_answers()
    del a["answers"]["codex_worth"]
    d = decide(mk_bundle(files=tiny), plain, a)
    check(
        "missing codex_worth routes to run",
        d["routing"]["trivial"] is False and d["routing"]["codex"] == "general",
    )
    # Unknown file class plus a missing score: still run.
    weird = [{"path": "data/blob.weirdext", "additions": 1, "deletions": 0}]
    a = trivial_answers()
    del a["answers"]["breakage_risk"]
    d = decide(mk_bundle(files=weird), plain, a)
    check(
        "unknown file class with missing score routes to run",
        d["routing"]["qodo"] == "run" and d["routing"]["checks"] == "standard",
    )
    # No files at all: the diff stat never loaded, never trivial.
    d = decide(mk_bundle(files=[]), plain, trivial_answers())
    check(
        "empty diff routes to run",
        d["routing"]["trivial"] is False and d["routing"]["qodo"] == "run",
    )
    # Model unavailable: routing still records, reviewers run.
    d = decide(mk_bundle(), plain, None)
    check(
        "abstained run records routing, qodo run",
        d["routing"]["codex"] == "none"
        and d["routing"]["qodo"] == "run"
        and d["routing"]["security_scan"] == "standard",
    )

    # --- gated classes never invoke general Codex
    d = decide(
        mk_bundle(files=[{"path": "docs/x.md", "additions": 40, "deletions": 5}]),
        plain,
        mk_answers(),
    )
    check(
        "docs-only never routes to general",
        d["routing"]["codex"] == "none" and d["routing"]["qodo"] == "would-skip",
    )
    d = decide(
        mk_bundle(
            pr_author="dependabot[bot]",
            files=[{"path": "package.json", "additions": 2, "deletions": 2}],
        ),
        plain,
        trivial_answers(),
    )
    check(
        "dependabot never routes to general, scan not skipped",
        d["routing"]["codex"] == "none"
        and d["routing"]["security_scan"] == "standard"
        and d["routing"]["scan_skip_excluded"] is True,
    )

    # --- security precedence + deep scan
    sec = mk_answers(
        security_related={"type": "noul", "noul": 0.9},
        security_category={
            "type": "choice",
            "choice": "auth",
            "probabilities": {"auth": 0.9},
        },
        blast_radius={"type": "score", "score": 3.4},
    )
    d = decide(mk_bundle(), plain, sec)
    check(
        "security precedence: codex security, scan deep",
        d["codex_post"] is True
        and d["routing"]["codex"] == "security"
        and d["routing"]["security_scan"] == "deep",
    )
    mid = mk_answers(security_related={"type": "noul", "noul": 0.5})
    d = decide(mk_bundle(), plain, mid)
    check(
        "mid band routes scan deep without a security post",
        d["codex_post"] is False
        and d["routing"]["codex"] == "general"
        and d["routing"]["security_scan"] == "deep",
    )
    # Check-depth adds from existing signals.
    d = decide(
        mk_bundle(), plain, mk_answers(breakage_risk={"type": "score", "score": 3.0})
    )
    check(
        "breakage 3 adds the full test suite (shadow)",
        d["routing"]["checks"] == "extended"
        and "full-test-suite" in d["routing"]["checks_adds"],
    )

    # --- the v2.8.0 worth gate on the general Codex tier
    # Below 1.0: worth-skip, recorded with the value; the gate
    # touches Codex only (Qodo and the scan still run).
    d = decide(
        mk_bundle(), plain, mk_answers(codex_worth={"type": "score", "score": 0.5})
    )
    check(
        "worth below 1.0 records worth-skip, qodo and scan still run",
        d["routing"]["codex"] == "worth-skip"
        and "0.5" in d["routing"]["codex_reason"]
        and d["routing"]["signals"]["codex_worth"] == 0.5
        and d["routing"]["qodo"] == "run"
        and d["routing"]["security_scan"] == "standard"
        and d["routing"]["codex_suppressed_reason"] == "none",
    )
    # Just below the line still skips; at the line it invokes.
    d = decide(
        mk_bundle(), plain, mk_answers(codex_worth={"type": "score", "score": 0.99})
    )
    check("worth 0.99 worth-skips", d["routing"]["codex"] == "worth-skip")
    d = decide(
        mk_bundle(), plain, mk_answers(codex_worth={"type": "score", "score": 1.0})
    )
    check("worth exactly 1.0 routes general", d["routing"]["codex"] == "general")
    # (A missing worth routing to general is covered above by
    # "missing codex_worth routes to run": the gate fails toward
    # running, never toward skipping.)
    # Security precedence beats the gate: a low-worth PR whose
    # post rule fires still routes security, never worth-skip.
    sec_low = mk_answers(
        security_related={"type": "noul", "noul": 0.9},
        security_category={
            "type": "choice",
            "choice": "auth",
            "probabilities": {"auth": 0.9},
        },
        blast_radius={"type": "score", "score": 3.4},
        codex_worth={"type": "score", "score": 0.0},
    )
    d = decide(mk_bundle(), plain, sec_low)
    check(
        "security precedence over the worth gate",
        d["codex_post"] is True and d["routing"]["codex"] == "security",
    )
    # Gated classes beat the gate too: docs-only with low worth
    # is still the gated outcome, not worth-skip.
    d = decide(
        mk_bundle(files=[{"path": "docs/x.md", "additions": 40, "deletions": 5}]),
        plain,
        mk_answers(codex_worth={"type": "score", "score": 0.0}),
    )
    check(
        "gated class beats the worth gate",
        d["routing"]["codex"] == "none"
        and "gated class" in d["routing"]["codex_reason"],
    )
    # A pre-2.8.0 routing record (no worth-skip outcome, no
    # suppression field) renders byte-identical to its v2.7.0
    # routing line.
    legacy_routing = {
        "codex": "general",
        "security_scan": "standard",
        "qodo": "run",
        "checks": "standard",
        "checks_adds": [],
    }
    check(
        "pre-2.8.0 routing record renders byte-identical",
        routing_line(legacy_routing)
        == "🧭 Routing: Codex **general** (live) · security scan standard"
        " · Qodo run (shadow) · checks standard (shadow)",
    )

    # --- scan never-skip exclusions beat the trivial class
    for path, label in [
        ("package.json", "manifest"),
        ("bun.lock", "lockfile"),
        (".github/workflows/ci.yml", "workflow"),
        ("web/action.yml", "action definition"),
        (".env.example", "env-adjacent"),
        ("scripts/install.sh", "install script"),
    ]:
        d = decide(
            mk_bundle(files=[{"path": path, "additions": 1, "deletions": 0}]),
            plain,
            trivial_answers(),
        )
        check(
            f"scan never-skip: {label}",
            d["routing"]["scan_skip_excluded"] is True
            and d["routing"]["security_scan"] == "standard",
        )

    # --- sticky: routing line present only with a routing record
    state0 = {
        "pr_applied": [],
        "issue_applied": [],
        "issue_number": None,
        "codex_posted": False,
        "codex_standalone_posted": False,
        "codex_general_posted": False,
        "runs": 0,
    }
    body = marker_body(state0, d, [], [], False)
    check(
        "sticky shows the routing line",
        "🧭 Routing:" in body and "security scan" in body,
    )
    d = decide(
        mk_bundle(), plain, mk_answers(codex_worth={"type": "score", "score": 0.5})
    )
    body = marker_body(state0, d, [], [], False)
    check(
        "sticky routing line names worth-skip",
        "Codex **worth-skip** (live)" in body,
    )
    legacy_d = {k: v for k, v in d.items() if k != "routing"}
    body = marker_body(state0, legacy_d, [], [], False)
    check(
        "sticky without routing record has no routing line", "🧭 Routing:" not in body
    )

    # --- apply: the general invocation, dedupe, precedence
    abundle = {"repo": "o/r", "pr_number": 7, "pr_labels": [], "issue": None}
    d_gen = decide(mk_bundle(), plain, mk_answers())
    gh = FakeGh2(comments=[])
    out = apply_decision(gh, abundle, dict(d_gen))
    bodies = [(p.get("body") or "") for p in gh.comment_posts]
    check(
        "general invocation posts @codex review once",
        out["codex_general_posted_now"] is True
        and bodies.count("@codex review") == 1
        and '"codex_general_posted":true' in bodies[-1]
        and '"routing"' in bodies[-1]
        and '"codex_suppressed_reason":"none"' in bodies[-1]
        and "💬 Codex general review" in bodies[-1],
    )
    # Worth-skip at apply: no post of any kind, nothing claimed.
    d_worth = decide(
        mk_bundle(), plain, mk_answers(codex_worth={"type": "score", "score": 0.5})
    )
    gh = FakeGh2(comments=[])
    out = apply_decision(gh, abundle, dict(d_worth))
    bodies = [(p.get("body") or "") for p in gh.comment_posts]
    check(
        "worth-skip posts nothing at apply",
        out["codex_general_posted_now"] is False
        and out["codex_posted_now"] is False
        and "@codex review" not in bodies
        and '"codex":"worth-skip"' in bodies[-1],
    )
    # Second run: the persisted flag dedupes, no repost.
    state_done = {
        "pr_applied": [],
        "issue_applied": [],
        "issue_number": None,
        "codex_posted": False,
        "codex_standalone_posted": False,
        "codex_general_posted": True,
        "runs": 1,
    }
    gh = FakeGh2(comments=[marker_comment(state_done)])
    out = apply_decision(gh, abundle, dict(d_gen))
    bodies = [(p.get("body") or "") for p in gh.comment_posts]
    check(
        "general dedupe: second run does not repost",
        out["codex_general_posted_now"] is False and "@codex review" not in bodies,
    )
    check(
        "suppression reason recorded: already-posted",
        d_gen["routing"]["codex_suppressed_reason"] == "already-posted",
    )
    # A human @codex review mention dedupes too.
    gh = FakeGh2(comments=[{"user": {"login": "nichm"}, "body": "@codex review"}])
    out = apply_decision(gh, abundle, dict(d_gen))
    check(
        "human @codex review mention dedupes",
        out["codex_general_posted_now"] is False,
    )
    check(
        "suppression reason recorded: human-mention",
        d_gen["routing"]["codex_suppressed_reason"] == "human-mention",
    )
    # An existing Codex review (auto-review still on) is not doubled.
    codex_summary = [
        {
            "user": {"login": "chatgpt-codex-connector[bot]"},
            "body": (
                "<!-- codex-pull-request-review-summary -->\n"
                "<!-- codex-review-state:v1 {} -->\n"
                'Comment "@codex review" or "@codex security review".'
            ),
        }
    ]
    d_gen2 = decide(mk_bundle(), plain, mk_answers())
    gh = FakeGh2(comments=codex_summary)
    out = apply_decision(gh, abundle, d_gen2)
    bodies = [(p.get("body") or "") for p in gh.comment_posts]
    check(
        "existing codex review is not doubled",
        out["codex_general_posted_now"] is False
        and d_gen2["codex_general_existing_review"] is True,
    )
    check(
        "suppression reason recorded: existing-review",
        '"codex_suppressed_reason":"existing-review"' in bodies[-1],
    )
    # Security precedence at apply: only the security standalone.
    d_sec = decide(mk_bundle(), plain, sec)
    gh = FakeGh2(comments=[])
    out = apply_decision(gh, abundle, dict(d_sec))
    bodies = [(p.get("body") or "") for p in gh.comment_posts]
    check(
        "security precedence at apply: no general post",
        out["codex_posted_now"] is True
        and out["codex_general_posted_now"] is False
        and bodies[0] == "@codex security review"
        and "@codex review" not in bodies,
    )
    # Malformed marker: no crash, routing still recorded, and an
    # existing human mention still dedupes the general post.
    bad = [
        {"user": {"login": "github-actions[bot]"}, "body": "<!-- jev-tag:v1 {no} -->"}
    ]
    gh = FakeGh2(comments=bad)
    out = apply_decision(gh, abundle, dict(d_gen))
    check(
        "malformed marker: apply proceeds, general posts",
        out["codex_general_posted_now"] is True and out["errors"] == [],
    )
    gh = FakeGh2(comments=bad + [{"user": {"login": "nichm"}, "body": "@codex review"}])
    out = apply_decision(gh, abundle, dict(d_gen))
    check(
        "malformed marker plus human mention: no double post",
        out["codex_general_posted_now"] is False,
    )

    # --- bare GitHub defaults are not specialties
    # (pr-agent-settings 38, fixed in this release).
    defaults = [
        {"name": n, "description": ""}
        for n in ("bug", "documentation", "duplicate", "enhancement", "question")
    ] + [{"name": "area:dashboard", "description": "Dashboard UI"}]
    check(
        "bare github defaults excluded from specialties",
        set(repo_specialties(defaults)) == {"area:dashboard"},
    )

    # --- transport validation (issue 13): malformed Decisions
    # answers raise JevError at the boundary, so the run abstains
    # instead of deciding on corrupt scores.
    import urllib.request

    from core.questions import QUESTIONS
    from transport.api import _call_jev_once

    class FakeResp:
        def __init__(self, text):
            self.text = text

        def read(self):
            return self.text.encode("utf-8")

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    real_urlopen = urllib.request.urlopen

    def call_with(text):
        urllib.request.urlopen = lambda req, timeout=0: FakeResp(text)
        try:
            return _call_jev_once("state", "key", QUESTIONS, 1)
        finally:
            urllib.request.urlopen = real_urlopen

    def raises_jev(text):
        try:
            call_with(text)
            return False
        except JevError:
            return True

    good = json.dumps(
        {
            "answers": {
                "security_related": {"type": "noul", "noul": 0.1},
                "blast_radius": {"type": "score", "score": 2.0},
                "change_type": {
                    "type": "choice",
                    "choice": "bug",
                    "probabilities": {"bug": 0.9},
                },
            }
        }
    )
    check("validation accepts a well-formed response", bool(call_with(good)["answers"]))
    check(
        "validation rejects a string probability",
        raises_jev(
            '{"answers": {"security_related": {"type": "noul", "noul": "0.9"}}}'
        ),
    )
    check(
        "validation rejects an out-of-range probability",
        raises_jev('{"answers": {"security_related": {"type": "noul", "noul": 1.5}}}'),
    )
    check(
        "validation rejects a missing value key",
        raises_jev('{"answers": {"security_related": {"type": "noul"}}}'),
    )
    check(
        "validation rejects NaN",
        raises_jev('{"answers": {"security_related": {"type": "noul", "noul": NaN}}}'),
    )
    check(
        "validation rejects Infinity",
        raises_jev(
            '{"answers": {"security_related": {"type": "noul", "noul": Infinity}}}'
        ),
    )
    check(
        "validation rejects answers as a list",
        raises_jev('{"answers": [1, 2]}'),
    )
    check(
        "validation rejects an out-of-range score",
        raises_jev('{"answers": {"blast_radius": {"type": "score", "score": 99}}}'),
    )
    check(
        "validation rejects an out-of-range choice probability",
        raises_jev(
            '{"answers": {"change_type": {"type": "choice", "choice": "bug",'
            ' "probabilities": {"bug": 2.0}}}}'
        ),
    )
    return _c.finish("V27-TEST")


def error_class_tests():
    """v2.7.1: the abstention error class (key-missing versus
    model-unavailable) reaches the marker and, for key-missing
    only, the sticky wording. Instrumentation only."""
    _c = Checker()
    check = _c.check
    plain = make_plain()
    state0 = {
        "pr_applied": [],
        "issue_applied": [],
        "issue_number": None,
        "codex_posted": False,
        "codex_standalone_posted": False,
        "codex_general_posted": False,
        "runs": 0,
    }

    def marker_state(body):
        _, st = find_marker([{"user": {"login": "github-actions[bot]"}, "body": body}])
        return st

    # --- the classifier: only the key error is key-missing
    check(
        "classifier: key error is key-missing",
        classify_jev_error(JevError("OPENROUTER_API_KEY is not set")) == "key-missing",
    )
    check(
        "classifier: provider failure is model-unavailable",
        classify_jev_error(JevError("Jev HTTP 503")) == "model-unavailable"
        and classify_jev_error(JevError("Jev call failed: boom"))
        == "model-unavailable",
    )
    check("classifier: no error is no class", classify_jev_error(None) is None)
    try:
        call_jev("state", None, {})
        raised = None
    except JevError as exc:
        raised = classify_jev_error(exc)
    check("call_jev with no key raises the key-missing class", raised == "key-missing")

    # --- decide carries the class on abstentions only
    d_key = decide(base_bundle(), plain, None, jev_error_class="key-missing")
    check(
        "key-missing abstention: decide carries key-missing",
        d_key["abstained"] is True and d_key["jev_error_class"] == "key-missing",
    )
    d_prov = decide(base_bundle(), plain, None, jev_error_class="model-unavailable")
    check(
        "provider abstention: decide carries model-unavailable",
        d_prov["jev_error_class"] == "model-unavailable",
    )
    d_default = decide(base_bundle(), plain, None)
    check(
        "unclassified abstention defaults to model-unavailable",
        d_default["jev_error_class"] == "model-unavailable",
    )
    d_ok = decide(base_bundle(), plain, base_answers())
    check(
        "healthy run: decide carries no error class",
        d_ok["jev_error_class"] is None,
    )

    # --- sticky wording: key-missing says so on both lines
    body_key = marker_body(state0, d_key, [], [], False)
    check(
        "key-missing verdict line names the missing key",
        "⚪ **Jev: no verdict · OpenRouter key is not set for this repo**" in body_key
        and "model unavailable" not in body_key,
    )
    check(
        "key-missing warning line names the missing key",
        "**OpenRouter key is not set:**" in body_key
        and "the OpenRouter key is not set for this repo" in body_key
        and "Model unavailable" not in body_key,
    )
    body_prov = marker_body(state0, d_prov, [], [], False)
    body_default = marker_body(state0, d_default, [], [], False)
    check(
        "provider abstention keeps the old wording byte-identical",
        body_prov == body_default
        and "⚪ **Jev: no verdict · model unavailable**" in body_prov
        and "**Model unavailable:** Jev did not answer after retries" in body_prov,
    )

    # --- apply persists the class in the marker, set-or-clear
    abundle = {"repo": "o/r", "pr_number": 7, "pr_labels": [], "issue": None}
    gh = FakeGh2(comments=[])
    apply_decision(gh, abundle, dict(d_key))
    st = marker_state(gh.comment_posts[-1]["body"])
    check(
        "marker carries jev_error_class key-missing",
        st.get("jev_error_class") == "key-missing",
    )
    gh = FakeGh2(comments=[])
    apply_decision(gh, abundle, dict(d_prov))
    st = marker_state(gh.comment_posts[-1]["body"])
    check(
        "marker carries jev_error_class model-unavailable",
        st.get("jev_error_class") == "model-unavailable",
    )
    gh = FakeGh2(comments=[])
    apply_decision(gh, abundle, dict(d_ok))
    posted = [p.get("body") or "" for p in gh.comment_posts]
    check(
        "healthy run marker has no jev_error_class key",
        all("jev_error_class" not in marker_state(b) for b in posted if b),
    )

    # --- rerun set-or-clear: a healthy decision clears the stale
    # class a key-missing abstention left in the marker
    class PatchGh(FakeGh2):
        def __init__(self, **kw):
            super().__init__(**kw)
            self.patches = []

        def call(self, method, path, body=None, ok_missing=False):
            if method == "PATCH":
                self.patches.append(body)
                return {}
            return super().call(method, path, body, ok_missing)

    prior = dict(state0, runs=1, jev_error_class="key-missing")
    gh_r = PatchGh(comments=[marker_comment(prior)])
    apply_decision(gh_r, abundle, dict(d_ok))
    st_r = marker_state(gh_r.patches[0]["body"])
    check(
        "rerun healthy decision clears stale jev_error_class",
        "jev_error_class" not in st_r,
    )
    return _c.finish("V271-TEST")


if __name__ == "__main__":
    # Run EVERY suite and aggregate: the old `or` chain silently
    # skipped later suites whenever an early one failed (plan
    # finding, fixed in v2.2.0).
    results = [
        self_test(),
        apply_tests(),
        restyle_labels_tests(),
        codex_mention_tests(),
        gates_escalation_tests(),
        routing_tests(),
        error_class_tests(),
    ]
    sys.exit(1 if any(results) else 0)
