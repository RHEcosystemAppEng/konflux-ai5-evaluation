# Changelog

## Unreleased

*Nothing yet.*

## 0.1.0

### Added

- Initial version.
- LLM-driven behavioral evaluation using mcpchecker against a deployed
  MCP server. Tests tool correctness, edge-case handling, and sensitive
  data redaction using configurable task suites.
- Runs mcpchecker as a Kubernetes Job on the target cluster.
- Copies the MCP owner's single LLM Secret from the Konflux TaskRun namespace
  into the target cluster's ephemeral namespace (credentials,
  agent-model-name, judge-model-name, optional ca.crt).
- Aggregates mcpchecker results with pass / fail / not_evaluated recommendation; threshold
  is hardcoded in the `abevalflow` library and is not yet configurable
  per task.
