# Jev PR tagging

## The problem

We run 44 repos with a small team and a lot of automation. Every
pull request needs the same first-pass work:

- Triage labels (type, priority, effort, themes) so work sorts
  itself.
- A security read: does this PR touch auth, secrets, payments,
  or data in a way a human must look at first?
- Escalation: the risky few need a real security review, not a
  label.

Done by hand, that is hundreds of small judgments a week. In the
week of Dec 10 alone the fleet created 537 PRs. Done by the raw
review platforms, it was inconsistent: Qodo suggests code
changes, Codex reviews when mentioned, Kody checks rules, and
none of them owned triage or the escalation decision.

## Why Jev, and why this shape

Jev is the judgment layer the platforms do not have. We split
the work three ways, following the TypeSafe guidance that
judgments belong in the model and decisions in code:

- Deterministic rules own the obvious: path evidence for auth,
  secrets, payments, data, manifests, sensitive filenames.
- Jev judges the rest and returns probabilities, never labels.
- Our code decides: thresholds over the full distribution, a
  warrant gate for the security type, tier clamps, and
  guardrails (never remove a label, never re-add one a human
  removed, security only upgrades).

That split is why Jev sits in front of Qodo and Codex in every
repo instead of competing with them.

## How we got here

- Oct 2026: pilot on 5 repos, then fleet wiring. Rules first,
  Jev judging the rest, labels on PR and linked issue.
- Nov 1: the silent outage. Our settings repo went private, the
  raw file fetch behind the step started returning 404, and the
  fail-open design absorbed it. Jev processed nothing for days;
  241 PRs were missed. Lesson: a failure must be visible on the
  PR, never silent.
- Nov 4: PAT-free fix. Jev became a composite action in this
  public repo, loaded by full-SHA `uses:`; load failures post a
  failed check.
- Nov 6 to Dec 4: five judged rechecks (v3 to v7) and four
  releases (v2.2.0 to v2.4.1). Each release was gated on
  replaying a judged corpus. Two plausible changes were
  rejected on replay numbers. The big wins were reliability
  (retry, then abstain instead of applying a fallback the audit
  scored wrong 24 of 24) and Codex delivery (a standalone
  trigger comment, because Codex ignores in-sticky mentions and
  bot authors).
- Dec 11: v2.5.0 cleanup, then v2.6.0 consolidation (this
  brief). One canonical repo, 7 modules, 2 test suites.

## How it works

Judgments live in the model, decisions live in code. Layer 1
rules are rules, not judgments, and the diagram keeps them
separate.

System diagram: what is asked, what comes back, and what a
decision can invoke.

```mermaid
flowchart LR
    subgraph Fleet[44 adopter repos]
        W[qodo-review.yml<br/>Jev tagging job]
    end
    subgraph Actions[pr-agent-actions, this repo]
        R[Layer 1 rules<br/>path evidence, test gap<br/>RULES, not judgments]
        Q[Job sheet<br/>19 questions, listed below]
        D[decide: thresholds<br/>over the full distribution]
        S[Sticky + hidden marker<br/>persists winner probabilities]
    end
    J[(Jev Decisions API<br/>typesafe/jev via OpenRouter)]
    G[(GitHub API)]
    C[Codex security review]
    W -->|uses: full-SHA pin| Q
    R -->|evidence as facts| Q
    Q -->|main sheet + state| J
    Q -->|security sheet + patch snippets| J
    J -->|probabilities per question| D
    D -->|labels| G
    D -->|sticky create or update| S
    D -->|post rule fires, once only| C
    D -.->|wave already posted: suppress| C
    S --> G
```

One PR pass:

```mermaid
flowchart TD
    A[PR opened or updated] --> B[Layer 1 path rules]
    B --> C[Jev job sheet call]
    C --> D{Call failed after retries?}
    D -->|yes| E[Abstain: Layer 1 stamp only]
    D -->|no| G[Dedicated security call<br/>with patch snippets, answers<br/>overwrite the main sheet's]
    G --> F[decide: thresholds over<br/>the full distribution]
    F --> H{Post rule fires?}
    H -->|no| I[Labels + sticky]
    H -->|yes| J{Same-wave PR already posted?}
    J -->|yes| K[Suppress: wave sibling]
    J -->|no| L[Standalone Codex trigger]
    K --> I
    L --> I
    I --> M[Codex, Qodo and human review<br/>proceed in parallel]
```

What Jev is asked, per PR. The main sheet asks 16 fixed
questions: security_related, security_category, blast_radius,
change_type, priority, theme, effort, owner_decision,
owner_mustdo, codex_worth, secrets_in_text, low_risk,
breakage_risk, changes_behavior, perf_risk, user_impact. Three
more are added when they apply: issue_ready (a linked issue
exists), specialty_labels (the repo has specialty labels),
tests_cover_change (behavior and test files both changed). A
second, dedicated call re-asks the four security questions
(security_related, security_category, blast_radius,
secrets_in_text) with targeted patch snippets in the state, and
its answers govern the security decision.

