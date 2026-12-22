# Changelog

## Unreleased

*Nothing yet.*

## 0.2.0

### Added

- Select plugin evaluation tiers with `tiers` and `should-evaluate`. Explicit selections skip API calls.
- In automatic mode, check the exact merged revision and target branch on GitHub or GitLab. Use `mirror-source` to query only the upstream repository.

### Changed

- Share one Python step across both interfaces. Generic callers keep their existing inputs and `has-label` result.
- Log the selected mode before validation and include it in errors. Explain both interfaces when default inputs are incomplete.
- Verify TLS for both interfaces. Supply internal CAs through `ca-bundle-configmap` when needed.
- Use multiline YAML for parameters, results, environment variables and volume mounts.

### Version history

The catalog was at 0.1.0 before [PR #40](https://github.com/RHEcosystemAppEng/konflux-ai5-evaluation/pull/40).
That merge carried over development branch versions through 0.4.2. The bundle
built from `286a9d8` still reports 0.4.2. This entry follows the catalog sequence.
Use the full digest to distinguish builds, including earlier branch builds labeled 0.2.0.

## 0.1.0

### Added

- Check GitHub PRs and GitLab MRs for a caller-specified label and optional status.
- Select requests by explicit PR/MR number, caller-provided metadata, or commit SHA when no number is available.
- Fail direct lookups without falling back to commit lookup.
- Read Git credentials from a configurable Secret name and key.
- During commit lookup, filter associated PRs/MRs by the requested status before selecting the newest. Warn if multiple eligible requests remain.
- Fail without writing a result when credentials are missing, lookup or response validation fails, or no eligible PR/MR is found.
