#!/usr/bin/env python3
"""Jev PR tagging: the entry point the composite action runs.

For one PR: gather state, run Layer 1 rules, ask Jev the label
sheet plus a dedicated security sheet, apply labels, maintain
the sticky, post at most one standalone Codex trigger (the
security review or the general review, never both), and record
the routing decisions (Codex tier live, Qodo and check depth
as shadow records).
Guardrails and env are documented in jev/README.md.
Python 3 standard library only."""

import argparse
import json
import os
import sys

from core.decide import (
    REVIEW_LEVEL_NAMES,
    decide,
    wave_dedupe_applies,
)
from core.questions import (
    SECURITY_QUESTION_KEYS,
    build_questions,
    build_security_state,
    build_state,
    security_questions,
)
from core.rules import (
    layer1,
)
from output.apply import apply_decision
from transport.fetch import fetch_bundle
from output.sticky import (
    claude_escalation_comment,
    find_marker,
    match_user_facing_label,
)
from transport.api import (
    Gh,
    GhError,
    JevError,
    call_jev,
    classify_jev_error,
    get_all_with_retry,
)
from transport.wave_search import find_wave_leader

# Re-exports for the tests, which import these from run.


def warn(msg):
    """Emit a workflow warning annotation (fail-open surface)."""
    print(f"::warning::jev-tag: {msg}", file=sys.stderr)


def run(repo, pr_number, mode, workdir):
    """Run the full tagging pass for one PR; returns the record."""
    record = {"repo": repo, "pr": pr_number, "mode": mode}
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if not token:
        record["error"] = "GITHUB_TOKEN is not set"
        warn(record["error"])
        return record
    gh = Gh(token)
    # Mention identity (v2.1.0): with JEV_MENTION_PAT wired, the
    # sticky (and the Codex mention in it) is owner-authored. The
    # login is resolved from the token so owner markers can be
    # trusted later; any failure degrades to the workflow token.
    mention_gh, mention_login = None, None
    mention_token = (os.environ.get("JEV_MENTION_PAT") or "").strip()
    if mention_token:
        candidate = Gh(mention_token)
        try:
            me = candidate.call("GET", "/user")
            login = me.get("login") if isinstance(me, dict) else None
            if login:
                mention_gh, mention_login = candidate, login
            else:
                warn("JEV_MENTION_PAT: no login from /user; sticky on workflow token")
        except GhError as exc:
            warn(f"JEV_MENTION_PAT unusable ({exc}); sticky on workflow token")
    record["sticky_identity"] = "owner-pat" if mention_gh else "workflow-token"
    record["mention_login"] = mention_login
    try:
        bundle = fetch_bundle(gh, repo, pr_number, workdir)
    except GhError as exc:
        record["error"] = f"gather failed: {exc}"
        warn(record["error"])
        return record
    bundle["user_facing_label"] = match_user_facing_label(bundle.get("repo_labels"))
    l1 = layer1(bundle)
    state = build_state(bundle, l1)
    record["state_bytes"] = len(state.encode("utf-8"))
    record["linked_issue"] = (bundle["issue"] or {}).get("number")
    record["tier"] = bundle["tier"]
    record["files_count"] = len(bundle["files"])
    record["files_truncated"] = bool(bundle.get("files_truncated"))
    jev = None
    jev_error_class = None
    try:
        jev = call_jev(
            state,
            os.environ.get("OPENROUTER_API_KEY"),
            questions=build_questions(bundle),
        )
    except JevError as exc:
        record["jev_error"] = str(exc)
        # v2.7.1: classify the terminal error so decide() can
        # carry it into the marker and the sticky. Instrumentation
        # only: the abstention itself is unchanged.
        jev_error_class = classify_jev_error(exc)
        record["jev_error_class"] = jev_error_class
        warn(str(exc))
    # v2.2.0 dedicated security call: the security questions are
    # re-asked on a snippet-enriched state, and ITS answers govern
    # the security band, warrant, and escalation concurrence in
    # decide(). A failed security call (after its own retries)
    # falls back to the main call's security answers: degraded
    # security judgment, never a degraded run. Disable with
    # JEV_SECURITY_CALL=0.
    record["jev_security_call"] = "skipped"
    if jev is not None and os.environ.get("JEV_SECURITY_CALL", "1") != "0":
        try:
            sec = call_jev(
                build_security_state(bundle, l1),
                os.environ.get("OPENROUTER_API_KEY"),
                questions=security_questions(bundle),
            )
            answers = dict(jev.get("answers") or {})
            sec_answers = sec.get("answers") or {}
            for key in SECURITY_QUESTION_KEYS:
                if key in sec_answers:
                    answers[key] = sec_answers[key]
            jev = dict(jev, answers=answers)
            record["jev_security_call"] = "ok"
            record["jev_security_usage"] = sec.get("usage")
        except JevError as exc:
            record["jev_security_call"] = "failed-fell-back"
            record["jev_security_error"] = str(exc)
            warn(f"security call failed, main answers kept: {exc}")
    comments, prior = None, None
    if mode == "apply":
        # Fetch the comment history once: decide() needs the marker
        # state (self-applied labels are not a human floor) and
        # apply_decision needs it for vetoes and dedupe. Retried
        # (v2.7.2, issue 53): one transient failure here used to
        # abort the whole apply while the job concluded success.
        try:
            comments = get_all_with_retry(
                gh, f"/repos/{repo}/issues/{pr_number}/comments"
            )
            _, prior = find_marker(comments, [mention_login] if mention_login else ())
        except GhError as exc:
            comments = False
            record["comments_error"] = str(exc)
            warn(f"comments fetch failed: {exc}")
    d = decide(bundle, l1, jev, prior=prior, jev_error_class=jev_error_class)
    # v2.3.0 wave dedupe (G8): suppress the standalone post when
    # an earlier same-title, same-file-set PR in another repo
    # already posted within ~24h. Labels and the stamp are
    # untouched; critical hits always post. Fail-open on any
    # search failure: no leader, post as before.
    record["wave_dedupe"] = "not-applicable"
    if wave_dedupe_applies(d, l1):
        try:
            leader = find_wave_leader(mention_gh or gh, bundle, mention_login)
        except GhError as exc:
            leader = None
            record["wave_dedupe"] = f"search-failed: {exc}"
            warn(f"wave dedupe search failed (fail-open): {exc}")
        if leader:
            d["wave_sibling"] = leader
            d["codex_post_raw"] = True
            d["codex_post"] = False
            if (d.get("review_level") or 0) < 2:
                d["review_level"] = 2
                d["review_level_name"] = REVIEW_LEVEL_NAMES[2]
            record["wave_dedupe"] = f"suppressed: sibling {leader}"
        elif record["wave_dedupe"] == "not-applicable":
            record["wave_dedupe"] = "no-leader"
    if (d.get("escalation") or {}).get("would_fire"):
        d["escalation"]["comment"] = claude_escalation_comment(d)
    record["decision"] = d
    if mode == "apply":
        record["applied"] = apply_decision(
            gh,
            bundle,
            d,
            comments=comments,
            mention_gh=mention_gh,
            mention_login=mention_login,
        )
    return record