What the scores can invoke. Every threshold below is a
constant in `core/decide.py`, except the specialty pair, which
lives in `core/rules.py`.

| Judgment | Threshold | What fires |
|---|---|---|
| security_related (P) | band high at 0.80, mid at 0.40 | The security band on the sticky; inputs below |
| Security post rule | (Layer 1 hit, or P at 0.80, or P at 0.40 with blast_radius 4+) and concurrence P at 0.40; or any Layer 1 critical hit | One standalone `@codex security review` comment. Once only: the marker flag plus a comment scan dedupe it, and wave dedupe suppresses it if a same-wave PR already posted |
| type:security warrant | Layer 1 hit, a human security label, secrets_in_text at 0.80, or P at 0.40 with the category agreeing, or a fired post | The type:security label |
| owner_decision, owner_mustdo | 0.90 | owner-decision / owner-mustdo labels; ship tier becomes Owner must look, review level L4 |
| priority | winning choice, clamped by repo tier | Priority label on the PR and the linked issue |
| change_type | winner, second type at 0.30 | type:* labels (1 to 3) |
| theme | 0.30 per theme | theme labels |
| effort | 0.60 | effort label; winner probability and margin persist in the marker |
| specialty_labels | 0.30, max 2 | Repo specialty labels |
| perf_risk | 0.70 | Perf flag line on the sticky; the probability persists in the marker |
| user_impact | 0.50 | Recorded in the decision; no label of its own |
| breakage_risk (0 to 4 scale) | 4 on a high band, or 3+, drives tiers | Ship tier: Owner must look, Deep review required, Ship confidently (only at 0, with P(changes_behavior) under 0.40 and a low band), else Ship after standard review |
| Review level, derived in code | L0 to L4 | Printed on the sticky. L2 floor when a Codex post fires, L3 floor when the @claude gate below would fire, L4 on owner look. Record-only: it routes nothing by itself |
| @claude deep-review gate | breakage 3+, or 2 with blast 4+; and 400+ diff lines or 15+ files; flagship/active tier repos only; once per PR | Nothing today: scored and logged, never posted (record-only, daily budgets 2 per repo and 6 fleet in the constants). The one scored branch that does not invoke |

Two things Jev does not invoke, to be clear: Codex's general
review is Codex's own auto-review, not something Jev triggers,
and there is no CI router: the ship tier and review level are
printed on the sticky and change no CI behaviour.

The hidden marker in the sticky persists, per PR: the labels
applied to the PR and its issue, both Codex delivery flags,
the run count, and the winner probabilities for effort (with
margin), owner_decision, owner_mustdo and perf_risk. That
persistence is what makes the 0.90 and 0.70 bars judgeable by
the next recheck.

## Benchmarks

Product metrics first. A metric counts as product success
only if getting it wrong hurts a human: a wrong label wastes
a reviewer's trust, a missed escalation ships a security
hole, a noisy owner label interrupts the one person whose
attention is scarcest.

How the numbers are produced: a judged recheck. Every
processed PR in a window is re-scored by judges against its
final human-reviewed state, under a standing rubric
(borderline cases resolve in Jev's favour for the headline
figures; a hardline variant counts any unwarranted
type:security stamp as an error). Latest full recheck: v7,
Nov 26 to Dec 1, 168 PRs on v2.4.0, judged in full.

### The top 3

These three decide whether the product works. Everything
else is tracked underneath them. Cadence for all three:
measured at every judged recheck.

**1. False positive rate, per judgment family**

- What: how often Jev cries wolf, split by family so a noisy
  family cannot hide inside a good average.
- Formula: judged false positives / (true positives + false
  positives), per family: labels, owner-decision,
  security escalation.
- Baseline (recheck v7): security stamps 11.9% headline,
  86.9% hardline (84 stamps; the hardline gap is borderline
  stamps on template-wave PRs, the known open problem).
  Escalation 23.1% (3 of 13 fired, all borderline). Labels
  overall: type accuracy 94.6% implies a low single-digit
  error share, but a judged per-family FP rate was not
  published for labels or owner-decision in v7.
- Baseline for labels and owner-decision: set by recheck v8,
  which publishes the FP rate per family explicitly.
- Direction: down. Rule: a family whose FP rate rises two
  rechecks running gets its threshold raised or its question
  redesigned before anything else ships.

**2. Security miss rate**

- What: the dangerous direction. A false alarm costs a
  review; a miss ships the hole.
- Formula: should-have-escalated but did not / all
  should-have-escalated, from the judged escalation 2x2.
- Baseline (recheck v7): 9.1% (1 miss in 11 warranted). The
  one miss was stamped and noted at P 0.21 but never posted.
