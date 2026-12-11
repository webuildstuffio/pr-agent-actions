# Jev in production: the webuildstuffio fleet deployment

Walkthrough prepared for our call with the Jev team, 2026-12-11.
It covers what we run, how it is wired, what the measured results
look like after six weeks in production, and what we learned the
hard way. Every number below cites the report it came from; the
recheck reports are the fleet's own judged audits, run against
human-reviewed ground truth.

## What Jev does for us

Every pull request in the fleet (44 wired repos) gets a Jev pass
in its own `Jev tagging` job, in parallel with the Qodo pr-agent
review. Jev labels the PR and its linked issue from the fleet
label schema (type, priority, themes, effort, owner flags, repo
specialty labels), prints a verdict-first sticky comment with a
record-only ship tier and review level, and decides whether the
PR earns a standalone `@codex security review` escalation.

The split we settled on, following the TypeSafe guidance that
judgments belong in the model and decisions in code:

- Deterministic rules (Layer 1) own the obvious cases: path
  evidence for auth, secrets, payments, data, infra, manifests,
  and sensitive filenames. No keyword scan of PR text.
- Jev judges the rest: it answers a fixed job sheet over the PR
  state and returns probabilities, never final labels.
- Code decides: `decide()` thresholds the full probability
  distribution, applies the warrant gate for the security type,
  clamps priority by repo tier, and enforces the guardrails
  (never remove a label, never re-add a human-removed label,
  security can only be upgraded).

## Flow

```mermaid
flowchart TD
    A[PR opened or updated] --> B[Layer 1 deterministic path rules]
    B --> C[Jev job sheet call<br/>labels, priority, effort, themes]
    C --> D{Model call failed<br/>after retries?}
    D -->|yes| E[Abstain: Layer 1 security<br/>stamp only, sticky flagged]
    D -->|no| F[decide: thresholds over the<br/>full probability distribution]
    F --> G[Dedicated security call<br/>with targeted patch snippets]
    G --> H{Warrant gate and<br/>post rule}
    H -->|no post| I[Labels + sticky comment]
    H -->|post fires| J{Same-wave PR already<br/>posted within 24h?}
    J -->|yes| K[Suppress, mark wave sibling]
    J -->|no| L[Standalone @codex security<br/>review comment posted]
    K --> I
    L --> I
    I --> M[Codex review, Qodo suggestions,<br/>human review proceed in parallel]
    M --> N[Merge through the fleet merge gate]
    E --> I
```

## Measured results

Rechecks are full judged audits: every processed PR in the window
is re-scored against its final human-reviewed state. Coverage is
processed PRs over created PRs; reliability is runs that completed
without a processing failure; judged accuracy is agreement with
ground truth on the judged sample.

| Window | Jev | Coverage | Reliability | Judged accuracy | Codex delivery |
|---|---|---|---|---|---|
| Baseline, to Nov 6 | v2.1.0 | 94.9% | 87.7% (213/243) | 89.2% strict (186) | 0/137 |
| Nov 11 recheck | v2.1.0 | 95.9% (675/704) | 100% | 73.0% (400 sample) | 0/396 automated |
| Recheck v3, Nov 14 | v2.2.0 | 87.8% (89.4% excl. dependabot) | 100% | 77.3% (141) | 13/53 |
| Recheck v4, Nov 14 | v2.3.0 | 95.3% (102/107) | 100% | 98.3% (58, wave corpus) | 2/2 |
| Recheck v5, Nov 17 | v2.3.0 | 93.4% (95.1% excl. dependabot) | 100% (212/212) | 82.9% (211) | 23/23 |
| Recheck v6, Nov 26 | v2.4.0 | 97.3% (218/224) | 100% (218/218) | 81.7% (218) | 8/9 |
| Recheck v7, Nov 30 | v2.4.0 | 93.9% (168/179) | 100% (168/168) | 91.1% (168) | 13/13 |
| Week of Dec 10 audit | v2.4.1 | 96.1% excl. docs-only and dependabot (418 of 537 created) | 100% | n/a | 70/70 |