def main(argv=None):
    """CLI entry point: parse args, run, print the JSON record."""
    ap = argparse.ArgumentParser(description="Jev PR tagging step")
    ap.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", ""))
    ap.add_argument("--pr", type=int, default=0)
    ap.add_argument(
        "--mode",
        choices=["dry-run", "apply"],
        default=os.environ.get("JEV_TAG_MODE", "dry-run"),
    )
    ap.add_argument("--workdir", default=".")
    ap.add_argument("--record", default="")
    args = ap.parse_args(argv)
    try:
        record = run(args.repo, args.pr, args.mode, args.workdir)
    except Exception as exc:  # fail-open: never break the Qodo job
        record = {"repo": args.repo, "pr": args.pr, "error": f"unexpected: {exc}"}
        warn(record["error"])
    print(json.dumps(record, indent=1, default=str))
    if args.record:
        try:
            with open(args.record, "w", encoding="utf-8") as fh:
                json.dump(record, fh, indent=1, default=str)
        except OSError as exc:
            warn(f"record write failed: {exc}")
    applied = record.get("applied") or {}
    if applied.get("aborted"):
        # v2.7.2 (issue 53): an aborted apply wrote nothing at
        # all (no sticky, no labels, no Codex trigger), so plain
        # success would hide a PR that got no review. The nonzero
        # exit is the designed surface: the action contract (see
        # action.yml) reads it as "the step could not do its job"
        # and the caller posts the failed Jev tagging check. Every
        # other handled failure stays fail-open, as before.
        print(
            "::error::jev-tag: apply aborted, nothing was written: "
            + "; ".join(applied.get("errors") or []),
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
