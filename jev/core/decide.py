#!/usr/bin/env python3
"""decide(): turn rule hits plus model probabilities into labels.

Thresholds the full distribution, applies the security warrant
gate, clamps priority by repo tier, derives the ship tier and
review level, and groups same-wave PRs. No I/O.
Python 3 standard library only."""

import re

# Re-exports: run.py and the tests import these from here.
from timeparse import parse_ts

from core.rules import (
    DEP_MANIFESTS,
    LOCK_BASENAMES,
    SCHEMA_EFFORTS,
    SCHEMA_PRIORITIES,
    SCHEMA_THEMES,
    SCHEMA_TYPES,
    SEC_CATEGORIES,
    SPECIALTY_CAP,
    SPECIALTY_MIN,
    docs_only,
    repo_specialties,
    test_gap,
)

OWNER_LABEL_MIN = 0.90  # noul needed for owner-decision / -mustdo
THEME_MIN = 0.30  # min choice probability per applied theme
TYPE_SECOND_MIN = 0.30  # min probability for a secondary type:*
EFFORT_MIN = 0.60  # min probability to apply an effort label
SEC_HIGH = 0.80  # P(security) high band
SEC_MID = 0.40  # P(security) mid band

# Step version (the marker schema stays jev-tag:v1).
# History: jev/README.md, Version history.
VERSION = "2.8.0"

CLAUDE_ESCALATION_MODE = "record-only"
CLAUDE_ESCALATION_COMMENT = (
    "@claude please do a deep review of this pull request. "
    "Review only: post your findings as a PR review. "
    "Do not push commits and do not open pull requests."
)
CLAUDE_ESCALATION_MIN_LINES = 400  # gate: large diff by changed lines...
CLAUDE_ESCALATION_MIN_FILES = 15  # ...or by file count

PERF_FLAG_MIN = 0.70  # P(perf risk) at/above this flags the PR

# Review routing (v2.7.0): which reviewers and optional checks a
# PR gets, decided from the scores above plus Layer 1 facts. No
# new questions: every input already exists. Posture: the
# reviewers are cheap, so the default is RUN; the only skip band
# is the trivial class below, where EVERY signal must be present
# and agree low. A missing signal can never make a PR trivial.
# Calibration (judged corpora v5-v7, 597 PRs): the subset of
# this class the corpora can express (breakage 0, no behavior
# change, low band, P(security) <= 0.10) is 28/597 (4.7%) with
# zero judged-bad outcomes; the full conjunction below is
# narrower. Security deep route (band mid/high or a post):
# zero misses on all 39 security ground-truth PRs in 597.
ROUTE_TRIVIAL_MAX_LINES = 10  # one-liner class: total diff lines
ROUTE_TRIVIAL_MAX_FILES = 2
ROUTE_TRIVIAL_MAX_BEHAVIOR_P = 0.10  # P(changes_behavior) below
ROUTE_TRIVIAL_MIN_LOW_RISK_P = 0.90  # P(low_risk) at/above
ROUTE_TRIVIAL_MAX_WORTH = 1  # codex_worth score at/below
ROUTE_TRIVIAL_EFFORT = "effort:xs"  # lowest effort band only
# Worth gate on the general Codex tier (v2.8.0): the general
# invocation fires only when codex_worth is present and at/above
# this line; below it the PR records worth-skip and Jev posts
# nothing. A MISSING worth still routes to general: a missing
# signal fails toward running, never toward skipping. Evidence
# (single-window validation, Dec 15 recheck window, 227
# general-routed PRs, finding PRs judged one by one): at 1.0 the
# gate keeps 150 posts, cuts 77 (34%), and misses exactly 1
# judged real catch; at 0.5 it cuts 22% and misses none; at 2.0
# it cuts 83% but misses 14 (rejected). Ships as a validated
# starting band, not calibrated; the next recheck re-judges it.
ROUTE_GENERAL_MIN_WORTH = 1.0  # codex_worth at/above routes general
ISSUE_READY_LOW_MAX = 0.40  # P(issue ready) below this flags the issue
USER_IMPACT_MIN = 0.50  # min choice probability to act on impact
# The user-facing matcher and the comment-text builders live in
# output/sticky.py (presentation); decide() consumes the caller's
# precomputed bundle["user_facing_label"] instead.


def top_choice(answer):
    """(winner, probability) from a choice answer, defensively."""
    if not isinstance(answer, dict):
        return None, 0.0
    probs = answer.get("probabilities") or {}
    winner = answer.get("choice")
    if winner in probs:
        return winner, float(probs[winner])
    if probs:
        winner = max(probs, key=lambda k: probs[k])
        return winner, float(probs[winner])
    return winner, 0.0


def _answer(answers, key):
    """The answer dict for key, or None when absent or not a dict."""
    a = answers.get(key)
    return a if isinstance(a, dict) else None


def _noul(answers, key):
    """The answer's noul probability, or None when unanswered."""
    a = _answer(answers, key)
    return a.get("noul") if a is not None else None


def _noul_p(answers, key):
    """The answer's noul as a float, or None when absent or non-numeric."""
    v = _noul(answers, key)
    return float(v) if isinstance(v, (int, float)) else None


