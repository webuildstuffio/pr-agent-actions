#!/usr/bin/env python3
"""Offline self-test for the Jev v2.4.1 instrumentation bump:
the marker persists p_owner_decision, p_owner_mustdo and
p_perf_risk (winner probabilities decide() already computed),
exactly as v2.4.0 persisted effort_p / effort_margin. Zero
behaviour change is the claim under test: the bars act on the
same values as before, the fields live only in the hidden
marker, and the rendered sticky is byte-identical for inputs
that differ only in sub-bar probability values.
Run: python3 jev_v241_test.py, exits non-zero on FAIL."""

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from jev_lib import VERSION, decide
from jev_marker import MARKER_RE, find_marker
from jev_tag import apply_decision
from jev_tag_test import FakeGh2, marker_comment


def parse_marker(body):
    m = MARKER_RE.search(body or "")
    return json.loads(m.group(1)) if m else None


def visible(body):
    """The rendered sticky: everything after the marker line."""
    return body.split("-->\n", 1)[1]


def v241_tests():
    ok = True

    def check(name, cond):
        nonlocal ok
        print(("PASS " if cond else "FAIL ") + name)
        ok = ok and bool(cond)

    plain = {
        "hits": [],
        "any": False,
        "critical": False,
        "categories": [],
        "hard": False,
        "security_hard": False,
    }

    def mk_bundle(**over):
        b = {"repo": "o/r", "pr_number": 7, "pr_labels": [], "issue": None}
        b.update(over)
        return b

    def mk_answers(**over):
        a = {
            "security_related": {"type": "noul", "noul": 0.1},
            "security_category": {
                "type": "choice",
                "choice": "none",
                "probabilities": {"none": 0.9},
            },
            "blast_radius": {"type": "score", "score": 1.0},
            "change_type": {
                "type": "choice",
                "choice": "feature",
                "probabilities": {"feature": 0.9},
            },
            "priority": {
                "type": "choice",
                "choice": "P2",
                "probabilities": {"P2": 0.8},
            },
            "codex_worth": {"type": "score", "score": 1.0},
        }
        a.update(over)
        return {"answers": a}

    def full_bundle():
        return {
            "repo": "webuildstuffio/x",
            "pr_number": 3,
            "pr_title": "t",
            "pr_body": "",
            "pr_author": "a",
            "pr_labels": [],
            "files": [{"path": "src/lib/x.ts", "additions": 5, "deletions": 5}],
            "issue": None,
            "tier": "flagship",
            "readme": "",
            "agents": "",
            "repo_labels": None,
        }

    def base_d(**over):
        d = {
            "labels_desired": [],
            "codex_post": False,
            "security_band": "low",
            "p_security_jev": 0.1,
            "layer1": plain,
            "ship_tier": None,
            "review_level": 1,
            "effort_p": None,
            "effort_margin": None,
            "p_owner_decision": None,
            "p_owner_mustdo": None,
            "p_perf_risk": None,
            "escalation": {},
        }
        d.update(over)
        return d

    # --- version
    check("version is 2.5.0", VERSION == "2.5.0")

    # --- decide() exposes the three probabilities
    d = decide(
        full_bundle(),
        plain,
        mk_answers(
            owner_decision={"type": "noul", "noul": 0.42},
            owner_mustdo={"type": "noul", "noul": 0.07},
            perf_risk={"type": "noul", "noul": 0.66},
        ),
    )
    check("decide passes through p_owner_decision", d["p_owner_decision"] == 0.42)
    check("decide passes through p_owner_mustdo", d["p_owner_mustdo"] == 0.07)
    check("decide passes through p_perf_risk", d["p_perf_risk"] == 0.66)

    # --- unanswered questions record None, never a synthetic 0.0
    d0 = decide(full_bundle(), plain, mk_answers())
    check("unanswered owner_decision records None", d0["p_owner_decision"] is None)
    check("unanswered owner_mustdo records None", d0["p_owner_mustdo"] is None)
    check("unanswered perf_risk records None", d0["p_perf_risk"] is None)
    d_bad = decide(
        full_bundle(),
        plain,
        mk_answers(
            owner_decision={"type": "noul", "noul": "high"},
            perf_risk={"type": "noul", "noul": "high"},
        ),
    )
    check(
        "non-numeric noul records None",
        d_bad["p_owner_decision"] is None and d_bad["p_perf_risk"] is None,
    )

    # --- the bars act exactly as before (zero behaviour change)
    d_hi = decide(
        full_bundle(),
        plain,
        mk_answers(
            owner_decision={"type": "noul", "noul": 0.95},
            owner_mustdo={"type": "noul", "noul": 0.92},
            perf_risk={"type": "noul", "noul": 0.75},
        ),
    )
    check(
        "owner bar still fires at 0.90+",
        d_hi["owner_labels"] == ["owner-decision", "owner-mustdo"],
    )
    check(
        "perf bar still flags at 0.70+",
        d_hi["perf_flag"] is True and d_hi["issue_extra_labels"] == ["performance"],
    )
    d_sub = decide(
        full_bundle(),
        plain,
        mk_answers(
            owner_decision={"type": "noul", "noul": 0.85},
            perf_risk={"type": "noul", "noul": 0.65},
        ),
    )
    check(
        "sub-bar values still fire nothing",
        d_sub["owner_labels"] == [] and d_sub["perf_flag"] is False,
    )

    # --- apply persists the three fields in the marker, rounded
    # (perf_flag makes the run show-worthy, so a sticky posts)
    gh = FakeGh2()
    apply_decision(
        gh,
        mk_bundle(),
        base_d(
            p_owner_decision=0.9876,
            p_owner_mustdo=0.1234,
            p_perf_risk=0.75,
            perf_flag=True,
        ),
    )
    body = gh.comment_posts[0]["body"]
    state = parse_marker(body)
    check(
        "marker carries p_owner_decision rounded to 3",
        state["p_owner_decision"] == 0.988,
    )
    check(
        "marker carries p_owner_mustdo rounded to 3", state["p_owner_mustdo"] == 0.123
    )
    check("marker carries p_perf_risk", state["p_perf_risk"] == 0.75)
    check("sticky footer renders jev-tag v2.5.0", "jev-tag v2.5.0" in body)

    # --- apply with no values leaves the fields absent
    # (user_impact makes the run show-worthy, so a sticky posts)
    gh_none = FakeGh2()
    apply_decision(gh_none, mk_bundle(), base_d(user_impact="visible"))
    state_none = parse_marker(gh_none.comment_posts[0]["body"])
    check(
        "no values: all three fields absent from the marker",
        all(
            k not in state_none
            for k in ("p_owner_decision", "p_owner_mustdo", "p_perf_risk")
        ),
    )

    # --- rerun set-or-clear: stale values never mix decisions
    class PatchGh(FakeGh2):
        """FakeGh2 + records PATCHed sticky bodies too."""

        def __init__(self, **kw):
            super().__init__(**kw)
            self.patches = []

        def call(self, method, path, body=None, ok_missing=False):
            if method == "PATCH":
                self.patches.append(body)
                return {}
            return super().call(method, path, body, ok_missing)

    prior = {
        "pr_applied": [],
        "issue_applied": [],
        "codex_posted": False,
        "codex_standalone_posted": False,
        "runs": 1,
        "p_owner_decision": 0.9,
        "p_owner_mustdo": 0.8,
        "p_perf_risk": 0.7,
    }
    gh_r = PatchGh(comments=[marker_comment(prior)])
    apply_decision(gh_r, mk_bundle(), base_d(p_owner_decision=0.5))
    state_r = parse_marker(gh_r.patches[0]["body"])
    check(
        "rerun updates the value the new decision carries",
        state_r["p_owner_decision"] == 0.5,
    )
    check(
        "rerun clears stale p_owner_mustdo and p_perf_risk",
        "p_owner_mustdo" not in state_r and "p_perf_risk" not in state_r,
    )

    # --- a legacy (pre-v2.4.1) marker still parses, fields absent
    legacy = {"pr_applied": [], "issue_applied": [], "codex_posted": False, "runs": 3}
    _, parsed = find_marker([marker_comment(legacy)])
    check(
        "legacy marker parses unchanged",
        parsed["runs"] == 3 and "p_perf_risk" not in parsed,
    )

    # --- the rendered sticky is byte-identical for inputs that
    # differ only in sub-bar probability values
    gh_a, gh_b = FakeGh2(), FakeGh2()
    apply_decision(
        gh_a,
        mk_bundle(),
        base_d(p_owner_decision=0.31, p_perf_risk=0.21, user_impact="visible"),
    )
    apply_decision(
        gh_b,
        mk_bundle(),
        base_d(p_owner_decision=0.52, p_perf_risk=0.43, user_impact="visible"),
    )
    body_a = gh_a.comment_posts[0]["body"]
    body_b = gh_b.comment_posts[0]["body"]
    check(
        "visible sticky byte-identical across sub-bar values",
        visible(body_a) == visible(body_b),
    )
    check(
        "the markers do carry the different values",
        parse_marker(body_a)["p_owner_decision"] == 0.31
        and parse_marker(body_b)["p_owner_decision"] == 0.52,
    )
    check(
        "field names never render in the visible sticky",
        all(
            k not in visible(body_a)
            for k in ("p_owner_decision", "p_owner_mustdo", "p_perf_risk")
        ),
    )

    print("V241-TEST " + ("OK" if ok else "FAILED"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(v241_tests())
