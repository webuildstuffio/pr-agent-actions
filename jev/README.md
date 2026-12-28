# Jev PR tagging

Adopting Jev on a repo, or maintaining it? Start with
[ONBOARDING.md](ONBOARDING.md). This file is the deep
reference: what Jev asks, what it decides, and what the
measurements say.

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
- Dec 11, later: v2.7.0. The scores Jev already produced
  started deciding things: which Codex review a PR gets,
  how deep its security scan goes, and, in shadow for now,
  whether Qodo and the optional checks earn their attention
  on it. The full story is in the version history.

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
    CG[Codex general review]
    SC[Security scan<br/>deep or standard]
    SQ[Qodo + optional checks<br/>shadow routing record]
    W -->|uses: full-SHA pin| Q
    R -->|evidence as facts| Q
    Q -->|main sheet + state| J
    Q -->|security sheet + patch snippets| J
    J -->|probabilities per question| D
    D -->|labels| G
    D -->|sticky create or update| S
    D -->|post rule fires, once only| C
    D -.->|wave already posted: suppress| C
    D -->|general tier, once only| CG
    D -->|deep route, live decision| SC
    D -.->|would-skip + depth, shadow only| SQ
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
    F --> H{Security post rule fires?}
    H -->|yes| J{Same-wave PR already posted?}
    J -->|yes| K[Suppress: wave sibling]
    J -->|no| L[Standalone Codex<br/>security trigger]
    H -->|no| N{General tier?<br/>default, unless trivial,<br/>gated, or worth under 1.0}
    N -->|yes| O[Standalone Codex<br/>general trigger]
    N -->|no| I
    K --> I[Labels + sticky<br/>with the routing line]
    L --> I
    O --> I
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
| Codex general invocation (v2.7.0, live) | Routing default for non-security PRs, unless the trivial class (below), a gated class (docs-only, dependabot author), or the worth gate (next row). Security post takes precedence: never both | One standalone `@codex review` comment, once only: its own marker flag plus a comment scan, and an existing Codex review already on the PR is never doubled |
| Codex worth gate (v2.8.0, live) | codex_worth present and below 1.0, on a PR that would otherwise route general. Security, gated and abstained routes are never worth-gated; a missing codex_worth routes general (missing signals fail toward running) | No Codex post. The routing record shows the new `worth-skip` outcome with the worth value, and the sticky routing line names it. Qodo and the security scan are untouched by the gate |
| Routing: the trivial class | Every signal present and agreeing low: diff at most 10 lines in at most 2 files, P(changes_behavior) under 0.10, breakage_risk 0, P(low_risk) at 0.90, codex_worth at most 1, effort exactly effort:xs, security band low, no Layer 1 hit, no specialty pick, no perf flag. Any missing signal routes to run | The only skip band in the router: Codex none, Qodo would-skip, checks floor-only, scan would-skip-standard (the last three are shadow records) |
| Routing: security scan (v2.7.0) | Deep at band mid (0.40) and up, a Layer 1 security hit, or a fired post. Would-skip-standard only inside the trivial class AND zero never-skip file classes (dependency manifests and lockfiles, workflow and action definitions, auth/secrets/env-adjacent paths, install scripts) AND a diff stat that loaded | Deep is a live decision: it routes the repo's deep scan variant where one is wired, and is recorded where none exists yet. Would-skip-standard is shadow: recorded, the standard scan still runs |
| Routing: Qodo (v2.7.0) | Would-skip only in the trivial class or a gated class | Shadow: recorded in the marker and on the sticky, Qodo still runs. Enforcement waits on the Dec 15 shadow recheck |
| Routing: check depth (v2.7.0) | Extended adds from signals: perf flag adds perf-checks, breakage 3+ or blast 4+ adds full-test-suite. Floor-only only in the trivial class | Shadow: recorded. The mandatory floor is never an output: routing can only add optional checks or record would-skips |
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

Since v2.7.0 Jev is also the router. One line for the trust
posture: Jev has earned routing authority over reviewer and
scan depth, enforcement still graduates through shadow
evidence, and the mandatory floor is untouched in this
release. The Codex tiers and the deep scan route are live
decisions. Qodo would-skip, scan would-skip, and check depth
are shadow records in v2.7.0: they change nothing that runs,
they exist so the Dec 15 shadow recheck can judge them on
real PRs before anything is enforced. The @claude gate stays
record-only, and the ship tier and review level still route
nothing by themselves. The routing uses only the judgments
Jev already asks for, plus Layer 1 facts: no new questions,
no extra model call, so the calibration history stays
comparable.