def _score(answers, key):
    """The answer's raw score, or None when unanswered."""
    a = _answer(answers, key)
    return a.get("score") if a is not None else None


def clamp_priority(raw_idx, tier, l1, band):
    """Apply tier caps/floors. Index: 0=P0 (highest) .. 4=P4."""
    idx = raw_idx
    security = band in ("high", "mid")
    # P0 only for Layer-1-critical signals on flagship/active.
    if not (l1["critical"] and tier in ("flagship", "active")):
        idx = max(idx, 1)
    if tier == "casual":
        cap = 1 if (security and l1["any"]) or l1["critical"] else 2
        idx = max(idx, cap)
    elif tier == "dormant":
        idx = max(idx, 3 if security else 4)
    return min(max(idx, 0), 4)


def decide(bundle, l1, jev, prior=None, jev_error_class=None):
    """Combine Layer 1 + Jev answers into a label decision record.

    `prior` is the step's own persisted marker state (apply mode): a
    type:security label the step itself applied earlier is in it, and
    must not be mistaken for a human security floor on re-runs.

    `jev_error_class` is the classified terminal error from the
    caller when the model call failed (v2.7.1, instrumentation
    only): "key-missing" or "model-unavailable". An abstention
    with no class supplied defaults to "model-unavailable", the
    pre-v2.7.1 reading of every abstention. A healthy run carries
    no class. The class changes no decision below."""
    answers = (jev or {}).get("answers") or {}
    tier = bundle["tier"]
    d = {
        "repo": bundle["repo"],
        "pr": bundle["pr_number"],
        "issue": (bundle["issue"] or {}).get("number"),
        "tier": tier,
        "layer1": l1,
        "jev_ok": jev is not None,
        "jev_usage": (jev or {}).get("usage"),
        "jev_model": (jev or {}).get("model"),
        "answers": answers,
    }
    # v2.7.1: the abstention's error class, recorded so the marker
    # and the sticky can tell a missing OpenRouter key apart from
    # a provider failure. Present only on abstentions.
    if jev is None:
        d["jev_error_class"] = (
            jev_error_class
            if jev_error_class in ("key-missing", "model-unavailable")
            else "model-unavailable"
        )
    else:
        d["jev_error_class"] = None

    # --- security band
    # A human-applied type:security on the PR or its linked issue is a
    # deterministic security floor: Jev must never downgrade it, so it
    # bands like a Layer 1 hit even when Jev is low or unavailable.
    # Labels the step itself applied (in `prior`) do not count, or a
    # mid-band self-application would self-escalate on the next run.
    def self_applied(scope):
        if not prior:
            return set()
        return set(prior.get(scope) or [])

    human_sec = "type:security" in bundle[
        "pr_labels"
    ] and "type:security" not in self_applied("pr_applied")
    if bundle["issue"] and "type:security" in bundle["issue"]["labels"]:
        same_issue = prior and prior.get("issue_number") == bundle["issue"]["number"]
        if not (same_issue and "type:security" in self_applied("issue_applied")):
            human_sec = True
    d["human_security_label"] = human_sec
    p_sec = _noul(answers, "security_related")
    d["p_security_jev"] = p_sec
    blast = None
    s = _score(answers, "blast_radius")
    if isinstance(s, (int, float)):
        blast = round(float(s)) + 1  # levels 0-4 -> radius 1-5
    d["blast_radius"] = blast
    secrets_txt = _noul(answers, "secrets_in_text")
    d["p_secrets_in_text"] = secrets_txt
    l1_hard = bool(l1.get("hard"))
    d["layer1_hard"] = l1_hard
    # Security decisions key off security_hard, not any hard hit:
    # a tech-only data-PII hit (d1 / migration / .sql) is evidence
    # for Jev but must not band, warrant or post on its own
    # (folio-app #3118). Fixtures built before security_hard
    # existed fall back to hard.
    l1_sec = bool(l1.get("security_hard", l1.get("hard")))
    d["layer1_security_hard"] = l1_sec
    # v2.2.0 docs-only gate: when every changed file is prose and
    # no pasted-secret detection fires, the MODEL route alone can
    # neither band the PR nor warrant the security type nor post
    # Codex: prose ABOUT security practices, baselines, or review
    # policy is not a security change (7 of the 20 residual healthy
    # errors in the 2026-11-04 dive, one replicated docs family
    # stamped at P 0.60-0.77). Layer 1 and human warrants are
    # deterministic and unaffected.
    docs_gate = (
        bool(docs_only(bundle))
        and not l1["critical"]
        and not (secrets_txt is not None and secrets_txt >= SEC_HIGH)
    )
    d["docs_only_gate"] = docs_gate
    model_bands = not docs_gate
    if l1_sec or human_sec or (model_bands and p_sec is not None and p_sec >= SEC_HIGH):
        band = "high"
    elif model_bands and (
        (p_sec is not None and p_sec >= SEC_MID)
        or (secrets_txt is not None and secrets_txt >= SEC_HIGH)
    ):
        band = "mid"
    elif p_sec is not None:
        band = "low"
    else:
        band = "unknown"
    d["security_band"] = band
    cat, _ = top_choice(answers.get("security_category"))
    d["security_category"] = cat if cat in SEC_CATEGORIES else None
    # The Codex post (v2.2.0): the pre-2.2.0 rule fired on ANY
    # security-hard Layer 1 hit alone, which is where the false
    # positives concentrated (healthy trigger precision 58.0%).
    # The post now requires MODEL CONCURRENCE: the (dedicated
    # security call's) P(security) at SEC_MID or more, on top of a
    # post route (Layer 1 security hit, high P, or mid P with
    # blast >= 4). A critical-filename hit (.env, key material)
    # posts without concurrence: deterministic, model-independent.
    # The human-label floor raises the band for labels, but does
    # not post on its own, and must never suppress an escalation
    # Jev earned.
    concurrence = p_sec is not None and p_sec >= SEC_MID
    d["codex_concurrence"] = bool(concurrence)
    post_route = (
        l1_sec
        or (p_sec is not None and p_sec >= SEC_HIGH)
        or (p_sec is not None and p_sec >= SEC_MID and blast is not None and blast >= 4)
    )
    if docs_gate:
        # Under the docs gate only the deterministic route remains.
        post_route = l1_sec
    codex_post = bool((post_route and concurrence) or l1["critical"])
    d["codex_post"] = codex_post
    # The security TYPE needs its own warrant, stricter than the
    # band. It comes from exactly two sources: (a) a Layer 1
    # SECURITY hard PATH hit (or the human-label floor), or (b)
    # Jev's own verdict with category agreement: a
    # mid-band-or-higher probability whose own security_category
    # answer is a real category, not "none". A bare mid-band
    # probability with category "none" (folio-app #3109) applied
    # type:security to a non-security PR in apply mode, and the
    # type then cascaded into the flagship priority floor. Jev's
    # secrets_in_text at high is a direct detection of pasted
    # secret material and also warrants.
    # v2.4.0 adds source (c): a fired Codex post. The post rule is
    # the stricter gate (route + concurrence, or a critical hit),
    # so a PR that earns a security review carries the type: the
    # pre-2.4.0 split escalated torontocrimescore.com #437/#439/
    # #449 (SigV4 signing and XSS fixes at P 0.43-0.82, category
    # "none") without stamping them. Replay over the combined
    # judged corpora (538 rows): 4 escalated-but-unstamped rows,
    # 3 warranted (the Toronto three), 1 not (an escalation judges
    # already scored a false post). This is NOT the concurrence-
    # on-the-label rule simulated net-negative in v2.2.0 (that one
    # REMOVED L1-only stamps); this only adds stamps where the
    # stricter post gate already fired.
    cat_agrees = cat in SEC_CATEGORIES and cat != "none"
    sec_type_warranted = (
        l1_sec
        or human_sec
        or (secrets_txt is not None and secrets_txt >= SEC_HIGH)
        or (not docs_gate and p_sec is not None and p_sec >= SEC_MID and cat_agrees)
        or codex_post
    )
    d["security_type_warranted"] = bool(sec_type_warranted)

    # --- types (1-3)
    types = []
    primary, primary_p = top_choice(answers.get("change_type"))
    d["type_primary"] = primary
    d["type_primary_p"] = primary_p
    if primary in SCHEMA_TYPES:
        types.append(primary)
    probs = (answers.get("change_type") or {}).get("probabilities") or {}
    for name, p in sorted(probs.items(), key=lambda kv: -kv[1]):
        if (
            name in SCHEMA_TYPES
            and name not in types
            and p >= TYPE_SECOND_MIN
            and len(types) < 3
        ):
            types.append(name)
    # A change_type pick can also place "security" in types
    # directly; the warrant governs that path too, or it bypasses
    # the check.
    if "security" in types and not sec_type_warranted:
        types = [t for t in types if t != "security"]
    if band in ("high", "mid") and sec_type_warranted and "security" not in types:
        if len(types) < 3:
            types.append("security")
        elif types:
            types[-1] = "security"
    # schema: a security-typed item should not also claim type:security
    # from Jev choice AND band twice; list is already deduped.
    d["types"] = types

    # --- priority (exactly 1), clamped by tier
    p_raw, p_raw_p = top_choice(answers.get("priority"))
    d["priority_jev"] = p_raw
    d["priority_jev_p"] = p_raw_p
    raw_idx = SCHEMA_PRIORITIES.index(p_raw) if p_raw in SCHEMA_PRIORITIES else 2
    idx = clamp_priority(raw_idx, tier, l1, band)
    if tier == "flagship" and any(t in ("bug", "security", "ci") for t in types):
        idx = min(idx, 1)  # flagship floor: P1
    if tier == "active" and any(t in ("bug", "security", "ci") for t in types):
        idx = min(idx, 2)  # active floor: P2 (P1 via Jev pick stands)
    d["priority"] = SCHEMA_PRIORITIES[idx]

    # --- themes (<=2 from the choice distribution)
    tprobs = (answers.get("theme") or {}).get("probabilities") or {}
    themes = [
        name
        for name, p in sorted(tprobs.items(), key=lambda kv: -kv[1])
        if name in SCHEMA_THEMES and p >= THEME_MIN
    ][:2]
    d["themes"] = themes

    # --- effort (only when confident)
    eff, eff_p = top_choice(answers.get("effort"))
    d["effort"] = eff if (eff in SCHEMA_EFFORTS and eff_p >= EFFORT_MIN) else None
    # v2.4.0: the winner's margin over the runner-up, recorded so
    # the P5 abstention refit can run on future rechecks. Recheck
    # v5 could not refit the 0.60 winner-probability bar (37.9%
    # abstention, 95.4% conditional accuracy) because NO corpus
    # records the effort distribution: the marker and the sticky
    # carried only the applied label. decide() now exposes the
    # margin and apply_decision persists both numbers in the
    # marker (additive fields). The bar itself is unchanged:
    # no distribution data, no threshold change.
    eff_probs = sorted(
        (
            float(p)
            for p in ((answers.get("effort") or {}).get("probabilities") or {}).values()
            if isinstance(p, (int, float))
        ),
        reverse=True,
    )
    # No recorded distribution (the model never answered, or the
    # answer carried no probabilities): top_choice's 0.0 is a
    # synthetic default, not a measurement. Record None so apply
    # leaves the marker field absent instead of persisting a 0.0
    # that reads as a real answer in the refit corpus (Kody, PR 64).
    d["effort_p"] = eff_p if eff_probs else None
    # No runner-up in the distribution = no measurable margin:
    # record None (the marker field stays absent) rather than the
    # winner's own probability, which would overstate confidence
    # in the refit data (Qodo, PR 64).
    d["effort_margin"] = eff_probs[0] - eff_probs[1] if len(eff_probs) > 1 else None

    # --- owner labels (high threshold only)
    od = _noul(answers, "owner_decision")
    om = _noul(answers, "owner_mustdo")
    # v2.4.1: normalized to float-or-None here (the perf_risk
    # pattern below) so apply_decision can persist both in the
    # marker; an unanswered or non-numeric answer records None,
    # never a synthetic value. The bar logic below reads the raw
    # locals and is unchanged.
    d["p_owner_decision"] = od if isinstance(od, (int, float)) else None
    d["p_owner_mustdo"] = om if isinstance(om, (int, float)) else None
    d["owner_labels"] = []
    if isinstance(od, (int, float)) and od >= OWNER_LABEL_MIN:
        d["owner_labels"].append("owner-decision")
    if isinstance(om, (int, float)) and om >= OWNER_LABEL_MIN:
        d["owner_labels"].append("owner-mustdo")

    # --- record-only signals (pilot: never acted on)
    d["codex_worth_score"] = _score(answers, "codex_worth")
    d["p_low_risk"] = _noul(answers, "low_risk")

    # --- Risk to ship inputs (v2.3.0): breakage_risk is a raw
    # score 0-4 (NOT blast-style +1); changes_behavior is a noul.
    br_score = _score(answers, "breakage_risk")
    if isinstance(br_score, str):
        try:
            br_score = float(br_score)
        except ValueError:
            br_score = None
    d["breakage_risk"] = (
        int(round(float(br_score)))
        if isinstance(br_score, (int, float)) and 0 <= float(br_score) <= 4
        else None
    )
    d["p_changes_behavior"] = _noul_p(answers, "changes_behavior")
    # --- test gap (v2.3.0): Layer 1 fact + the middle-case noul.
    d["test_gap"] = test_gap(bundle)
    d["p_tests_cover_change"] = _noul_p(answers, "tests_cover_change")
    # v2.4.0 (recheck v5, the weakest v2.3.0 line: 30/51 firings
    # correct): the flag consults Jev's own changes_behavior
    # answer. When the model itself says the PR probably does NOT
    # change runtime behavior (P < 0.50), there is no behavior to
    # test and the flag is suppressed: 12 of the 21 false firings
    # in v5 (the megamem verbatim-split series, docs/comment-only
    # and cleanup PRs) carried exactly that answer, and none of
    # the 30 correct firings did. The Layer 1 counts stay in the
    # record untouched; only the flag (and so the sticky line) is
    # gated. An unanswered changes_behavior never suppresses.
    behavior_no = d["p_changes_behavior"] is not None and d["p_changes_behavior"] < 0.50
    d["test_gap_behavior_gate"] = bool(
        behavior_no
        and bool(
            d["test_gap"]["status"] == "hard"
            or (
                d["p_tests_cover_change"] is not None
                and d["p_tests_cover_change"] < 0.40
            )
        )
    )
    d["test_gap_flag"] = bool(
        (
            d["test_gap"]["status"] == "hard"
            or (
                d["p_tests_cover_change"] is not None
                and d["p_tests_cover_change"] < 0.40
            )
        )
        and not behavior_no
    )

    # --- specialty labels: picks come only from the repo's live
    # list (the dynamic question's criteria); outside picks, or any
    # pick when the list was never fetched, are dropped here, and
    # the apply-side guard intersects again before posting.
    specialty_picks = []
    catalog = repo_specialties(bundle.get("repo_labels"))
    if catalog:
        spec_probs = (answers.get("specialty_labels") or {}).get("probabilities") or {}
        ranked = sorted(
            (
                (name, float(p))
                for name, p in spec_probs.items()
                if name in catalog and isinstance(p, (int, float))
            ),
            key=lambda kv: -kv[1],
        )
        specialty_picks = [name for name, p in ranked if p >= SPECIALTY_MIN][
            :SPECIALTY_CAP
        ]
    d["specialty_labels"] = specialty_picks

    # --- performance risk: high P flags the sticky comment and
    # adds the performance theme as a candidate on the issue.
    pr_perf = _noul(answers, "perf_risk")
    d["p_perf_risk"] = pr_perf if isinstance(pr_perf, (int, float)) else None
    d["perf_flag"] = bool(
        d["p_perf_risk"] is not None and d["p_perf_risk"] >= PERF_FLAG_MIN
    )
    d["issue_extra_labels"] = ["performance"] if d["perf_flag"] else []

    # --- linked-issue readiness: low P flags the comment + record.
    p_ready = _noul(answers, "issue_ready")
    d["p_issue_ready"] = p_ready if isinstance(p_ready, (int, float)) else None
    d["issue_ready_low"] = bool(
        bundle.get("issue")
        and d["p_issue_ready"] is not None
        and d["p_issue_ready"] < ISSUE_READY_LOW_MAX
    )

    # --- user-facing impact, as a label: visible/behavior-changing
    # applies the repo's own user-facing label (live list, specialty
    # mechanism); no such label = comment line only, never invented.
    ui, ui_p = top_choice(answers.get("user_impact"))
    d["user_impact"] = (
        ui
        if ui in ("invisible", "visible", "behavior-changing")
        and ui_p >= USER_IMPACT_MIN
        else None
    )
    d["user_impact_p"] = ui_p
    d["user_facing_label"] = None
    if d["user_impact"] in ("visible", "behavior-changing"):
        # The caller precomputed the repo's user-facing label from
        # the live list; re-intersect here so a stale or forged
        # bundle value can never invent a label.
        cand = bundle.get("user_facing_label")
        live = {
            lab.get("name")
            for lab in bundle.get("repo_labels") or []
            if isinstance(lab, dict)
        }
        if cand and cand in live:
            d["user_facing_label"] = cand

    # --- affected areas (top path segments), for escalation focus
    area_counts = {}
    for f in bundle.get("files") or []:
        seg = (f.get("path") or "").split("/", 1)[0]
        if seg:
            area_counts[seg] = area_counts.get(seg, 0) + 1
    d["top_areas"] = [
        name
        for name, _ in sorted(area_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:3]
    ]

    # --- @claude deep-review escalation gate (RECORD-ONLY: scored
    # and logged, never posted; see the ESCALATION_* constants).
    files = bundle.get("files") or []
    diff_lines = sum(
        (f.get("additions") or 0) + (f.get("deletions") or 0) for f in files
    )
    cw_score = d["codex_worth_score"]
    # v2.3.0: the gate's risk input is breakage_risk when the
    # model answered it; the codex_worth proxy remains only as
    # the fallback for answer sets that predate the question.
    if d["breakage_risk"] is not None:
        risk_level = d["breakage_risk"]
        esc_risk_ok = bool(
            risk_level >= 3 or (risk_level == 2 and blast is not None and blast >= 4)
        )
    else:
        risk_level = (
            int(round(float(cw_score))) if isinstance(cw_score, (int, float)) else None
        )
        esc_risk_ok = bool(
            risk_level is not None
            and (risk_level >= 4 or (risk_level == 3 and blast == 5))
        )
    esc_size_ok = bool(
        diff_lines >= CLAUDE_ESCALATION_MIN_LINES
        or len(files) >= CLAUDE_ESCALATION_MIN_FILES
    )
    esc_tier_ok = tier in ("flagship", "active")
    esc_prior_ok = not (prior and prior.get("escalation_noted"))
    escalation = {
        "mode": CLAUDE_ESCALATION_MODE,
        "would_fire": bool(
            esc_risk_ok and esc_size_ok and esc_tier_ok and esc_prior_ok
        ),
        "risk_ok": esc_risk_ok,
        "size_ok": esc_size_ok,
        "tier_ok": esc_tier_ok,
        "prior_ok": esc_prior_ok,
        "risk_level": risk_level,
        "diff_lines": diff_lines,
        "files_changed": len(files),
        "budget": (
            "record-only: nothing is posted, no budget is "
            "consumed; live mode must enforce <=2 per repo "
            "per day, ~6 fleet-wide (l3_budget_ok)"
        ),
        "comment": None,
    }
    # The caller builds escalation["comment"] when the gate fires.
    d["escalation"] = escalation

    # --- Ship tier + review level (v2.3.0, RECORD-ONLY: printed
    # in the sticky and stored in the marker/record; drives no
    # merge behaviour, Jev still never gates a merge). The tier
    # geometry itself lives in jev_ship.ship_tier_and_level.
    brk = d["breakage_risk"]
    deep_risk = bool(brk is not None and brk == 2 and blast is not None and blast >= 4)
    ship_tier, level = ship_tier_and_level(
        brk,
        d["p_changes_behavior"],
        band,
        bool(l1["critical"]),
        d["owner_labels"],
        bool(sec_type_warranted),
        codex_post,
        escalation["would_fire"],
        deep_risk=deep_risk,
    )
    d["ship_tier"] = ship_tier
    d["review_level"] = level
    d["review_level_name"] = REVIEW_LEVEL_NAMES[level]

    # --- Review routing (v2.7.0): Codex tier (live), Qodo
    # would-skip (shadow), optional-check depth (shadow). See
    # route_reviewers below; the @claude gate above stays
    # record-only and is not part of the routing outputs.
    # abstained is set here, ahead of its label-gating use below,
    # because the router reads it: no scores, no skip band.
    d["abstained"] = jev is None
    d["routing"] = route_reviewers(
        d,
        l1,
        docs_only_flag=bool(docs_only(bundle)),
        author=bundle.get("pr_author") or "",
        diff_lines=diff_lines,
        files_changed=len(files),
        paths=[f.get("path") or "" for f in files],
    )

    desired = (
        [d["priority"]] + [f"type:{t}" for t in types] + themes + d["owner_labels"]
    )
    if d["effort"]:
        desired.append(d["effort"])
    desired.extend(specialty_picks)
    if d["user_facing_label"]:
        desired.append(d["user_facing_label"])
    # v2.2.0 ABSTAIN: when the model call failed (jev is None, after
    # retries), the run applies NOTHING beyond a Layer 1 security
    # stamp. The pre-2.2.0 degraded path applied a manufactured set
    # (tier-clamped default priority plus the stamp) that the audit
    # scored wrong 24 of 24. The full decision stays in the record
    # for diagnosis; only the applied set is gated, and the sticky
    # flags the run as model-unavailable.
    d["abstained"] = jev is None
    if d["abstained"]:
        desired = [x for x in desired if x == "type:security"]
    d["labels_desired"] = desired
    return d


