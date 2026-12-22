# Changelog

## Unreleased

*Nothing yet.*

## 0.1.0

### Added

- Initial version.
- Creates an `mcp-eval-<run-uid>-<random-generated>` ephemeral namespace on the
  target cluster for isolated MCP server evaluation, including the labels
  `abevalflow/server=<component-name>`, `abevalflow/run-uid=<run-uid>` and
  `abevalflow/type=mcp-eval`.
- Binds the `mcp-eval-ephemeral-access-cr` ClusterRole in the namespace to the
  ServiceAccount `mcp-eval-<component-name>-sa` in `mcp-eval`. The
  ServiceAccount name and namespace are configurable.
- Installs NetworkPolicies that deny all traffic by default and allow only
  DNS, the declared backend, OpenAPI, LLM and Compass endpoints, traffic
  between the chart pods, and connections from the MCP evaluators to the MCP
  server.
- Opt-in egress for the DB writer Job using the database Secret's declared endpoints.
