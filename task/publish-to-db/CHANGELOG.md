# Changelog

## Unreleased

*Nothing yet.*

## 0.1.0

### Added

- Initial MCP evaluation result publishing Task.
- Labels the DB writer Job for the namespace's database egress policy.
- Append-only PostgreSQL check table with run metadata and phase rollup views.
- Deduplicates checks by PipelineRun UID, phase, and check ID.
- Pins the OpenShift CLI image by digest.
- Sets CPU and memory requests and limits for both Tekton steps.
- Compass `entity_ref` and `fact_ref` identifiers read from generated fact files.
- `mcp_evaluation_history` view with a calculated `is_latest` flag per component.
- PipelineRun `started_at` timestamp used to identify latest evaluations.