def plan_labels(desired, existing, vetoed):
    """Labels to ADD for one target: additive only, schema caps and
    the human-veto set respected, never a second priority."""
    have = set(existing)
    adds = []

    def room(kind, cap):
        return sum(1 for lab in have if kind(lab)) < cap

    for label in desired:
        if label in have or label in vetoed:
            continue
        if label in SCHEMA_PRIORITIES:
            if any(lab in SCHEMA_PRIORITIES for lab in have):
                continue
        elif label.startswith("type:"):
            if not room(lambda lab: lab.startswith("type:"), 3):
                continue
        elif label in SCHEMA_THEMES:
            if not room(lambda lab: lab in SCHEMA_THEMES, 2):
                continue
        elif label.startswith("effort:"):
            if any(lab.startswith("effort:") for lab in have):
                continue
        adds.append(label)
        have.add(label)
    return adds


# Ship tiers, review levels and wave grouping.
# Pure functions over the decision, formerly a separate
# module; decide() is their only real caller.


# Ship tiers (v2.3.0, record-only: printed in the sticky and
# stored in the marker/record; drives no merge behaviour).
SHIP_CONFIDENTLY = "Ship confidently"
SHIP_STANDARD = "Ship after standard review"
SHIP_DEEP = "Deep review required"
SHIP_OWNER = "Owner must look"
REVIEW_LEVEL_NAMES = {
    0: "L0 (Qodo only)",
    1: "L1 (Codex general)",
    2: "L2 (Codex security)",
    3: "L3 (Claude deep review, record-only)",
    4: "L4 (Owner eyes)",
}
# L3 daily budget (record-only today: nothing is posted, so no
# budget is consumed; these are the limits live mode must
# enforce, kept as constants the counting helper is tested
# against).
L3_BUDGET_REPO_DAY = 2
L3_BUDGET_FLEET_DAY = 6


