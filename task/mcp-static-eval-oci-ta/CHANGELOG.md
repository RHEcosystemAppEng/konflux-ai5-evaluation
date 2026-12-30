# Changelog

<!-- Format guidelines: https://keepachangelog.com/en/1.1.0/#how -->

## Unreleased

*Nothing yet.*

## 0.1.0

### Added

- OCI Trusted Artifacts variant of the `mcp-static-eval` task.
- Fetches the MCP server source from an OCI artifact.
- Optional pull credentials (`use-pull-secret`): reads `image-pull-secret` from `server-namespace` into an in-memory volume that only the pull step mounts.
- Masks the ServiceAccount token in the scan step, which processes
  untrusted source.