The hidden marker in the sticky persists, per PR: the labels
applied to the PR and its issue, the Codex delivery flags
(security, standalone, and general since v2.7.0), the routing
record (all four decisions plus the signal values behind
them, so a recheck can audit every PR from markers alone),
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
| General-review invocation precision | Invoked general reviews that found something real / all general invocations | Not yet measured: general reviews were never judged while auto-review ran them. Baseline set by the Dec 15 shadow recheck and recheck v8 |
| Reviewer noise | Qodo and Codex comments on PRs that merged unchanged: attention spent on reviews that changed nothing | Not yet measured: the v2.7.0 shadow routing records are what make it countable. Baseline from the first shadow cycle |
| Review value on the skip class | Catches (findings that changed the PR) made by any reviewer on PRs in the trivial class / all reviews on those PRs | Backtest evidence, not a standing metric yet (1000 PRs, Dec 11): on the 10 skip candidates, historical review produced zero catches. Kody reported no issues on all 10, and the only 2 substantive reviewer comments in the set were false positives the owner rebutted in writing. Detail in Routing calibration below |
| Workflow share of the deep route | MORE-class PRs touching only `.github/workflows/` files / all MORE-class PRs. A routing cost: deep attention spent on CI file touches | 51.3% (361/704, 1000-PR backtest); 247 of the 361 are at most 10 lines. Tracked for the Dec 15 call, stated as a known cost of the deep route, not a defect: today deep is a recorded decision in most repos, and CI files are the supply chain |

### Routing calibration (v2.7.0)

The routing bands were replayed over the judged recheck
corpora before shipping (v5 to v7, 597 PRs, the same judges'
ground truth as the metrics above). What history could not
calibrate is labelled a starting band, to be re-calibrated by
the Dec 15 shadow recheck and recheck v8.

| Routing output | Band shipped | Historical N | Share | Misses | Status |
|---|---|---|---|---|---|
| Security scan deep | Band mid (0.40) and up, a Layer 1 security hit, or a fired security post | 597 judged | Deep share 51.9% (310/597): the band geometry is broad because half the corpus bands mid or high | 0 of 39 security ground-truth PRs (should-escalate or stamp-warranted) routed below deep, in every version window | Calibrated |
| Trivial class (Codex none, Qodo would-skip, checks floor-only, scan would-skip) | The full conjunction in the routing table above | 597 judged, subset the corpora can express | At most 4.7%: 28/597 pass even the expressible subset (breakage 0, no behavior change, low band, P(security) at most 0.10), and the full conjunction (size, effort, worth, low-risk, no Layer 1 hit) is narrower | 0 judged-bad outcomes in the 28 (no should-escalate, no warranted stamp, every label set judged correct). Five of the 28 carried a hard test-gap flag Jev itself raised and judges scored wrong; that is Jev's own flag erring, not a reviewer catching something, and the size conditions are what stand between those PRs and the real skip class | Calibrated as an upper bound; the size, effort, worth, and low-risk conditions are starting values the Dec 15 recheck re-judges on real would-skips |
| Codex general invocation | Default for every non-trivial, non-security, non-gated PR | No judged history: general reviews ran as Codex auto-review and were never scored | The remainder after security and trivial | Precision not measurable on history | Starting band |
| Codex worth gate (v2.8.0) | General tier only when codex_worth is at least 1.0; below it, worth-skip | 227 general-routed PRs (Dec 15 recheck window), the 30 finding PRs judged one by one | Keeps 150 of 227 posts, cuts 77 (34%) | Exactly 1 judged real catch in the cut set (megahealth #244, deleted regression tests). The rejected lines: 0.5 cuts 22% and misses none; 2.0 cuts 83% but misses 14 real catches. Findings discriminate: 41% of worth at/above 2 PRs had findings vs 8.7% below 2 | Validated starting band (single window; the next recheck re-judges it) |
| Check depth adds | Perf flag; breakage 3+ or blast 4+ | 597 judged | Extended set 21.3% (127/597) | Proxy only: of the 25 test-gap firings inside the set, 16 were judged correct | Starting band |

#### The 1000-PR backtest (Dec 11, after v2.7.0 shipped)

The routing table was replayed over 1000 PRs the night
v2.7.0 shipped: the 597 judged PRs above plus the 403 most
recent fleet PRs carrying a v2.4.1+ Jev marker. Only the 55
v2.7.0 PRs in that set carry the full signal values; the
other 945 are partial, so every skip figure from the
backtest is an upper bound. The real conjunction can only
remove candidates, never add them.

What it confirmed, and what it tightened:

- The judged-corpus calibration reproduces exactly. The
  replay's deep share over the same 597 is 310/597 (51.9%),
  and the expressible subset is the same 28 PRs, carrying
  exactly the same 5 test-gap flags. All 39 judged
  security-relevant PRs route MORE; zero sit in the
  standard class or the skip candidates.
- The skip bound tightened from 4.7% to 1.0%. The full
  conjunction over the 1000 leaves 10 candidates (1.0%),
  against the 4.7% the expressible subset of 597 allowed.
  The 1.0% figure is now the operative bound; the 4.7%
  stays in the table above as the record of what the
  subset could express. Class split over the 1000: skip
  at most 10 (1.0%), standard 286 (28.6%), MORE 704
  (70.4%). The recent stratum is MORE-heavy because the
  window was rollout and template-wave traffic.
- All 10 candidates were read one by one, diff plus
  historical review comments: 10 justified, 0 borderline,
  0 unjustified. Kody found nothing on any of the 10, and
  the only 2 substantive historical reviewer comments in
  the set were false positives the owner rebutted in
  writing. On this class, review produced noise, not
  catches.
- The five named nearest misses would not actually skip.
  folio-app #3395 fails the size condition alone (12 lines
  against the 10-line cap) and wrist.gallery #171 fails it
  at 13 lines; the three megamem PRs fail size and effort.
  The calibration's hardest cases are excluded by
  conditions the calibration itself could not express.