def l3_budget_ok(repo_today, fleet_today):
    """True when one more L3 post fits the daily budget."""
    return repo_today < L3_BUDGET_REPO_DAY and fleet_today < L3_BUDGET_FLEET_DAY


def ship_tier_and_level(
    brk,
    p_changes_behavior,
    band,
    critical,
    owner_labels,
    sec_type_warranted,
    codex_post,
    escalation_would_fire,
    deep_risk=False,
):
    """(ship_tier, review_level) from the decide() inputs.

    Owner must look: an owner label applied, a Layer 1 critical
    hit, or breakage 4 on a high band. Deep review required:
    breakage >= 3, breakage 2 with the caller-resolved deep
    condition, or a Codex post. Ship confidently: breakage 0,
    behavior probably unchanged, low band, no critical. Every
    other case, including answer sets with no breakage score,
    is Ship after standard review: that is today's default for
    every PR, so the fallback cannot under-review anything."""
    owner_look = bool(owner_labels or critical or (brk == 4 and band == "high"))
    deep = bool(codex_post or deep_risk or (brk is not None and brk >= 3))
    if owner_look:
        tier = SHIP_OWNER
    elif deep:
        tier = SHIP_DEEP
    elif (
        brk == 0
        and p_changes_behavior is not None
        and p_changes_behavior < 0.40
        and band == "low"
        and not critical
    ):
        tier = SHIP_CONFIDENTLY
    else:
        tier = SHIP_STANDARD
    level = 1
    if tier == SHIP_CONFIDENTLY and not sec_type_warranted:
        level = 0
    if codex_post:
        level = max(level, 2)
    if escalation_would_fire:
        level = max(level, 3)
    if owner_look:
        level = 4
    return tier, level


