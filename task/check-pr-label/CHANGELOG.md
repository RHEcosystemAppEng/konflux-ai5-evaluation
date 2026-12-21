# Changelog

## Unreleased

*Nothing yet.*

## 0.4.2

- Run both interfaces in one Python step with shared repository, API and label handling.
- Preserve generic request selection and exact merge matching for plugin builds, including GitHub and GitLab mirrors.
- Verify TLS for generic checks too. For an internal CA, supply `ca-bundle.crt` through `ca-bundle-configmap`.

## 0.4.1

### Fixed

- Apply the status filter before choosing the newest PR/MR for a generic commit lookup.
- Check the label directly when the caller supplies a PR/MR number or context provides one.

## 0.4.0

- Support the generic `has-label` and plugin `tiers` / `should-evaluate`
  contracts in the same Task. Caller inputs select the interface.
- Keep both existing credential defaults and honor an explicitly named Secret.
- Keep the `check-pr-label` resolver name so consumers can adopt by changing
  only their bundle reference.

## 0.3.0

- Select the label provider and repository from `source-url` in automatic mode.
- Support `mirror-source` as the only repository to query for a mirrored build.
- Preserve the existing provider settings for callers that omit both URLs.

## 0.2.3

- Support GitHub-only builds through `source-provider: github`, with no GitLab API token required.
- Keep GitLab as the default, with the optional GitHub fallback for mirrored commits.

## 0.2.2

- Add an optional GitHub repository lookup for mirrored commits without a matching GitLab MR.
- Support anonymous lookup for public repositories and an optional read token for authenticated requests.

## 0.2.1

- Default to the native `trusted-ca` ConfigMap and report actionable GitLab connection errors.

## 0.2.0

- Add explicit `tiers` input and resolved `tiers` output; explicit selections skip GitLab.
- Resolve auto against the exact merged/squash/fast-forward commit and destination branch.
- Verify GitLab TLS and fail on API errors or ambiguous matches.
- Support additional CA trust and pin the selector runtime image.
- Preserve existing 0.1.0 published bundles for legacy consumers.

## 0.1.0

### Added

- Check GitHub PRs and GitLab MRs for a caller-specified label and optional status.
- Select requests by explicit PR/MR number, caller-provided metadata, or commit SHA when no number is available.
- Fail direct lookups without falling back to commit lookup.
- Read Git credentials from a configurable Secret name and key.
- During commit lookup, filter associated PRs/MRs by the requested status before selecting the newest. Warn if multiple eligible requests remain.
- Fail without writing a result when credentials are missing, lookup or response validation fails, or no eligible PR/MR is found.
