# Changelog

## Unreleased

*Nothing yet.*

## 0.1.0

### Added

- Initial version.
- Creates an ephemeral namespace on the target cluster for MCP server
  evaluation with server-identifying labels.
- Binds the access ClusterRole to the server's ServiceAccount.
- Installs NetworkPolicies: default deny, DNS, backend egress, chart
  internal traffic, and runner ingress for the MCP evaluators.
- Opt-in egress for the DB writer Job using the database Secret's declared
  endpoints.