# Security-scan would-skip exclusions (v2.7.0): file classes
# that keep the standard scan on regardless of scores, checked
# from paths directly so the exclusion holds even when a Layer 1
# category matcher missed. A missed security finding is the
# worst miss class in the router, so this list errs wide.
SCAN_SKIP_EXCLUDED_BASENAMES = {"action.yml", "action.yaml"}
SCAN_SKIP_INSTALL_BASENAMES = {
    "install.sh",
    "install.ps1",
    "install.bat",
    "setup.py",
    "setup.sh",
    "postinstall.sh",
}
SCAN_SKIP_EXCLUDED_CATEGORIES = {"auth", "secrets", "dependencies", "infra-CI"}


def scan_skip_excluded(paths, l1):
    """True when any changed file is in a never-skip class for
    the security scan: dependency manifests or lockfiles,
    workflow or action definitions, auth/secrets/dependency/CI
    Layer 1 categories, env files, or install scripts."""
    cats = set((l1 or {}).get("categories") or [])
    if cats & SCAN_SKIP_EXCLUDED_CATEGORIES:
        return True
    for path in paths or []:
        comps = [c for c in (path or "").lower().split("/") if c]
        if not comps:
            continue
        base = comps[-1]
        if base in DEP_MANIFESTS or base in LOCK_BASENAMES:
            return True
        if comps[:2] == [".github", "workflows"]:
            return True
        if base in SCAN_SKIP_EXCLUDED_BASENAMES:
            return True
        if base in SCAN_SKIP_INSTALL_BASENAMES:
            return True
        if base == ".env" or base.startswith(".env."):
            return True
    return False