- On the 55 live v2.7.0 records, zero PRs reach
  P(low_risk) at or above 0.90 and zero have
  P(changes_behavior) below 0.10. The model essentially
  never certifies a PR that strongly on either axis, so
  the true skip rate is likely well under the 1.0% bound.
  The Dec 15 shadow recheck, running on v2.7.0 records
  only, is the first measurement that can state it.
- Docs-only PRs can never reach the skip band, by
  construction: docs-only is a gated class, and the
  trivial conjunction requires the gated value to be
  empty, so a docs PR is excluded before any score is
  consulted. A secret hunt over all 23 skip-class and
  docs diffs in the corpus found zero real credentials;
  the only credential-shaped strings were 9 IndexNow
  site-verification keys, which are public by design. The
  mixed case holds too: folio-app #3682 is 87.5% docs,
  but its SQL migration keeps it ungated and routes it
  MORE. No docs never-skip rule is needed.
- The deep route's known cost: 361 of the 704 MORE PRs
  (51.3%) touch only `.github/workflows/` files, and 247
  of those are at most 10 lines; the extreme case is
  emf.exposed #394, a trailing-blank-line deletion routed
  deep on path alone. This is a price tag for the Dec 15
  discussion, not a defect found: today the deep route is
  a recorded decision in most repos rather than an
  executed expensive scan, and CI files are the supply
  chain.
- Verdict on enforcement: the backtest found zero
  must-fix items. Nothing in it blocks graduating the
  shadow outputs on safety grounds; the Dec 15 recheck
  still owns that call.

#### The worth-gate validation (Dec 21)

The Dec 15 recheck ran, and its verdict on the shadow
outputs was KEEP SHADOW: the live would-skip class was
empty in the window, so there was no live skip evidence to
enforce on. The recheck did produce the dataset the worth
gate ships on: 227 general-routed PRs with persisted
codex_worth values and their Codex auto-review outcomes.
Every PR whose completed review had findings (30) had its
actual Codex comments read and judged one by one.

- Findings rate by worth: 41% of PRs at worth 2.0 and up
  had findings (14 of 34 completed reviews), against 8.7%
  below 2.0 (16 of 184). The signal discriminates; the
  question was only where the line sits.
- At the shipped line, 1.0: 77 of 227 general posts cut
  (34%), exactly 1 judged real catch in the cut set
  (megahealth #244: the PR deleted the route-core
  regression tests, a P2 Codex caught). At 0.5: 22% cut,
  zero real misses. At 2.0: 83% cut, 14 real misses,
  rejected. The owner picked 1.0 on this table.
