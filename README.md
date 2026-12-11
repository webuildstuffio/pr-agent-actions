# pr-agent-actions

Public home of the two composite actions the webuildstuffio
fleet's Qodo review workflow loads with `uses:` at a pinned
full SHA: `jev/` (the Jev PR tagging action, jev-tag v2.6.0,
jev-action v1.5.0) and `qodo-config/` (delivery of the
org-global pr-agent configuration, v2.0.0).

Read first: [docs/PRODUCT-BRIEF.md](docs/PRODUCT-BRIEF.md),
what Jev does in our fleet, why, and its measured results.
Technical reference and version history:
[jev/README.md](jev/README.md).

Why this repo is public: GitHub resolves a `uses:` reference
before any step runs, and a public consumer repo can never
resolve an action from a private repo. The actions contain no
tuning and no secrets. The tuned Qodo configuration stays in
webuildstuffio/pr-agent-settings and ships as a private
package; this repo is the canonical Jev source, and the fleet
pins its merge SHAs.
