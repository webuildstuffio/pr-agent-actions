# pr-agent-actions

Public home of the two composite actions the webuildstuffio fleet's
Qodo review workflow loads with `uses:` at a pinned full SHA:

- `jev/` is the Jev PR tagging action: labels, a sticky verdict
  comment, and the Codex security review trigger. Current version:
  jev-tag v2.5.0, packaged as jev-action v1.4.0.
- `qodo-config/` delivers the org-global pr-agent configuration
  into a caller job's workspace as `.pr_agent.global.toml`, which
  the workflow hands to pr-agent via `config.extra_config_url`.
  Current version: v2.0.0.

Start points:

- [docs/INDEX.md](docs/INDEX.md) explains every folder and file
  in this repo.
- [jev/README.md](jev/README.md) is the Jev design and operations
  doc, including the full version history.
- [docs/JEV-CALL-WALKTHROUGH.md](docs/JEV-CALL-WALKTHROUGH.md) is
  the walkthrough prepared for the Jev call: what the deployment
  does, how it is built, and its measured results.

## Why this repo is public and split from pr-agent-settings

GitHub resolves a `uses:` action reference itself, before any step
runs, and a public consumer repo can never resolve an action from
a private repo; no token can be passed for action resolution. The
actions contain no tuning and no secrets, so they live here,
public, where every consumer can resolve them.

The tuned configuration itself (`.pr_agent.toml`) is NOT here. It
stays in webuildstuffio/pr-agent-settings and is distributed as a
private GitHub Packages container package,
`ghcr.io/webuildstuffio/pr-agent-config`, published by a workflow
in pr-agent-settings on every config change. `qodo-config` pulls
that package with the caller job's own `GITHUB_TOKEN` and extracts
the toml. A consumer repo therefore needs a one-time "Manage
Actions access" grant on the package before its workflows can pull
it; no PATs or distributed secrets are involved.

## Which repo is canonical for Jev

This one. Jev was developed in pr-agent-settings through v2.4.1
and ported here release by release; since the v2.5.0 cleanup
(2026-12-11) all Jev development happens in this repo directly.
pr-agent-settings keeps the private Qodo configuration and the
settings history, nothing else. The fleet pins this repo's merge
SHAs in each wired repo's `qodo-review.yml`.
