# Changelog

## Unreleased

*Nothing yet.*

## 0.1.0

### Added

- Initial version.
- Dry-run and live publication of generated fact payloads to Compass
  SoundCheck.
- Target-cluster Secret copying, temporary ConfigMap mounting, and publisher
  Job lifecycle management.
- Task-owned Compass fact schema and validation module.
- Label the applied Job pod template with `ai5-evaluation/compass-access=true` so namespace policies grant declared Compass access only.
