# Jev PR tagging

The product brief, design, benchmarks, and file map live in the
root [README.md](../README.md), the repo's single authored doc.

Operational notes that do not fit the brief:

- Mode is controlled per repo by the `JEV_TAG_MODE` repository
  variable (`dry-run` or `apply`; default `apply` when unset).
- Self-tests, offline: `python3 jev/tests/test_behaviour.py`
  and `python3 jev/tests/test_regressions.py`. Lint and format:
  `ruff check jev/` and `ruff format --check jev/`.
- To ship a change: edit here, bump `VERSION` in
  `core/decide.py` and the header in `action.yml`, run the
  suites, merge through the fleet merge gate, then bump the
  pinned SHA in each wired repo's `qodo-review.yml`, canary
  first.
- Version history is in git and in the brief's How we got here
  section; per-release detail for v2.0.0 to v2.5.0 was in this
  file before the 2026-12-11 consolidation and remains in git
  history at the v2.6.0 tag point (merge 935b9358).
