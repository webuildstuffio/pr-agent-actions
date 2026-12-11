# Index: every folder and file in pr-agent-actions

This repo holds two composite actions and their docs. Nothing
else lives here: no workflows, no CI, no secrets. The fleet loads
both actions by full 40-char commit SHA.

## Root

| File | What it is |
|---|---|
| `README.md` | Entry point: what the two actions are, why the repo is public, and why the tuned Qodo config is not here. |
| `dependabot.yml` | Org-standard Dependabot config (Actions-only variant). |
| `.gitignore` | Python cache junk (`__pycache__/`, `.ruff_cache/`, `*.pyc`). Added in v2.5.0 after tracked `.pyc` files were removed from `jev/`. |
| `docs/INDEX.md` | This file. |
| `docs/JEV-CALL-WALKTHROUGH.md` | The Jev deployment walkthrough: architecture, flow, measured results, lessons. Prepared for the call with the Jev team. |

## jev/

The Jev PR tagging action. Canonical source for all Jev code
since v2.5.0 (2026-12-11); before that, releases were built in
pr-agent-settings and ported here.

| File | What it does |
|---|---|
| `action.yml` | Composite action definition (jev-action v1.4.0). Checks out nothing itself; the wiring job provides the workspace. Its steps run `jev_tag.py`. |
| `README.md` | Design and operations doc: the four-stage pass, guardrails, how wired repos load the action, the update procedure, and the full version history. |
| `jev_tag.py` | Entry point. Gathers PR state, runs Layer 1, makes the two Jev calls, applies labels, maintains the sticky, posts the standalone Codex trigger. |
| `jev_lib.py` | Decision core: `decide()` and `plan_labels()` turn rule hits plus model probabilities into label decisions. Also the re-export hub for the split modules, and home of `VERSION`. |
| `jev_layer1.py` | Layer 1: label schema constants, specialty catalog helper, deterministic path rules, test-gap detection. Runs before any model call. |
| `jev_sheet.py` | The job sheet: fixed `QUESTIONS`, per-PR `build_questions()`, and `security_questions()` for the dedicated security call. |
| `jev_state.py` | State assembly for both calls, inside fixed byte budgets; the security state adds targeted patch snippets. |
| `jev_call.py` | The Decisions API call: endpoint, model constant, retry with backoff, `JevError`. |
| `jev_gh.py` | Minimal GitHub REST client (`Gh`, `GhError`) used by the entry point and the wave adapter. |
| `jev_marker.py` | The hidden `jev-tag:v1` marker comment: parsing and rendering the one-shot state (human vetoes, delivery flags, persisted probabilities), plus Codex review-state parsing. |
| `jev_present.py` | Presentation: sticky comment body, escalation section, standalone trigger text, user-facing label matcher. The sticky layout is a tested contract. |
| `jev_ship.py` | Pure logic: ship tier, review levels L0-L4, wave grouping keys. No I/O. |
| `jev_wave.py` | Wave dedupe adapter: org search for an earlier same-wave PR that already posted, plus trigger delivery and author checks. |
| `jev_tag_test.py` | Main offline self-test suite. Run directly with python3, exits non-zero on any FAIL. |
| `jev_v23_test.py` | Offline suite for the v2.3.0 package (wave dedupe, ship tiers, review levels, test gap). |
| `jev_v24_test.py` | Offline suite for the v2.4.0 package, replaying the recheck-v5 judged corpus cases. |
| `jev_v241_test.py` | Offline suite for the v2.4.1 instrumentation, including the proof that the visible sticky is byte-identical for inputs differing only in sub-bar probabilities. |

## qodo-config/

| File | What it does |
|---|---|
| `action.yml` | Composite action (v2.0.0, unchanged by the v2.5.0 cleanup). Pulls the private `ghcr.io/webuildstuffio/pr-agent-config` package with the caller job's `GITHUB_TOKEN` and extracts `.pr_agent.global.toml` into the workspace. The tuned config itself lives in pr-agent-settings, never in this repo. |

## What was removed in the v2.5.0 cleanup, and why

- Tracked `jev/__pycache__/*.pyc` files: build junk that should
  never have been committed. `.gitignore` now covers them.
- The 78-line version changelog comment above `VERSION` in
  `jev_lib.py`: the same history was maintained in three places
  (that comment, `jev/README.md`, the `jev/action.yml` header),
  which is how the docs drifted. It now lives only in
  `jev/README.md` under Version history.
- The long changelog headers in `jev/action.yml`: replaced with a
  short current-version note pointing here and at the README.
- Duplicate constants: `GENERIC_LABELS`, `SPECIALTY_MIN` and
  `SPECIALTY_CAP` were defined identically in `jev_layer1.py` and
  `jev_lib.py`; `jev_layer1.py` is now the single source and
  `jev_lib` re-exports them. The dead `SNIPPET_*` duplicates in
  `jev_sheet.py` were deleted; the live copies are in
  `jev_state.py`.
- Stale docstrings in `jev_tag.py` and `jev_lib.py` that still
  described the retired raw-fetch loading and the pre-v2.2.0
  single-call design. Every module now opens with a header
  docstring stating its purpose, inputs, outputs, and pipeline
  position.
