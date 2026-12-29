# Changelog

## Unreleased

*Nothing yet.*

## 0.1.0

### Added

- Initial version.
- Waits for all Deployments and StatefulSets to complete their rollout.
- Final pod-level readiness sweep catches standalone pods and sidecars.
- Fails on error states such as CrashLoopBackOff and ImagePullBackOff.
