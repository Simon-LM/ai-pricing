# AGENTS.md — ai-pricing repository

Public GitHub repository publishing AI API prices (`pricing.json` + schema + docs).

- Source of truth: `pricing.json`, validated by `pricing.schema.json`.
- Docs: `docs/` (format, how-it-works, contributing). PRs via `.github/pull_request_template.md`.
- Provider scripts: `scripts/providers/<name>/` (each with its own README).
- Tests: `python3 -m unittest discover -s tests -v`. Always run them before committing.
- Style: no secrets and no personal data in the repository (it is public).
- The full business rules will be written here by Lead AI Pricing.
