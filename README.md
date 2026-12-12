# pr-agent-actions

Public home of the two composite actions the webuildstuffio
fleet's Qodo review workflow loads with `uses:` at a pinned
full SHA. This repo is public because GitHub resolves a `uses:`
reference before any step runs, and a public consumer repo can
never resolve an action from a private repo. Neither action
contains tuning or secrets.

## The two actions

- `jev/` is the Jev PR tagging action (jev-tag v2.7.0,
  jev-action v1.6.0). It labels every fleet PR and its linked
  issue, prints a verdict sticky, and routes each PR: it
  decides which PRs earn a standalone Codex security review,
  invokes the general Codex review for the rest that earn
  one, routes the security scan depth, and records Qodo and
  check-depth routing in shadow. Everything about Jev (what
  it asks, what it scores, its measured results, its history)
  lives in [jev/README.md](jev/README.md).
- `qodo-config/` (v2.0.0) delivers the org-global pr-agent
  configuration into a caller job's workspace as
  `.pr_agent.global.toml`, which the workflow hands to pr-agent
  via `config.extra_config_url`. It pulls the private
  `ghcr.io/webuildstuffio/pr-agent-config` package with the
  caller job's own `GITHUB_TOKEN`. The tuned configuration
  itself lives in webuildstuffio/pr-agent-settings, never here.

## How adopters use them

A wired repo's `qodo-review.yml` references both actions by
full 40-char commit SHA:

```yaml
uses: webuildstuffio/pr-agent-actions/jev@<full-40-char-SHA>
uses: webuildstuffio/pr-agent-actions/qodo-config@<full-40-char-SHA>
```

The full-SHA pin is the integrity mechanism. A new Jev release
is a merge commit in this repo; adopters move by bumping the
pin, canary first, then fleet-wide. The canonical wiring lives
in webuildstuffio/gh-actions-and-skills.

Adopting Jev on a repo, or maintaining it? Start with
[jev/ONBOARDING.md](jev/ONBOARDING.md).