Sources, in order: `jev-plan-2026-11-06/PLAN.md`;
`jev-quality-recheck-2026-11-11/work/metrics_final.json`;
`jev-recheck-v3-2026-11-14/REPORT.md`;
`jev-recheck-v4-2026-11-14/REPORT.md` and `work/metrics_v4.json`;
`jev-recheck-v5-2026-11-17/REPORT.md`;
`jev-recheck-v6-2026-11-26/REPORT.md`;
`jev-recheck-v7-2026-11-30/REPORT.md`; the Dec 10 weekly
review-stack audit (537 created, 418 processed, 70 of 70 Codex
security deliveries, no new failure class).

Reading the trend: reliability went from 87.7% to a sustained
100% once the retry-plus-abstain design landed in v2.2.0. The
early Codex delivery zeros were not a Jev judgment problem: the
trigger sat inside the sticky comment, which Codex ignores, and
the mention was authored by github-actions[bot], which Codex
also ignores. The standalone comment authored through a connected
user token fixed delivery, and v7 plus the Dec 10 week show it
holding at 100% of escalations. Judged accuracy moves with the
corpus mix; the two dips (v3, v6) were each traced to named
failure classes and fixed or replay-rejected with numbers, not
tuned by feel.

## Version history, short form

- v2.1.0: Codex mention folded into the sticky; owner-identity
  sticky token.
- v2.2.0: retry plus abstain, docs-only gate, Layer 1 refinement,
  standalone Codex comment, dedicated security call with
  concurrence. The reliability release.
- v2.3.0: wave dedupe, Risk to ship tiers and review levels
  L0-L4 (record-only), test-gap rule, verdict-first sticky.
- v2.4.0: test-gap aim, post-warrants-stamp, effort distribution
  persisted in the marker.
- v2.4.1: marker also persists owner and perf winner
  probabilities, making the 0.90 and 0.70 bars judgeable.
- v2.5.0: cleanup release, no behaviour change; ships the
  standalone-Codex dedupe fix and the docs consolidation.

Full history with rationale: `jev/README.md`.

## What we learned

1. Fail-open hides outages. When pr-agent-settings went private,
   the raw file fetch started returning 404 and the fail-open
   design absorbed it silently: Jev processed nothing fleet-wide
   from 2026-11-01 16:41Z, and 241 PRs were missed before anyone
   noticed. The fix was structural (composite action loaded by
   full-SHA `uses:`, load failures post a failed `Jev tagging`
   check) and the rule ever since is that a Jev failure must be
   visible on the PR, never silent.
2. A fallback is worse than an abstention. The pre-v2.2.0
   degraded mode applied a manufactured label set when the model
   call failed; the Nov 3 audit scored it wrong 24 of 24. Now a
   failed call applies nothing beyond a Layer 1 security stamp
   and says so on the sticky.
3. Delivery is a separate problem from judgment. Jev's
   escalations were correct long before Codex acted on them.
   Probes on real PRs (repo-review #680, megahealth #131) showed
   Codex answers a standalone trigger comment from a connected
   user and ignores both in-sticky mentions and bot authors.
4. Changes earn their place by replay. Every judgment change
   since v2.2.0 was gated on replaying a judged corpus first.
   Two plausible post-route widenings were rejected on replay
   numbers (13 false posts against 2 catches; 1 catch against up
   to 5 false posts), and ship-tier geometry stayed unchanged
   after replay showed every tightening flipped more correct
   tiers than wrong ones.
5. Persist the probabilities. Two thresholds (owner 0.90, perf
   0.70) were structurally unauditable for weeks because
   `decide()` computed the winner probabilities and discarded
   them. v2.4.1 persists them in the hidden marker, so the next
   recheck can judge the bars themselves.

## Open items we would value Jev-side input on

- The owner and perf thresholds are now measurable for the first
  time; recheck v8 will score them, and we expect a refit
  conversation after that data lands.
- Effort abstention: the effort winner probability and margin
  have been persisted since v2.4.0, so a distribution-shape
  abstention policy can be fitted on real data instead of a
  single confidence cut.
- Wave dedupe currently keys on normalized title plus identical
  file-path set across repos within 24 hours. It works, and it
  is crude; a model-side wave signal would be a better input if
  one existed.
