# Changelog

## Unreleased

*Nothing yet.*

## 0.1.0

### Added

- Initial version.
- Black-box deterministic conformance probe against a deployed MCP server
  over Streamable HTTP — no LLM required.
- Three-state evaluation model: pass / fail / not_evaluated.
- Configurable MCP endpoint path.
- Gate enforcement modes: block, warn, or disabled.
- Runs as a Job on the target cluster.
- Label the applied Job pod template with `ai5-evaluation/mcp-client=true` and `ai5-evaluation/openapi-access=true` so namespace policies grant MCP and declared OpenAPI access.
