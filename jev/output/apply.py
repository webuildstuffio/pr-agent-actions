#!/usr/bin/env python3
"""Act stage: apply one decision to GitHub.

Label additions for the PR and its linked issue (human vetoes
and the live-label guard first), the once-only standalone Codex
triggers (security or general, never both), the marker state
mutation, and the sticky write.
Python 3 standard library only."""

from core.decide import (
    plan_labels,
)
from transport.api import (
    GhError,
)

from output.sticky import (
    codex_security_state,
    find_marker,
    marker_body,
    trigger_author,
)


def apply_decision(gh, bundle, d, comments=None, mention_gh=None, mention_login=None):
    """Write labels, the standalone Codex trigger, and the sticky.
    Returns an applied record; failures are logged, never raised.

    `comments`: the PR history from the caller (False when that
    fetch already failed). `mention_gh`/`mention_login`: the
    JEV_MENTION_PAT client + owner login; owner markers are
    trusted, and sticky writes are author-matched (see below)."""
    repo = bundle["repo"]
    pr_no = bundle["pr_number"]
    out = {
        "pr_added": [],
        "issue_added": [],
        "vetoed_pr": [],
        "vetoed_issue": [],
        "missing_pr": [],
        "missing_issue": [],
        "labels_guard": "off",
        "codex_posted_now": False,
        "codex_general_posted_now": False,
        "sticky_identity": "owner-pat" if mention_gh else "workflow-token",
        "errors": [],
    }
    if comments is False:
        # Vetoes and the Codex dedupe depend on the real comment
        # history; on retrieval failure, write nothing at all and
        # let a later run retry with the actual marker.
        out["errors"].append("comments fetch failed, apply aborted")
        return out
    if comments is None:
        try:
            comments = gh.get_all(f"/repos/{repo}/issues/{pr_no}/comments")
        except GhError as exc:
            out["errors"].append(f"comments fetch failed, apply aborted: {exc}")
            return out
    marker_comment, state = find_marker(
        comments, [mention_login] if mention_login else ()
    )
    state.setdefault("pr_applied", [])
    state.setdefault("issue_applied", [])
    state.setdefault("issue_number", None)
    state.setdefault("codex_posted", False)
    state.setdefault("codex_standalone_posted", False)
    state.setdefault("codex_general_posted", False)
    state.setdefault("runs", 0)

    # Repo label guard: the repo's live label list (fetched once in
    # fetch_bundle) filters the DESIRED set before planning, so a
    # label the repo lacks can neither be applied nor consume a
    # schema cap slot. Missing labels are footnoted, never an error.
    # Fail-open: no list (fetch failed, or an empty list, which no
    # real fleet repo has) means no filtering, as before the guard.
    live_labels = bundle.get("repo_labels")
    live_names = None
    if isinstance(live_labels, list) and live_labels:
        live_names = {
            lab.get("name")
            for lab in live_labels
            if isinstance(lab, dict) and lab.get("name")
        }
    desired_pr = list(d["labels_desired"])
    desired_issue = desired_pr + list(d.get("issue_extra_labels") or [])
    if live_names:
        out["labels_guard"] = "on"
        out["missing_pr"] = [x for x in desired_pr if x not in live_names]
        out["missing_issue"] = [x for x in desired_issue if x not in live_names]
        desired_pr = [x for x in desired_pr if x in live_names]
        desired_issue = [x for x in desired_issue if x in live_names]

    vetoed_pr = sorted(set(state["pr_applied"]) - set(bundle["pr_labels"]))
    out["vetoed_pr"] = vetoed_pr
    out["missing_pr"] = [x for x in out["missing_pr"] if x not in vetoed_pr]
    adds_pr = plan_labels(desired_pr, bundle["pr_labels"], set(vetoed_pr))
    issue = bundle["issue"]
    adds_issue, vetoed_issue = [], []
    if issue:
        # Applied-label history belongs to one specific issue; if the
        # PR now links a different issue, that history does not apply
        # (its absences are not human removals on the new issue).
        if state.get("issue_number") != issue["number"]:
            state["issue_applied"] = []
            state["issue_number"] = issue["number"]
        vetoed_issue = sorted(set(state["issue_applied"]) - set(issue["labels"]))
        out["vetoed_issue"] = vetoed_issue
        out["missing_issue"] = [
            x for x in out["missing_issue"] if x not in vetoed_issue
        ]
        # Issue-only extras (e.g. the performance theme when Jev
        # flags a perf risk) ride along in desired_issue; plan_labels
        # still enforces the schema caps.
        adds_issue = plan_labels(desired_issue, issue["labels"], set(vetoed_issue))

    def add_labels(number, labels):
        """POST labels; return only the labels actually applied, so a
        failed write is never recorded as applied (which the next run
        would misread as a human removal and veto forever)."""
        if not labels:
            return []
        try:
            gh.call("POST", f"/repos/{repo}/issues/{number}/labels", {"labels": labels})
            return labels
        except GhError as exc:
            out["errors"].append(f"labels #{number}: {exc}")
            return []

    applied_pr = add_labels(pr_no, adds_pr)
    out["pr_added"] = applied_pr
    applied_issue = []
    if issue:
        applied_issue = add_labels(issue["number"], adds_issue)
        out["issue_added"] = applied_issue

    # Codex security trigger: once only, deduped against any existing
    # mention in the PR comments (marker comments excluded). The
    # Codex connector's own summary comment quotes the trigger phrase
    # in its help boilerplate (Comment "@codex security review"),
    # which is not a request: comments from that bot, and any comment
    # carrying its summary markers, never count as a mention. (Live
    # false positive on the first apply-mode PRs, 2026-10-28: the
    # boilerplate suppressed the post on every high-band PR.)
    def is_codex_boilerplate(c):
        body = c.get("body") or ""
        author = (c.get("user") or {}).get("login") or ""
        return (
            author == "chatgpt-codex-connector[bot]"
            or "codex-pull-request-review-summary" in body
            or "codex-review-state" in body
        )

    already_mentioned = any(
        "@codex security review" in (c.get("body") or "")
        and "jev-tag:v1" not in (c.get("body") or "")
        and not is_codex_boilerplate(c)
        for c in comments
    )
    d["codex_posted_before"] = bool(state["codex_posted"] or already_mentioned)
    # Standalone delivery dedupes on its OWN state, never on the
    # legacy flag: a v2.1.0 marker has codex_posted=true from the
    # in-sticky mention alone, which Codex ignores, so letting that
    # flag suppress the standalone post silently dropped the
    # security review for every PR escalated under v2.1.0
    # (pr-agent-actions #2).
    d["codex_standalone_before"] = bool(
        state["codex_standalone_posted"] or already_mentioned
    )
    # v2.1.0: the trigger renders into the sticky below;
    # state["codex_posted"] in that sticky keeps it one-shot, and
    # a failed sticky write never persists the state, so the next
    # run retries the escalation.
    # v2.2.0: the in-sticky mention alone is IGNORED by Codex
    # (proven: embedded mentions delivered 0 reviews, including
    # owner-authored ones; a standalone comment containing only
    # the trigger line fired a completed review in minutes on
    # repo-review #680 and megahealth #131). So an escalation now
    # ALSO posts one standalone comment whose entire content is
    # the trigger line, through the mention PAT client when wired
    # (the proven identity), else the workflow token. The
    # standalone goes FIRST: if it fails, the one-shot stays
    # unspent and the sticky renders without the section; if it
    # lands but the sticky then fails, the next run's dedupe scan
    # sees the standalone comment and never reposts it.
    codex_now = bool(d["codex_post"] and not d["codex_standalone_before"])
    standalone_ok = False
    if codex_now:
        standalone_client = mention_gh if mention_gh is not None else gh
        try:
            standalone_client.call(
                "POST",
                f"/repos/{repo}/issues/{pr_no}/comments",
                {"body": "@codex security review"},
            )
            standalone_ok = True
        except GhError as exc:
            out["errors"].append(f"codex standalone comment: {exc}")
    out["codex_standalone_posted"] = bool(codex_now and standalone_ok)
    codex_claim = bool(codex_now and standalone_ok)

    # Codex general review trigger (v2.7.0): the routing table's
    # "general" tier, same standalone mechanism as security, its
    # own dedupe state. Routing already gives security precedence,
    # so the two never post on one run. Dedupe also counts an
    # existing Codex review on the PR (the connector's summary
    # comment): while Codex auto-review is still on in a repo,
    # that review is the general review, and invoking again would
    # double it. Once the owner turns auto-review off, no summary
    # exists yet at Jev's pass and the invocation is the only one.
    general_mentioned = any(
        "@codex review" in (c.get("body") or "")
        and "@codex security review" not in (c.get("body") or "")
        and "jev-tag:v1" not in (c.get("body") or "")
        and not is_codex_boilerplate(c)
        for c in comments
    )
    codex_review_exists = any(is_codex_boilerplate(c) for c in comments)
    d["codex_general_before"] = bool(
        state["codex_general_posted"] or general_mentioned or codex_review_exists
    )
    d["codex_general_existing_review"] = bool(
        codex_review_exists and not state["codex_general_posted"]
    )
    general_now = bool(
        (d.get("routing") or {}).get("codex") == "general"
        and not d["codex_general_before"]
    )
    general_ok = False
    if general_now:
        general_client = mention_gh if mention_gh is not None else gh
        try:
            general_client.call(
                "POST",
                f"/repos/{repo}/issues/{pr_no}/comments",
                {"body": "@codex review"},
            )
            general_ok = True
        except GhError as exc:
            out["errors"].append(f"codex general comment: {exc}")
    out["codex_general_standalone_posted"] = bool(general_now and general_ok)
    general_claim = bool(general_now and general_ok)

    # v2.8.0: record WHY a general invocation did not post, so a
    # recheck reads the reason from the marker instead of doing
    # comment archaeology (Dec 15 recheck finding). Additive on
    # the routing record decide() produced; "none" stands when
    # the invocation posted or the route was not general.
    if d.get("routing"):
        suppressed = "none"
        if d["routing"].get("codex") == "general" and not general_claim:
            if state["codex_general_posted"]:
                suppressed = "already-posted"
            elif general_mentioned:
                suppressed = "human-mention"
            elif codex_review_exists:
                suppressed = "existing-review"
            elif general_now:
                suppressed = "post-failed"
        d["routing"]["codex_suppressed_reason"] = suppressed

    state["pr_applied"] = sorted(set(state["pr_applied"]) | set(applied_pr))
    state["issue_applied"] = sorted(set(state["issue_applied"]) | set(applied_issue))
    state["codex_posted"] = bool(state["codex_posted"] or codex_claim)
    state["codex_standalone_posted"] = bool(
        state["codex_standalone_posted"] or codex_claim
    )
    state["codex_general_posted"] = bool(state["codex_general_posted"] or general_claim)
    # v2.7.0 routing record: all three decisions plus the signal
    # values behind them, set-or-clear like the probability
    # fields below, so the shadow recheck can audit every PR
    # from markers alone. A run with no routing (never produced
    # by v2.7.0 decide()) clears the record rather than leaving
    # a stale one.
    if d.get("routing"):
        state["routing"] = d["routing"]
    else:
        state.pop("routing", None)
    state.setdefault("escalation_noted", False)
    if (d.get("escalation") or {}).get("would_fire"):
        state["escalation_noted"] = True
    # v2.3.0 additive marker fields: old markers parse unchanged,
    # and the human-veto sets above are untouched by them.
    state["ship_tier"] = d.get("ship_tier")
    state["review_level"] = d.get("review_level")
    # v2.4.0 additive marker fields: the effort distribution, so
    # a future recheck can refit the abstention bar (P5) from
    # recorded winner probability + margin instead of the applied
    # label alone. Additive only; old markers parse unchanged.
    # Set-or-clear: a rerun whose current decision lacks the value
    # must not leave the previous run's value in the marker, or the
    # recorded (effort_p, effort_margin) pair mixes two decisions.
    # v2.4.1 additive marker fields: the owner-decision,
    # owner-mustdo and perf-risk winner probabilities, persisted
    # for the same reason as the effort pair above. The 0.90
    # owner bar and the 0.70 perf bar act on these numbers, but
    # while decide() discarded them no recheck corpus could
    # judge either bar (threshold audit 2026-12-04: zero owner
    # labels in 386 judged PRs, probabilities recorded nowhere).
    # Same set-or-clear contract; the bars and every behaviour
    # they drive are unchanged, and the fields live only in the
    # hidden marker, never in the rendered sticky.
    for key in (
        "effort_p",
        "effort_margin",
        "p_owner_decision",
        "p_owner_mustdo",
        "p_perf_risk",
    ):
        if isinstance(d.get(key), (int, float)):
            state[key] = round(float(d[key]), 3)
        else:
            state.pop(key, None)
    # v2.7.1 additive marker field: the abstention's error class,
    # same set-or-clear contract as the probability fields above,
    # so a later healthy run clears a stale class instead of
    # leaving the previous run's failure in the marker. The field
    # lives only in the hidden marker; the sticky reads the class
    # from the decision, not from state.
    if d.get("jev_error_class"):
        state["jev_error_class"] = d["jev_error_class"]
    else:
        state.pop("jev_error_class", None)
    if d.get("wave_sibling"):
        state["wave_sibling"] = d["wave_sibling"]
    state["runs"] = int(state.get("runs") or 0) + 1
    skipped = (
        [f"`{x}` removed by a human earlier, not re-added" for x in out["vetoed_pr"]]
        + [
            f"`{x}` (issue) removed by a human earlier, not re-added"
            for x in out["vetoed_issue"]
        ]
        + [f"`{x}` is not a label in this repo" for x in out["missing_pr"]]
        + [f"`{x}` (issue) is not a label in this repo" for x in out["missing_issue"]]
    )
    body = marker_body(
        state,
        d,
        applied_pr,
        applied_issue,
        codex_claim,
        general_now=general_claim,
        issue_number=(issue or {}).get("number"),
        skipped=skipped,
        escalated=bool(state["codex_posted"]),
        codex_identity=(
            (mention_login if mention_gh is not None else "github-actions[bot]")
            if codex_claim or general_claim
            else (
                trigger_author(comments)
                or (mention_login if mention_gh is not None else "github-actions[bot]")
            )
        ),
        codex_state=codex_security_state(comments),
    )
    # A first marker also posts when nothing was applied but the run
    # has something a reviewer must see (perf/readiness/impact flags,
    # skipped labels, a would-fire escalation); otherwise those
    # warnings would stay invisible until some later label change.
    show_worthy = bool(
        applied_pr
        or applied_issue
        or codex_now
        or general_now
        or d.get("wave_sibling")
        or d.get("test_gap_flag")
        or d.get("abstained")
        or out["missing_pr"]
        or out["missing_issue"]
        or d.get("perf_flag")
        or d.get("issue_ready_low")
        or d.get("user_impact") in ("visible", "behavior-changing")
        or (d.get("escalation") or {}).get("would_fire")
    )
    # Sticky writes are author-bound: only a comment's author can
    # edit it, so the client follows the marker's author, not
    # whichever tokens exist (Kody finding, PR #34: a PAT PATCH of
    # a bot-authored sticky 403s, state never persists, and the
    # escalation retries forever). Legacy bot stickies are PATCHed
    # on the workflow token; an escalation firing on one instead
    # supersedes it with a fresh owner sticky (a trigger inside a
    # bot comment is ignored) and deletes the old one best-effort.
    marker_author = ((marker_comment or {}).get("user") or {}).get("login")
    comments_url = f"/repos/{repo}/issues/{pr_no}/comments"
    write_ok, used = False, None
    try:
        if (
            marker_comment
            and codex_now
            and mention_gh is not None
            and marker_author != mention_login
        ):
            mention_gh.call("POST", comments_url, {"body": body})
            write_ok, used = True, mention_gh
            try:
                gh.call(
                    "DELETE", f"/repos/{repo}/issues/comments/{marker_comment['id']}"
                )
            except GhError as exc:
                out["errors"].append(f"old marker delete: {exc}")
        elif marker_comment:
            patch_gh = (
                mention_gh
                if mention_gh is not None and marker_author == mention_login
                else gh
            )
            patch_gh.call(
                "PATCH",
                f"/repos/{repo}/issues/comments/{marker_comment['id']}",
                {"body": body},
            )
            write_ok, used = True, patch_gh
        elif show_worthy:
            create_gh = mention_gh if mention_gh is not None else gh
            try:
                create_gh.call("POST", comments_url, {"body": body})
                used = create_gh
            except GhError:
                if codex_now or mention_gh is None:
                    raise
                # PAT cannot write here (repo-scoped token; /user
                # proved nothing about this repo). A bot sticky
                # persists state + warnings, and no trigger rides
                # this render, so the one-shot is not spent.
                gh.call("POST", comments_url, {"body": body})
                used = gh
            write_ok = True
    except GhError as exc:
        out["errors"].append(f"marker: {exc}")
    if write_ok:
        out["sticky_identity"] = (
            "owner-pat"
            if mention_gh is not None and used is mention_gh
            else "workflow-token"
        )
    # Claim the Codex delivery only when the standalone trigger
    # landed AND the sticky carrying the state actually landed; a
    # failed write persists no state.
    out["codex_posted_now"] = bool(codex_claim and write_ok)
    out["codex_general_posted_now"] = bool(general_claim and write_ok)
    return out