def route_reviewers(
    d, l1, *, docs_only_flag, author, diff_lines, files_changed, paths=()
):
    """The v2.7.0 routing table: four decisions from existing
    scores plus Layer 1 facts, each with its band reason and the
    signal values that produced it (persisted in the marker so a
    shadow recheck can audit every PR, not a sample).

    Codex is LIVE: "security" is the pre-2.7.0 post rule,
    "general" posts the standalone @codex review trigger,
    "worth-skip" (v2.8.0) records that the general tier was
    withheld by the codex_worth gate, "none" posts nothing.
    The security scan's deep route is a
    LIVE decision; its would-skip-standard route is SHADOW.
    Qodo and the optional-check depth are SHADOW: recorded,
    never enforced in this release. The mandatory check floor
    is not an output: routing can only add optional checks or
    record would-skips, never remove a mandatory check.

    Posture: default is RUN. The trivial class is the only skip
    band, and it is a conjunction: size, behavior, breakage,
    low-risk, worth, and effort signals must ALL be present and
    agree low, with no Layer 1 hit, no specialty pick, and no
    perf flag. Any missing or upward signal routes to run."""
    signals = {
        "diff_lines": diff_lines,
        "files_changed": files_changed,
        "p_changes_behavior": d.get("p_changes_behavior"),
        "breakage_risk": d.get("breakage_risk"),
        "codex_worth": d.get("codex_worth_score"),
        "p_low_risk": d.get("p_low_risk"),
        "p_security": d.get("p_security_jev"),
        "effort": d.get("effort"),
        "ship_tier": d.get("ship_tier"),
        "security_band": d.get("security_band"),
        "docs_only": bool(docs_only_flag),
        "layer1_any": bool((l1 or {}).get("any")),
    }
    gated = None
    if author == "dependabot[bot]" or author.startswith("dependabot"):
        gated = "dependabot author (gated class)"
    elif docs_only_flag:
        gated = "docs-only (gated class)"
    cb = signals["p_changes_behavior"]
    low = signals["p_low_risk"]
    worth = signals["codex_worth"]
    trivial = bool(
        gated is None
        and not d.get("abstained")
        and files_changed >= 1
        and diff_lines <= ROUTE_TRIVIAL_MAX_LINES
        and files_changed <= ROUTE_TRIVIAL_MAX_FILES
        and cb is not None
        and cb < ROUTE_TRIVIAL_MAX_BEHAVIOR_P
        and d.get("breakage_risk") == 0
        and low is not None
        and low >= ROUTE_TRIVIAL_MIN_LOW_RISK_P
        and worth is not None
        and worth <= ROUTE_TRIVIAL_MAX_WORTH
        and d.get("effort") == ROUTE_TRIVIAL_EFFORT
        and d.get("security_band") == "low"
        and not signals["layer1_any"]
        and not d.get("specialty_labels")
        and not d.get("perf_flag")
    )
    if d.get("codex_post"):
        codex, codex_reason = "security", "security post rule fired"
    elif gated:
        codex, codex_reason = "none", gated
    elif d.get("abstained"):
        codex, codex_reason = "none", "model unavailable: no scores to route on"
    elif trivial:
        codex, codex_reason = "none", "trivial: every signal present and low"
    elif worth is not None and worth < ROUTE_GENERAL_MIN_WORTH:
        # The worth gate applies only here: security, gated and
        # abstained routes above are never worth-gated, and a
        # missing worth falls through to general below.
        codex, codex_reason = (
            "worth-skip",
            f"codex_worth {worth} below the general gate "
            f"({ROUTE_GENERAL_MIN_WORTH}): no Codex post (v2.8.0)",
        )
    else:
        codex, codex_reason = "general", "default: full reviewer stack"
    if gated:
        qodo, qodo_reason = "would-skip", gated
    elif trivial:
        qodo, qodo_reason = "would-skip", "trivial: every signal present and low"
    else:
        qodo, qodo_reason = "run", "default: full reviewer stack"
    # Security scan (its own output, not part of checks below):
    # elevated security routes to the deep scan, LIVE as a
    # decision (the record routes the repo's deep/weekly scan
    # variant where one is wired). would-skip-standard is
    # SHADOW and carries the router's hardest exclusions: the
    # full trivial agreement AND zero never-skip file classes
    # AND a diff stat that actually loaded (files present).
    excluded = scan_skip_excluded(paths, l1)
    if (
        d.get("security_band") in ("mid", "high")
        or (l1 or {}).get("security_hard", (l1 or {}).get("hard"))
        or d.get("codex_post")
    ):
        scan, scan_reason = "deep", "elevated security signal (live decision)"
    elif trivial and not excluded:
        scan, scan_reason = (
            "would-skip-standard",
            "trivial and zero never-skip file classes (shadow)",
        )
    else:
        scan, scan_reason = "standard", "default: standard scan runs"
    # Optional-check depth (shadow). Adds are named from signals
    # the fleet actually has checks for; a repo with no optional
    # catalogue records floor-only rather than invented checks.
    # The security scan is not an add here: it is its own output.
    adds = []
    if d.get("perf_flag"):
        adds.append("perf-checks")
    blast = d.get("blast_radius")
    if (d.get("breakage_risk") is not None and d["breakage_risk"] >= 3) or (
        blast is not None and blast >= 4
    ):
        adds.append("full-test-suite")
    if gated or trivial:
        checks, checks_adds = "floor-only", []
        checks_reason = gated or "trivial: optional checks would-skip (shadow)"
    elif adds:
        checks, checks_adds = "extended", adds
        checks_reason = "signals add optional depth (shadow)"
    else:
        checks, checks_adds = "standard", []
        checks_reason = "default: floor plus usual optional set (shadow)"
    return {
        "codex": codex,
        "codex_reason": codex_reason,
        # v2.8.0, additive: why a general invocation did not post
        # (dedupe). decide() cannot know; output/apply.py fills
        # the real reason before the record persists. "none"
        # means the invocation posted or the route was not
        # general.
        "codex_suppressed_reason": "none",
        "qodo": qodo,
        "qodo_reason": qodo_reason,
        "security_scan": scan,
        "security_scan_reason": scan_reason,
        "scan_skip_excluded": bool(excluded),
        "checks": checks,
        "checks_adds": checks_adds,
        "checks_reason": checks_reason,
        "trivial": trivial,
        "signals": signals,
    }


