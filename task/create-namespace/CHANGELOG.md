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
- Installs default-deny ingress and egress NetworkPolicies in the namespace,
  then allows only the traffic the evaluation needs:
  - DNS to the cluster resolver (`dns-namespace`, `dns-port`).
  - Sandbox backend and external OpenAPI endpoints, declared by the MCP owner
    in the `mcp-endpoints` Secret.
  - LLM and Compass endpoints, declared by the target cluster maintainers in
    the `mcp-eval-llm-agent`, `mcp-eval-llm-judge` and `mcp-eval-compass`
    Secrets.
  - Evaluator Jobs (conformance, behavioral) to the MCP pod on `service-port`.
    Only same-namespace evaluator pods can connect to it.
