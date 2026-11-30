# Changelog

## 0.1.0

### Added

- Initial version.
- Packages curated MCP evaluation evidence (Compass facts, evaluation
  summaries, and a generated `summary.json` manifest) from the shared
  mcp-eval workspace and attaches it to the built component image as an
  OCI referrer using Konflux registry credentials. Raw `results/` output
  and job specifications stay workspace-local.
- The manifest inventories whatever reports and facts are present; no
  report set is hardcoded, so the evaluation chain can evolve without
  changes to this task.
- Registry credentials and connection settings are not parameterized:
  the attach step always uses Konflux credentials via `select-oci-auth`
  over HTTPS.
- Each inventoried file records its path and, when the file carries one,
  its verdict (`phase`/`passed` for eval summaries, `passed` for Compass
  fact files), so consumers see outcomes without opening every file.
