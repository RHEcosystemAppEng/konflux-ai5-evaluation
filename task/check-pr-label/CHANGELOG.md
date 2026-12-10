# Changelog

## Unreleased

*Nothing yet.*

## 0.1.0

### Added

- Check GitHub PRs and GitLab MRs for a caller-specified label and optional status.
- Select requests by explicit PR/MR number, caller-provided metadata, or commit SHA when no number is available.
- Fail direct lookups without falling back to commit lookup.
- Read Git credentials from a configurable Secret name and key.
- During commit lookup, filter associated PRs/MRs by the requested status before selecting the newest. Warn if multiple eligible requests remain.
- Fail without writing a result when credentials are missing, lookup or response validation fails, or no eligible PR/MR is found.
