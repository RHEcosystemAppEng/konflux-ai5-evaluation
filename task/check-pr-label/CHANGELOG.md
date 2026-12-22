# Changelog

## Unreleased

*Nothing yet.*

## 0.2.0

### Added

- Select plugin evaluation tiers explicitly or by checking the label on the exact merged revision and target branch.
- Support GitHub and GitLab mirrors through `mirror-source`.
- Log the selected mode and identify missing inputs in validation errors.

### Changed

- Verify TLS for both modes. Use `ca-bundle-configmap` to trust an internal CA.

## 0.1.0

### Added

- Check GitHub PRs and GitLab MRs for a caller-specified label and optional status.
- Select requests by explicit PR/MR number, caller-provided metadata, or commit SHA when no number is available.
- Fail direct lookups without falling back to commit lookup.
- Read Git credentials from a configurable Secret name and key.
- During commit lookup, filter associated PRs/MRs by the requested status before selecting the newest. Warn if multiple eligible requests remain.
- Fail without writing a result when credentials are missing, lookup or response validation fails, or no eligible PR/MR is found.