- Direction: toward zero, and it outranks precision. Rule:
  any judged miss gets a named cause in the recheck report
  (threshold, concurrence, dedupe, delivery) and a fix or an
  accepted-risk note before the next release.

**3. Calibration**

- What: Jev's stated probability against what actually
  happens. This is the whole reason the model returns a
  distribution instead of a verdict: thresholds are only
  honest if 0.80 means 0.80.
- Formula: per judgment, group persisted probabilities into
  bands (0.3 to 0.5, 0.5 to 0.7, 0.7 to 0.9, 0.9 and up) and
  compare the band's mean stated probability with the
  judged observed frequency.
- Baseline: none exists. Before v2.4.1 the probabilities
  were not persisted, so no band could be checked after the
  fact. The v2.4.1 markers persist the owner, perf and
  effort probabilities on every PR.
- Baseline set by recheck v8, the first run that can compute
  it. Direction: observed within 10 points of stated per
  band; a band outside that gets its threshold moved to the
  observed value, not argued with.

### Supplementary

Tracked at every recheck, reported, not headline.

| Metric | Definition | Latest value |
|---|---|---|
| Ship-tier accuracy | Correct tier / judged PRs (guardrail: tiers route human attention) | 99.4% (167/168, v7); the one error an over-call, 0 under-calls |
| Strict accuracy | Full label set matches the judged set exactly | 91.1% headline, 54.8% hardline (v7) |
| Escalation precision | Genuinely security-relevant escalations / all escalations | 76.9% (10/13, v7) |
| Owner noise rate | Jev-applied owner labels later removed or overridden / all owner labels applied. The concrete face of the FP rate | Not yet measured; owner labels are rare (2 owner-tier PRs in v7). Recheck v8 diffs the marker's applied set against live labels |
| Effort accuracy | Correct effort class / answered PRs | 99.2% strict on 121 answered (v7); 28.0% abstained under the 0.60 bar |
| Test-gap precision | Correct test-gap flags / all flags | 80.0% (32/40, v7), up from 52.4% in v6 |
| Cost per processed PR | (Decisions API spend + Jev job CI minutes) / PRs processed | Model spend about $0.0004 per PR (two calls at the per-call price measured in recheck v3); CI minutes ride inside the existing review workflow and are not split out |
| Coverage | Eligible PRs Jev actually judged / all eligible PRs. Adoption context, not success | 93.9% (v7); 96.1% in the Dec 10 week excluding docs-only and dependabot |

### Definitions

- False positive: Jev fired (a label, an escalation, a flag)
  and the judges say it should not have.
- False negative: Jev did not fire and the judges say it
  should have. For security this is the miss that matters.
- Precision: of everything Jev fired, the share that was
  right. FP rate is 1 minus precision.
- Calibration: when Jev says 0.80, does the thing happen
  about 80% of the time? Checked per probability band.
- Strict accuracy: the full applied label set matches the
  judged set exactly. Ship-tier accuracy: only the tier
  (ship, standard, deep, owner) has to match.

### Operations (context, not product success)

- Reliability: 100% of eligible PRs got a non-degraded pass
  in every recheck since Nov 11 (87.7% at baseline).
- Escalation delivery: every fired escalation posted and
  completed in v7 (13/13) and the Dec 10 week (70/70, of 537
  PRs created and 418 processed). This was the v2.1-era
  failure and is plumbing now, not a headline.

Sources: the recheck v3 to v7 REPORT.md files and the Dec 10
weekly review-stack audit, in the fleet's recheck archive.

## How it helps

- Every PR arrives pre-triaged: labels, a verdict-first sticky,
  a ship tier and a review level, in about a minute.
- Security attention goes to the PRs that earned it: at v7
  precision, about 3 of 4 escalations were genuinely
  security-relevant, and 10 of 11 warranted escalations
  fired.
- Consistency across 44 repos: one schema, one decision
  function, one pin. A fix ships once and rolls out by SHA.
- Cost stays boring: the Jev job runs inside the existing
  review workflow on the same runner, stdlib-only Python, two
  API calls per PR at most.
- The raw platforms could not give us this: Qodo has no triage
  judgment, Codex has no trigger discipline, Kody has no
  probability distribution to threshold.

## What is next

- Recheck v8 measures the two headline metrics that are
  still open: calibration per probability band and the
  owner noise rate, both from the probabilities and applied
  sets the v2.4.1 markers persist. The owner (0.90) and perf
  (0.70) bars get refit or confirmed on the same data.
- Effort abstention: fit a distribution-shape policy on the
  persisted winner probability and margin, instead of a single
  cut.
- Wave dedupe keys on normalized title plus identical file
  paths. It works and it is crude; a model-side wave signal
  would be a better input.
