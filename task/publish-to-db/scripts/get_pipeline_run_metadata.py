"""Print the start time and UID of a Tekton PipelineRun."""

import sys

from kubernetes import client, config


def main() -> None:
    run_id = sys.argv[1]
    namespace = sys.argv[2]

    config.load_incluster_config()
    run = client.CustomObjectsApi().get_namespaced_custom_object(
        group="tekton.dev",
        version="v1",
        namespace=namespace,
        plural="pipelineruns",
        name=run_id,
        _request_timeout=30,
    )
    started_at = (run.get("status") or {}).get("startTime")
    if not started_at:
        raise SystemExit(f"PipelineRun {namespace}/{run_id} has no status.startTime")
    uid = (run.get("metadata") or {}).get("uid")
    if not uid:
        raise SystemExit(f"PipelineRun {namespace}/{run_id} has no metadata.uid")
    print(started_at, uid)


if __name__ == "__main__":
    main()
