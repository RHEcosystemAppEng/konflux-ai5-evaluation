# Changelog

<!-- Format guidelines: https://keepachangelog.com/en/1.1.0/#how -->

## Unreleased

*Nothing yet.*

## 0.1.0

### Added

- Initial version.
- Creates and monitors a PipelineRun of the maintainer-owned runner Pipeline
  on the target cluster using the MCP owner's kubeconfig.
- Unpacks returned facts and reports into the reports workspace.
- Prints the log of the failed runner task on failure, times out cleanly.