- Already filed from a parallel review of this codebase, and
  deliberately not duplicated here: validate Decisions
  answers at the transport boundary (issue 13 in this repo),
  typed data contracts plus a CI gate (issue 14), and fuzz
  coverage for the sticky and Codex state parsers (issue 15).
  A simplification epic from the same review is expected;
  the language stays Python by settled decision.

## Appendix: the code, file by file

| File | What | Why it exists |
|---|---|---|
| `jev/action.yml` | Composite action | How wired repos load everything below |
| `jev/run.py` | Orchestrator (read this first) | One PR pass, stage by stage, in order |
| `jev/transport/fetch.py` | Fetch stage | Builds the PR bundle every stage reads |
| `jev/core/rules.py` | Layer 1 rules, label schema | The deterministic evidence layer |
| `jev/core/questions.py` | Job sheet + state builders | What Jev is asked, and over what |
| `jev/transport/api.py` | Jev and GitHub HTTP clients | The only network code besides search |
| `jev/core/decide.py` | decide(), ship tiers, wave grouping | Decisions in code, not in the model |
| `jev/transport/wave_search.py` | Org wave search | Stops duplicate escalations across repos |
| `jev/output/apply.py` | Act stage | Labels, the Codex trigger, the sticky write |
| `jev/output/sticky.py` | Sticky rendering + marker state | The visible verdict and its memory |
| `jev/tests/test_behaviour.py` | Main suite, 157 checks | Thresholds, labels, escalation, sticky |
| `jev/tests/test_regressions.py` | Regression suites, 105 checks | Wave/tiers, test-gap corpus, marker persistence |
| `qodo-config/action.yml` | Qodo config delivery | Separate job, separate action |
## Version history

`VERSION` in `core/decide.py` is the decision-logic version. The
marker state schema stays `jev-tag:v1` across all releases; new
marker fields are additive only. The packaging version
(jev-action, header of `action.yml`) bumps when the carried
logic version changes; the packaging itself has not changed
since v1.0.0.

- v2.0.0 (2026-10-28): label guard, specialty labels, the
  warrant gate, paths-only Layer 1. Decisions across this
  boundary are not comparable to v1 runs.
- v2.0.1, v2.0.2: Layer 1 tokenizing and data-PII evidence fixes.
- v2.1.0: Codex mention folded into the sticky; JEV_MENTION_PAT
  owner-identity sticky path.
- v2.2.0: retry plus abstain, docs-only gate, Layer 1
  refinement, standalone Codex comment, dedicated security call
  with concurrence.
- v2.3.0: wave dedupe, Risk to ship tiers and review levels
  L0-L4 (record-only), test-gap rule, verdict-first sticky.
- v2.4.0: test-gap aim, post-warrants-stamp, effort distribution
  persisted in the marker.
- v2.4.1 (2026-12-04): marker also persists the owner and perf
  winner probabilities. No behaviour change.
- v2.5.0 (2026-12-11): cleanup release. Ships the standalone
  Codex dedupe fix from pr-agent-actions PR 8 under a proper
  bump, ruff formatting, header docstrings, deduped constants,
  tracked pycache removed.
- v2.6.0 (2026-12-11): reorganization and consolidation, no
  behaviour change. Modules grouped into core/, transport/ and
  output/ with job-clear names; thin modules merged; the
  version-named test suites became two behaviour suites; the
  duplicate jev copy in pr-agent-settings was deleted.
- v2.6.1 (2026-12-11): followability pass, no behaviour change.
  run.py split into the fetch and apply stages it was hiding,
  leaving a 212-line orchestrator; the @claude and Codex
  escalations renamed apart; comment blocks the v2.6.0 trim had
  cut mid-sentence restored whole; the dead codex_focus
  rendering and its tests deleted; stale descriptions in
  action.yml and the test header fixed. A fresh reader traced
  a PR through the new layout to verify.

## Operating notes

- Mode is controlled per repo by the `JEV_TAG_MODE` repository
  variable (`dry-run` or `apply`; default `apply` when unset).
- The sticky is written with the `JEV_MENTION_PAT` org secret
  when the wiring passes it, so the Codex mention in it is
  authored by a connected Codex user instead of
  github-actions[bot], whose mentions Codex ignores. Without
  the secret everything runs on the workflow token.
- How wired repos load the action, and why the load failure
  mode is a failed check rather than a silent skip, is covered
  in How we got here above.
- Self-tests, offline: `python3 jev/tests/test_behaviour.py`
  and `python3 jev/tests/test_regressions.py`. Lint and format:
  `ruff check jev/`, `ruff format --check jev/`.
- To ship a change: edit in pr-agent-actions, bump `VERSION`
  in `core/decide.py` and the header in `action.yml`, run the
  suites, merge through the fleet merge gate, then bump the
  pinned SHA in each wired repo, canary first.
