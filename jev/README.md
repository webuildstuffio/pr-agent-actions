# Jev PR tagging

`run.py` is the fleet's Jev decision-model tagging step. It
runs as its own `Jev tagging` job in wired repos' `qodo-review.yml`
(canonical wiring: webuildstuffio/gh-actions-and-skills, current
v3.9.7), in parallel with the pr-agent job, so its labels, security
trigger, and sticky comment land independently of the suggestions
run. Decision logic lives in `core/decide.py`; the file map is
the appendix of [../docs/PRODUCT-BRIEF.md](../docs/PRODUCT-BRIEF.md).

For one PR, the step:

1. Gathers PR state (PR text, changed files, linked issue, repo
   tier from the `rr-tier` property, README and AGENTS.md
   excerpts).
2. Runs deterministic Layer 1 path rules: directory semantics over
   changed paths (auth, secrets, payments, data-PII, infra,
   dependency manifests, sensitive filenames such as `.env*`,
   `*.pem`, `*.key`, `credentials*`), yielding per-category
   evidence lists. There is no text or keyword scan; Jev reads the
   text itself.
3. Asks Jev (`typesafe/jev-1.14`, OpenRouter Decisions API) one
   request with the full label job sheet (security, type, priority,
   themes, effort, owner labels, plus record-only Codex-worth and
   low-risk signals), with the Layer 1 evidence shown as facts,
   not conclusions.
4. Adds schema-v4.2 labels to the PR and its linked issue. Since
   v2.2.0 the security questions are re-asked in a dedicated call
   whose state adds targeted patch snippets for security-relevant
   files, and its answers govern the security decision. When the
   post rule fires (a security route plus model concurrence at
   P >= 0.40, or a critical-filename hit), the
   `@codex security review` trigger is rendered once as a
   delimited section inside the sticky comment, with Jev's focus
   lines, AND posted once as a standalone comment containing only
   the trigger line: controlled probes (repo-review #680,
   megahealth #131) proved Codex ignores the in-sticky mention
   and answers the standalone one. The sticky is created and
   PATCHed with the `JEV_MENTION_PAT` org secret when the wiring
   passes it through, so the sticky and the mention in it are
   authored by a connected Codex user instead of
   github-actions[bot], whose mentions Codex ignores; without the
   secret everything runs on the workflow token as before. The
   type:security label additionally requires a warrant: a hard
   path hit, or Jev's own verdict with category agreement (its
   category answer is not "none") at mid band or higher, or a
   high-confidence secrets-in-text detection, or (since v2.4.0) a
   fired Codex post: the post rule is the stricter gate, so a PR
   that earns a security review carries the type. A bare mid-band
   probability with category "none" that earns no post still
   bands the PR without applying the security type.

Guardrails: Jev can only upgrade security, never downgrade a
Layer 1 hit or a human label; the step never removes labels;
labels a human removes after the step applied them are never
re-added on that PR (tracked in a `<!-- jev-tag:v1 ... -->`
marker comment); priority is clamped by repo tier; the step
fails open (warning + exit 0) so it can never break the Qodo job.
Since v2.2.0 the model call retries (3 attempts, ~20s timeouts,
backoff) and a run whose call still fails ABSTAINS: it applies
nothing beyond a Layer 1 security stamp and flags the sticky as
model-unavailable, instead of applying the manufactured fallback
set the 2026-11-03 audit scored wrong 24 of 24. Also since
v2.2.0: a docs-only PR cannot earn a model-route security stamp
(prose about security is not a security change); an
infrastructure directory hit alone is evidence-only; and session
words are scoped out of test paths. (A manifest version-diff
sub-rule was built and dropped before release: the pilot replay
showed it removing warranted stamps.)

## How wired repos load the script

Since jev-action v1.0.0 (2026-11-04), the step is packaged as a
composite action (`jev/action.yml` in this repo), and wired repos
load it from this public repo by full commit SHA:

```yaml
uses: webuildstuffio/pr-agent-actions/jev@<full-40-char-SHA>
```

A public consumer repo can never resolve an action from a private
repo, which is why this repo is public. The full-SHA pin is the
integrity mechanism. This repo has no wiring of its own: nothing
runs Jev on this repo's own PRs.

