# Changelog

## Unreleased

*Nothing yet.*

## 0.1.0

### Added

- Initial MCP evaluation result publishing Task.
- Labels the DB writer Job for the namespace's database egress policy.
- PostgreSQL tables and writer for components, evaluations, phases, and checks.
- Uses the PipelineRun UID for deduplication and stores its name for lookup.
- Pins the OpenShift CLI image by digest.
- Sets CPU and memory requests and limits for both Tekton steps.
- Compass `entity_ref` and `fact_ref` identifiers read from generated fact files.
- `mcp_evaluation_history` view with a calculated `is_latest` flag per component.
- PipelineRun `started_at` timestamp used to identify latest evaluations.