- Caveats, stated in the validation report itself: one
  3.4-day window, rollout-heavy traffic, and 10 of the 16
  low-worth finding PRs were upgrade.tools content PRs
  (worth may undervalue content-accuracy work). The band
  ships as a validated starting band; the next recheck
  re-judges it on live worth-skip records.
- The saving is conditional: on a worth-skip PR Jev posts
  nothing, but while Codex auto-review is still on in a
  repo, Codex reviews anyway. The 34% lands per repo only
  after the owner turns auto-review off there (issue 36).
- The same recheck found the marker did not record why a
  general invocation was suppressed by dedupe, forcing
  comment archaeology. v2.8.0 records it:
  `codex_suppressed_reason` on the routing record
  (existing-review, human-mention, already-posted,
  post-failed, or none).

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
weekly review-stack audit, in the fleet's recheck archive,
the 1000-PR routing backtest of Dec 11
(`~/workspace/jev-backtest-1000-2026-12-11/REPORT.md` in the
fleet workspace, replay data in its `data/` folder), and
the codex_worth gate validation of Dec 21
(`~/workspace/proactivity/jev-codex-worth-validation-2026-12-21/REPORT.md`).

## How it helps

- Every PR arrives pre-triaged: labels, a verdict-first sticky,
  a ship tier and a review level, in about a minute.
- Security attention goes to the PRs that earned it: at v7
  precision, about 3 of 4 escalations were genuinely
  security-relevant, and 10 of 11 warranted escalations
  fired.
- Consistency across 45 repos: one schema, one decision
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
- The routing programme is tracked in epic 26 of this repo.
  Its graduation path: the Dec 15 shadow recheck (issue 35)
  returns an ENFORCE / NARROW / KEEP SHADOW verdict on the
  shadow outputs, which gates Qodo enforcement (issue 37)
  and the per-repo check catalogues (issue 38). The owner
  flips Codex auto-review off per repo once its v2.7.0 pin
  is live (issue 36): flipping earlier leaves a gap where
  neither auto-review nor Jev invokes Codex.
- The Dec 11 1000-PR backtest (Routing calibration, above)
  found zero must-fix items before enforcement, and left
  three tuning candidates for the Dec 15 recheck to decide
  on live records. T1: keep the size cap as shipped;
  relaxing it to 20 lines in 3 files only moves the skip
  candidates from 10 to 17 per 1000, all clean shapes, so
  there is no pressure to move early. T2: consider adding
  P(security) at most 0.10 to the trivial conjunction; it
  removes exactly one candidate per 1000
  (gh-actions-and-skills #221, a jscpd pin bump at
  P(security) 0.14, itself read and judged justified), and
  makes the band's story cleaner: skip only when the
  security probability is negligible, not merely below the
  mid band. T3, a design constraint for the Qodo
  enforcement work (issue 37): enforcement scopes to the
  trivial class only, never the gated class, so docs-only
  PRs keep Qodo review. The backtest also priced the deep
  route's workflow share (51.3% of MORE) for the same
  Dec 15 discussion; narrowing it is an option there, not
  a proposal from the backtest.
- From the parallel review of this codebase: transport
  validation (issue 13) and parser fuzzing (issue 15) shipped
  inside v2.7.0, because the router acts on those scores and
  parses that state. Typed data contracts plus a CI gate
  (issue 14) are deferred past v2.8.0 (which shipped as the
  worth gate instead) with the reason recorded on the
  issue. The language stays Python by settled decision.
- The worth gate's live effect gets measured at the next
  recheck: posts actually cut on worth-skip records, and
  any missed-catch reports on worth-skip PRs, judged the
  same way the Dec 21 validation judged the finding PRs.
  The Dec 15 recheck tracker (issue 35) carries the note.

## Appendix: the code, file by file

