# Changelog

## Unreleased

*Nothing yet.*

## 0.1.0

### Added

- Initial version.
- Creates an ephemeral namespace on the target cluster for MCP server
  evaluation with server-identifying labels.
- Binds the access ClusterRole to the server's ServiceAccount.
- Installs NetworkPolicies: default deny, DNS, opt-in backend egress from the
  MCP owner's endpoint Secret, chart internal traffic, and runner ingress for
  the MCP evaluators.
- Grants the runner's ServiceAccount `get` on the Secret named by the
  `image-pull-secret` param in the namespace only, for pulling the source
  artifact.