def normalize_title(title):
    """Wave-family title key: case/punctuation-insensitive."""
    return re.sub(
        r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", (title or "").lower())
    ).strip()


def wave_key(title, paths):
    """Grouping key for wave dedupe: normalized title + sorted paths."""
    return (normalize_title(title), tuple(sorted(paths or [])))


def pick_wave_leader(candidates, self_ref, title, paths, created_at, window_hours=24):
    """The earliest already-posted wave sibling, or None.

    `candidates` are plain dicts {repo, number, title, paths,
    created_at, posted}. A sibling must share the wave key
    (normalized title + identical file-path set), be in a
    DIFFERENT repo (a wave is a cross-repo family; a same-repo
    twin is a duplicate PR, not a wave sibling), have been
    created earlier (ties break on repo/number so the leader is
    deterministic), sit inside the window, and have actually
    posted its standalone Codex comment: a sibling that never
    escalated is not a leader, this PR is."""
    key = wave_key(title, paths)
    self_time = parse_ts(created_at)
    if self_time is None:
        return None
    best = None
    for c in candidates or []:
        ref = (c.get("repo"), c.get("number"))
        if ref == self_ref or ref[0] == self_ref[0] or not c.get("posted"):
            continue
        if wave_key(c.get("title"), c.get("paths")) != key:
            continue
        t = parse_ts(c.get("created_at"))
        if t is None:
            continue
        delta = (self_time - t).total_seconds()
        if delta < 0 or delta > window_hours * 3600:
            continue
        if delta == 0 and ref >= self_ref:
            continue
        rank = (t, str(ref[0]), ref[1] or 0)
        if best is None or rank < best[0]:
            best = (rank, {"repo": c.get("repo"), "number": c.get("number")})
    return best[1] if best else None


def wave_dedupe_applies(d, l1):
    """Dedupe may suppress a post only when the post rule fired
    and no Layer 1 critical hit exists: critical hits always
    post, dedupe or not."""
    return bool(d.get("codex_post") and not (l1 or {}).get("critical"))
