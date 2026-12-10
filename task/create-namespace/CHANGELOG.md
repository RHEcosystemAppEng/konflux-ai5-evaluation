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
- Enforce default-deny ingress/egress with separate DNS, sandbox backend, evaluator-to-MCP, LLM, Compass, and external OpenAPI allow rules. Validate IPv4:port inputs. Ingress permits only same-namespace evaluator pods on the configured MCP port.
