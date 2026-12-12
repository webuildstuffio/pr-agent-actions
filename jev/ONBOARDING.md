# Jev onboarding

Two readers, two parts. Part A is for a repo adopting Jev.
Part B is for whoever maintains Jev itself. The deep
reference (what Jev asks, what it decides, the measured
results) is [README.md](README.md) in this folder; this
guide is the shortest path to a working setup and to a safe
change.

## Part A: adopting Jev on a repo

### Prerequisites

- [ ] `.github/workflows/qodo-review.yml` in place, taken
  from the canonical wiring in
  webuildstuffio/gh-actions-and-skills. Do not hand-roll a
  variant; the wiring carries fleet fixes (job split,
  failure checks, drift-tested twin steps) that a copy made
  from memory will miss.
- [ ] Both actions pinned by full 40-char commit SHA, the
  `jev` action and the `qodo-config` action. Short pins do
  not work: GitHub rejects a 7-char SHA pin (422) and zero
  jobs run.
- [ ] The `JEV_MENTION_PAT` secret reaches this repo. With
  it, the sticky and the Codex mentions inside it are
  authored by a connected Codex user. Without it everything
  runs on the workflow token, and Codex ignores mentions
  authored by github-actions[bot], so the review triggers
  do not land.
- [ ] An OpenRouter key secret for the Jev job (the two
  Decisions API calls per PR).
- [ ] The Qodo key secret actually reaches this repo. An
  org secret with a selected-repositories list only reaches
  repos on that list. Worked example: icloud-photo-tagger
  was created after the org secret's repo list was set, so
  it is not on the list, its Qodo key arrives empty, and
  Qodo cannot run there until the org-side list is fixed.
  If Qodo does nothing on a new repo, check the key is
  non-empty before debugging the wiring.
- [ ] `packages: read` on the review jobs: the qodo-config
  action pulls the private pr-agent-config package with the
  job's own token.

### Rollout habit

- [ ] Canary first. Bump the pin on one repo (megamem is
  the fleet canary), watch a real PR get its sticky with
  the new version in the footer, then roll the rest.
- [ ] Mode is the `JEV_TAG_MODE` repository variable:
  `dry-run` to trial a wiring, `apply` for live. Default
  when unset is `apply`.

### Reading the sticky

- First line is the verdict: ship tier, review level,
  security band. That is the whole triage in one glance.
- Below it: the labels applied (to the PR and its linked
  issue), any flags (perf, test gap), and, since v2.7.0,
  one routing line: the Codex tier, the scan route, and the
  shadow records for Qodo and check depth.
- The HTML comment under the sticky is the hidden marker:
  machine state that lets the next run and the rechecks
  audit this PR. Not written for humans; leave it alone.

### The Codex auto-review flip

- Owner-only, done in the Codex UI, per repo.
- Flip a repo only after its v2.7.0 pin is live there.
  Flipping earlier leaves a gap where neither auto-review
  nor Jev invokes Codex.
- The per-repo checklist is issue 36 in this repo.

### What Jev will do on your PRs

- Label the PR and its linked issue (type, priority,
  effort, themes, and repo specialty labels where the repo
  has them), and maintain the verdict sticky.
- Invoke Codex: a security review when the post rule
  fires, a general review by default for the rest.
  Never both on one PR, never twice, and never when a
  Codex review is already on the PR.
- Route the security scan: deep at security band mid and
  up, a live decision since v2.7.0.
- Record Qodo would-skip and check-depth decisions in
  shadow. Shadow records change nothing that runs; they
  exist so the Dec 15 recheck can judge them before
  anything is enforced.

### What Jev will not do

- Never removes a label, and never re-adds one a human
  removed.
- Never gates a merge. The Jev job is advisory and
  continue-on-error; a load failure shows up as a failed
  Jev tagging check on the PR, which is the visibility
  working as designed, not a block.
- No pass at all on PRs that change no code files: the
  caller workflow's changes job skips both review jobs for
  markdown, docs, license and template-only changes.
- No new model questions for routing: the router spends
  only the scores Jev already produces.

## Part B: maintaining Jev

### Where things live

- Repo map, in reading order: the Appendix table in
  [README.md](README.md). Read `run.py` first; it is the
  orchestrator and names every stage.
- The tuned Qodo configuration is not here. It lives in
  webuildstuffio/pr-agent-settings and ships through the
  qodo-config action. This repo holds code and pins only,
  no tuning and no secrets.

### Tests, offline

```bash
python3 jev/tests/test_behaviour.py
python3 jev/tests/test_regressions.py
ruff check jev/
ruff format --check jev/
```

Current state: 311 checks across the two suites. A change
that moves a decision is not done until the suites pass and
a spot-proof has been run (perturb the constant in a scratch
copy, watch the kept tests fail, discard the scratch).

### Release process

- [ ] Bump `VERSION` in `jev/core/decide.py` and the
  version header in `jev/action.yml`. The two move
  together; the packaging version carries the logic
  version.
- [ ] Suites green, ruff clean.
- [ ] Open the PR, merge through the fleet merge gate
  only.
- [ ] Canary: bump the pin in megamem, verify a live Jev
  run on a real PR (sticky footer shows the new version,
  routing line present on v2.7.0 and later).
- [ ] Roll out fleet-wide, then census: read
  `.github/workflows/qodo-review.yml` at HEAD in every
  repo and count the pins. A rollout is done when the
  census says so, not when the PRs merge.
- [ ] Marker schema `jev-tag:v1` is additive only. Never
  rename or remove a persisted field; rechecks read
  markers written by older versions.

### Calibration discipline

- Every threshold constant in `core/decide.py` carries a
  one-line citation of the data behind it. A threshold
  change without replay evidence does not ship.
- Bands in the README routing calibration table are
  labelled Calibrated or Starting. A Starting band
  graduates only on judged data, never on vibes.
- Releases that move decisions are gated on replaying a
  judged corpus first. Two plausible changes were rejected
  on replay numbers in November; that is the system
  working.

### Doc discipline

- Three standing docs: the root README (high level), this
  guide, and jev/README.md (the deep reference). A new doc
  needs a reason the existing three cannot hold the
  content.
- Plain words, no filler, no em dashes. Every number in a
  doc names its source (a recheck, a backtest, a census)
  and its date; numbers from memory do not go in.

### Where the evidence lives

- Judged rechecks v3 to v7: the REPORT.md files in the
  fleet recheck archive (fleet workspace).
- The 1000-PR routing backtest (Dec 11):
  `~/workspace/jev-backtest-1000-2026-12-11/REPORT.md`,
  with replay data in its `data/` folder.
- Programme tracking: epic 26 in this repo. Its open
  children are the Dec 15 shadow recheck (issue 35), the
  owner auto-review flip checklist (issue 36), Qodo
  enforcement (issue 37), and the per-repo check
  catalogues (issue 38).