| File | What | Why it exists |
|---|---|---|
| `jev/action.yml` | Composite action | How wired repos load everything below |
| `jev/run.py` | Orchestrator (read this first) | One PR pass, stage by stage, in order |
| `jev/transport/fetch.py` | Fetch stage | Builds the PR bundle every stage reads |
| `jev/core/rules.py` | Layer 1 rules, label schema | The deterministic evidence layer |
| `jev/core/questions.py` | Job sheet + state builders | What Jev is asked, and over what |
| `jev/transport/api.py` | Jev and GitHub HTTP clients, answer validation | The only network code besides search; malformed Decisions answers fail closed here |
| `jev/core/decide.py` | decide(), ship tiers, wave grouping, the routing table | Decisions in code, not in the model |
| `jev/transport/wave_search.py` | Org wave search | Stops duplicate escalations across repos |
| `jev/output/apply.py` | Act stage | Labels, the Codex triggers, the sticky write |
| `jev/output/sticky.py` | Sticky rendering + marker state | The visible verdict and its memory |
| `jev/tests/test_behaviour.py` | Main suite, 200 checks | Thresholds, labels, escalation, routing, transport validation |
| `jev/tests/test_regressions.py` | Regression suites, 111 checks | Wave/tiers, test-gap corpus, marker persistence, parser fuzz |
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
- v2.7.0 (2026-12-11): Jev becomes the reviewer and scan
  router. Capabilities: a routing table in decide() decides
  four outputs per PR from the existing scores plus Layer 1
  facts, with no new questions and no extra model call. The
  Codex general invocation is live: non-security PRs get a
  standalone `@codex review` from Jev by default, fire-once,
  security invocation takes precedence, an existing Codex
  review is never doubled, and docs-only and dependabot PRs
  never fire. The security scan gains a named route: deep is
  a live decision at band mid (0.40) and up, and
  would-skip-standard starts in shadow behind the router's
  hardest exclusions (manifests, lockfiles, workflows, auth
  and env-adjacent paths, install scripts). Qodo would-skip
  and optional-check depth also start in shadow, recorded in
  the marker with their signal values and shown as one
  routing line on the sticky, the only visible sticky change
  for PRs that do not invoke. Thresholds shipped with
  calibration labels, replayed over 597 judged PRs (rechecks
  v5 to v7): the security deep route is calibrated (zero
  misses on 39 ground-truth PRs), the trivial skip class is
  calibrated as an upper bound (at most 4.7% of PRs, zero
  judged-bad outcomes), and the general-invocation and
  check-depth bands are starting bands. Also in this release:
  Decisions answers are validated at the transport boundary
  and fail closed (issue 13), the comment parsers gained
  a seeded fuzz suite (issue 15), and bare GitHub default
  labels (bug, documentation, duplicate, enhancement,
  question) are no longer misread as repo specialties
  (pr-agent-settings issue 38). Graduation path: the Dec
  15 shadow recheck judges every shadow record on real PRs
  and returns the ENFORCE / NARROW / KEEP SHADOW verdict
  that gates enforcement (epic 26). Adopters have nothing to
  do beyond the pin bump; per repo, the owner turns Codex
  auto-review off only after the v2.7.0 pin is live there.
- v2.7.1 (2026-12-17): instrumentation only, no behaviour
  change. The sticky marker gains a set-or-clear
  `jev_error_class` field on abstentions: "key-missing" when
  the terminal error is the OpenRouter key not set for the
  repo, "model-unavailable" for provider or transport
  failures after retries. For the key-missing class only,
  the sticky verdict line and degraded warning say the
  OpenRouter key is not set for this repo instead of "model
  unavailable". Healthy runs carry no field, and every other
  sticky stays byte-identical. Motivated by the 2026-12-14
  org secret truncation: 19 wired repos lost key access,
  Jev abstained with the key error in the workflow log, but
  the marker carried no error field, so the weekly audit
  read the abstentions as model unavailable and the incident
  ran 3 days undetected.
- v2.8.0 (2026-12-21): the worth gate. The general Codex
  invocation now fires only when codex_worth is present and
  at least 1.0; below the line the routing record shows the
  new worth-skip outcome and Jev posts nothing, while Qodo
  and the security scan run exactly as before. Security,
  gated and abstained routes are never worth-gated, and a
  missing codex_worth still routes general. Evidence: the
  Dec 21 validation over the Dec 15 recheck window (227
  general-routed PRs, finding PRs judged one by one) priced
  the line at 1.0: 77 posts cut (34%), exactly 1 judged real
  catch missed, against 0 missed at 0.5 (22% cut) and 14
  missed at 2.0 (83% cut, rejected). The band ships as a
  validated starting band, not calibrated; the next recheck
  re-judges it. Also in this release: the routing record
  gains `codex_suppressed_reason`, so a suppressed general
  invocation carries its dedupe reason in the marker (the
  Dec 15 recheck had to reconstruct it from comments), and
  a dead datetime re-export left by the transport refactor
  is removed so ruff is clean again. One behaviour caveat:
  the saving lands per repo only after the owner turns
  Codex auto-review off there (issue 36); until then a
  worth-skip PR is still reviewed by auto-review.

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