History: the v1/v2 wiring fetched the files over their
`raw.githubusercontent.com` URLs at a pinned SHA and verified
SHA256 digests before executing. That only worked while
pr-agent-settings was public; once it went private the fetch
returned 404, the step's fail-open design absorbed the error
silently, and Jev processed nothing fleet-wide from 2026-11-01
16:41Z until the v1.0.0 packaging fix. The digest check retired
with the raw fetch. The wiring (template v3.6.1) also moved Jev
out of the `suggest` job into its own job: a `uses:` reference
resolves when its job is prepared, before any step runs, so as a
step an unresolvable pin failed the whole Qodo job at preparation
and no suggestion ever ran (probe folio-app#3233). As its own
job, a load failure fails only that job and surfaces on the PR as
a failed `Jev tagging` check; a step-level failure posts the same
check via the API from a follow-up step. The job is
continue-on-error and never gates a merge, so Jev can never pass
silently or block Qodo again.

## Updating

This repo is the canonical Jev source (verified 2026-12-11: fleet
pins point here, and pr-agent-settings has had no jev/ commit
since the v2.4.1 build). The old port-from-settings workflow is
retired.

To ship a Jev change:

1. Edit here, on a branch. Bump `VERSION` in `core/decide.py` for any
   decision-logic change, and the header version in
   `jev/action.yml` when the carried logic version changes.
2. Run all four self-test suites (below) and `ruff check` plus
   `ruff format --check` over `jev/`.
3. Merge through the fleet merge gate. The merge commit SHA is
   the new fleet pin.
4. Bump the pinned SHA in each wired repo's `qodo-review.yml`
   `uses:` line, canary on one repo first and watch a live Jev
   run go green, then roll out to the rest. Wirings also stamp
   the version as a `# jev-tag vX.Y.Z` comment above the step;
   keep it in sync with `VERSION`.

Mode is controlled per repo by the `JEV_TAG_MODE` repository
variable (`dry-run` or `apply`; default `apply` when unset).
Python 3 standard library only.

Self-tests (offline, no network, no keys; each exits non-zero on
any FAIL):

```bash
python3 jev/tests/test_behaviour.py    # main suite
python3 jev/tests/test_regressions.py  # wave/tiers, test-gap corpus, marker persistence
```

## Version history

`VERSION` in `core/decide.py` is the decision-logic version (currently
v2.6.0). The marker state schema stays `jev-tag:v1` across all of
these; new marker fields are additive only. The packaging version
(jev-action, header of `jev/action.yml`, currently v1.4.0) bumps
when the carried logic version changes; the packaging itself has
not changed since v1.0.0.

- v2.0.0 (2026-10-28): the combined release: label guard,
  specialty labels, new questions, the warrant gate, and the
  paths-only Layer 1 (keyword evidence deleted). Decisions across
  this boundary are not comparable to v1 runs.
- v2.0.1: dotted compound stems (auth.service.ts) tokenize on
  dots too, restoring their Layer 1 evidence.
- v2.0.2: data-PII Layer 1 hits matched only by tech words (d1,
  migration, bare .sql) are data evidence, not security evidence.
- v2.1.0: Codex mention folded into the sticky (delimited
  section, not a separate comment); sticky uses the
  JEV_MENTION_PAT token.
- v2.2.0 (2026-11-06 plan): the top-5 improvement package: retry
  plus abstain, the docs-only gate, Layer 1 refinement, the
  standalone Codex comment, and the dedicated security call with
  escalation concurrence.
- v2.3.0 (2026-11-14): wave dedupe for escalation posting (same
  normalized title plus identical file-path set across repos
  within about 24 hours posts on the first instance only,
  critical hits always post); the Risk to ship composite
  (breakage_risk score plus changes_behavior feeding a
  deterministic ship tier and review levels L0-L4 in decide();
  record-only, printed in the sticky, never a merge gate); the
  test-gap Layer 1 rule plus tests_cover_change question (sticky
  line only); and the sticky verdict-first redesign with the
  Codex delivery state printed honestly.
- v2.4.0 (2026-11-21): the recheck-v5 package: the test-gap flag
  is suppressed when Jev's own changes_behavior answer says no
  runtime behavior change; Rust `*_tests` paths classify as
  tests; `*.config.*` basenames and `data/` files classify as
  config/data instead of behavior; a fired Codex post now also
  warrants the security type; the Deep + L1 verdict line names
  the human deep review it calls for; and the effort winner
  probability and margin are persisted in the marker so the
  abstention refit has data. Two post-route widenings proposed
  after recheck v3 were replay-rejected and are deliberately not
  here (the numbers are in the recheck v5 report).
- v2.4.1 (2026-12-04): instrumentation only: the marker also
  persists the owner-decision, owner-mustdo and perf-risk winner
  probabilities, so the 0.90 owner bar and the 0.70 perf bar
  become judgeable by a future recheck. No behaviour change.
- v2.5.0 (2026-12-11): cleanup release, no behaviour change.
  Ships the standalone-Codex dedupe fix that merged in PR #8
  without a version bump (dedupe keys on
  codex_standalone_posted plus a comment scan, not the legacy
  v2.1.0 flag, which had silently dropped escalations for PRs
  first processed under v2.1.0). Also: ruff formatting across
  all modules, a header docstring on every module, the generic
  label constants deduped into jev_layer1, the dead duplicate
  snippet constants removed from jev_sheet, tracked `__pycache__`
  removed from git, and this docs consolidation.
- v2.6.0 (2026-12-11): reorganization and consolidation, no
  behaviour change. The flat jev_*.py modules moved into
  core/, transport/ and output/ with job-clear names (run.py is
  the entry point); thin modules merged (marker into sticky,
  ship tiers into decide, the two HTTP clients into
  transport/api.py, state assembly into questions); the
  version-named test suites merged into test_behaviour.py and
  test_regressions.py; comments cut roughly in half; the
  pr-agent-settings jev copy deleted (that repo now uses this
  action by pin like every other adopter).
