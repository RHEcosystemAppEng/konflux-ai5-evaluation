#!/bin/bash
# Prepares the request-mcp-evaluation test. The kubeconfig the test builds
# holds the appstudio-pipeline token, which plays the MCP owner's kubeconfig.
#
# - mcp-eval-runner-test plays the runner namespace. It holds a stub
#   mcp-eval-runner Pipeline: source-artifact=pass returns facts/x.json and
#   reports/y.json in mcp-eval-results and succeeds; fail fails in its
#   evaluate task, which logs "boom", and returns nothing; sleep never finishes; any other
#   value succeeds without results.
# - mcp-eval-request-success, -failure and -timeout are server namespaces.
# - pipelinerun-guard.yaml is installed for mcp-eval-runner-test. The test
#   impersonates system:serviceaccount:mcp-eval:mcp-eval-foo-sa to check it.
set -e

TEST_NS="$2"
# Must match the namespaces in test-request-mcp-evaluation.yaml
RUNNER_NS=mcp-eval-runner-test
SERVER_NAMESPACES=(mcp-eval-request-success mcp-eval-request-failure mcp-eval-request-timeout)

for NS in "$RUNNER_NS" "${SERVER_NAMESPACES[@]}"; do
  kubectl create namespace "$NS" --dry-run=client -o yaml | kubectl apply -f -
done
kubectl create serviceaccount mcp-eval-runner-sa -n "$RUNNER_NS" --dry-run=client -o yaml | kubectl apply -f -

# The stub runner Pipeline. It has the allowed parameters only, so the task
# selects the outcome with source-artifact.
kubectl apply -n "$RUNNER_NS" -f - <<'EOF'
apiVersion: tekton.dev/v1
kind: Pipeline
metadata:
  name: mcp-eval-runner
spec:
  params:
    - {name: component-name, type: string}
    - {name: server-namespace, type: string}
    - {name: pipeline-run-uid, type: string}
    - {name: service-name, type: string, default: mcp-server}
    - {name: service-port, type: string, default: "8080"}
    - {name: mcp-path, type: string, default: /mcp}
    - {name: openapi-url, type: string, default: ""}
    - {name: openapi-endpoints, type: string, default: ""}
    - {name: source-artifact, type: string}
    - {name: image-pull-secret, type: string, default: image-pull-secret}
    - {name: run-behavioral, type: string, default: "false"}
  workspaces:
    - name: data
  tasks:
    - name: evaluate
      params:
        - {name: mode, value: $(params.source-artifact)}
      taskSpec:
        params:
          - name: mode
        steps:
          - name: evaluate
            image: registry.access.redhat.com/ubi9/ubi-minimal:latest
            env:
              - {name: MODE, value: $(params.mode)}
            script: |
              #!/bin/bash
              case "$MODE" in
                sleep) sleep 900 ;;
                fail) echo "boom"; exit 1 ;;
              esac
  finally:
    - name: finish
      params:
        - {name: mode, value: $(params.source-artifact)}
        - {name: server-namespace, value: $(params.server-namespace)}
      workspaces:
        - {name: data, workspace: data}
      taskSpec:
        params:
          - name: mode
          - name: server-namespace
        workspaces:
          - name: data
        steps:
          - name: pack
            image: registry.access.redhat.com/ubi9/ubi:latest
            env:
              - {name: MODE, value: $(params.mode)}
            script: |
              #!/bin/bash
              set -euo pipefail
              DATA="$(workspaces.data.path)"
              mkdir -p "$DATA/facts" "$DATA/reports"
              echo '{"x": 1}' > "$DATA/facts/x.json"
              echo '{"y": 1}' > "$DATA/reports/y.json"
              tar -czf "$DATA/results.tar.gz" -C "$DATA" facts reports
          - name: return
            image: bitnami/kubectl:latest
            env:
              - {name: MODE, value: $(params.mode)}
              - {name: SERVER_NAMESPACE, value: $(params.server-namespace)}
              - {name: RUN_UID, value: $(context.pipelineRun.uid)}
            script: |
              #!/bin/bash
              set -euo pipefail
              case "$MODE" in
                pass)
                  kubectl create configmap mcp-eval-results -n "$SERVER_NAMESPACE" \
                    --from-file=results.tar.gz="$(workspaces.data.path)/results.tar.gz" \
                    --dry-run=client -o yaml | kubectl apply -f -
                  # I-1b: label with the runner PipelineRun UID so the request
                  # task can verify it belongs to this run.
                  kubectl label configmap mcp-eval-results -n "$SERVER_NAMESPACE" \
                    "abevalflow/run=$RUN_UID" --overwrite
                  ;;
              esac
EOF

# The stub runner writes mcp-eval-results; the owner (appstudio-pipeline,
# through the kubeconfig) reads it.
for NS in "${SERVER_NAMESPACES[@]}"; do
  kubectl apply -f - <<EOF
apiVersion: rbac.authorization.k8s.io/v1
kind: Role
metadata:
  name: test-request-mcp-evaluation
  namespace: ${NS}
rules:
  - apiGroups: [""]
    resources: ["configmaps"]
    verbs: ["get", "create", "update", "patch"]
---
apiVersion: rbac.authorization.k8s.io/v1
kind: RoleBinding
metadata:
  name: test-request-mcp-evaluation
  namespace: ${NS}
roleRef:
  apiGroup: rbac.authorization.k8s.io
  kind: Role
  name: test-request-mcp-evaluation
subjects:
  - kind: ServiceAccount
    name: mcp-eval-runner-sa
    namespace: ${RUNNER_NS}
  - kind: ServiceAccount
    name: appstudio-pipeline
    namespace: ${TEST_NS}
EOF
done

# Runner namespace: the owner creates and reads PipelineRuns, like a server
# ServiceAccount. mcp-eval-foo-sa (impersonated) may also update them, so the
# guard, not RBAC, is what denies the UPDATE case.
kubectl apply -f - <<EOF
apiVersion: rbac.authorization.k8s.io/v1
kind: Role
metadata:
  name: test-request-mcp-evaluation
  namespace: ${RUNNER_NS}
rules:
  - apiGroups: ["tekton.dev"]
    resources: ["pipelineruns"]
    verbs: ["get", "create", "update", "patch"]
  # Read by name to print the log of a failed task; no list.
  - apiGroups: ["tekton.dev"]
    resources: ["taskruns"]
    verbs: ["get"]
  - apiGroups: [""]
    resources: ["pods/log"]
    verbs: ["get"]
---
apiVersion: rbac.authorization.k8s.io/v1
kind: RoleBinding
metadata:
  name: test-request-mcp-evaluation
  namespace: ${RUNNER_NS}
roleRef:
  apiGroup: rbac.authorization.k8s.io
  kind: Role
  name: test-request-mcp-evaluation
subjects:
  - kind: ServiceAccount
    name: appstudio-pipeline
    namespace: ${TEST_NS}
  - kind: ServiceAccount
    name: mcp-eval-foo-sa
    namespace: mcp-eval
EOF

# Test namespace: the kubeconfig Secret and the TaskRuns the failure cases
# start and inspect.
kubectl apply -f - <<EOF
apiVersion: rbac.authorization.k8s.io/v1
kind: Role
metadata:
  name: test-request-mcp-evaluation
  namespace: ${TEST_NS}
rules:
  - apiGroups: [""]
    resources: ["secrets"]
    verbs: ["get", "create", "patch"]
  - apiGroups: ["tekton.dev"]
    resources: ["taskruns"]
    verbs: ["get", "list", "create"]
  - apiGroups: [""]
    resources: ["pods"]
    verbs: ["get", "list"]
  - apiGroups: [""]
    resources: ["pods/log"]
    verbs: ["get"]
---
apiVersion: rbac.authorization.k8s.io/v1
kind: RoleBinding
metadata:
  name: test-request-mcp-evaluation
  namespace: ${TEST_NS}
roleRef:
  apiGroup: rbac.authorization.k8s.io
  kind: Role
  name: test-request-mcp-evaluation
subjects:
  - kind: ServiceAccount
    name: appstudio-pipeline
    namespace: ${TEST_NS}
EOF

# The PipelineRun guard, mirroring the maintainer guide's "PipelineRun guard"
# section with the namespace selector adjusted for the test runner namespace.
sed "s|kubernetes.io/metadata.name: mcp-eval-runner$|kubernetes.io/metadata.name: ${RUNNER_NS}|" <<'GUARD_EOF' | kubectl apply -f -
# Admission policy for evaluation requests in the mcp-eval-runner namespace.
#
# MCP server ServiceAccounts (system:serviceaccount:mcp-eval:mcp-eval-<server>-sa)
# may create PipelineRuns there, through request-mcp-evaluation. This policy
# is the security boundary: a server may only run the maintainer-owned
# mcp-eval-runner Pipeline, as mcp-eval-runner-sa, with the allowed
# parameters, for its own server, on a fresh volume. It denies every UPDATE
# by a server ServiceAccount. The saName and server variables are the same as
# in mcp-eval-rolebinding-guard.
#
# The PipelineRun is named mcp-eval-<pipeline-run-uid>, where
# pipeline-run-uid is the UID of the owner's Konflux PipelineRun, so one
# Konflux run maps to one runner PipelineRun and the name stays within 63
# characters. The server is in the abevalflow/server label.
#
# pipeline-run-uid is asserted by the owner, not verified. A server that
# learned another server's Konflux PipelineRun UID could create
# mcp-eval-<that-uid> first, and the other server's request would then fail
# with "already exists". That is denial of service only, and UIDs are
# unguessable. The abevalflow/server-pipeline-run-uid label and report
# provenance likewise record this owner-asserted value.
#
# Tekton copies PipelineRun labels and annotations onto TaskRuns and their
# pods, which hold the mcp-eval-runner-sa token. Labels could pull those pods
# into another run's NetworkPolicies, and annotations (for example Multus
# networks) could change their networking, so the only labels allowed are
# abevalflow/server=<server> and
# abevalflow/server-pipeline-run-uid=<pipeline-run-uid>, which only help find
# a run's objects, and no annotations are allowed.
#
# The policy sees the PipelineRun after mutating webhooks. Tekton's
# defaulting webhook sets spec.timeouts.pipeline to the cluster default and
# may add an empty metadata (creationTimestamp: null) and status to the
# volumeClaimTemplate; those are allowed. The runner cluster must not run
# other mutating webhooks that add labels or annotations to PipelineRuns at
# create time, or every request is denied. Cluster defaults that add a
# podTemplate (for example Tekton's default pod template) also cause denials.
apiVersion: admissionregistration.k8s.io/v1
kind: ValidatingAdmissionPolicy
metadata:
  name: mcp-eval-pipelinerun-guard
  labels:
    app.kubernetes.io/name: mcp-eval
spec:
  failurePolicy: Fail
  matchConstraints:
    resourceRules:
      - apiGroups: [tekton.dev]
        apiVersions: [v1]
        operations: [CREATE, UPDATE]
        resources: [pipelineruns]
  matchConditions:
    - name: only-server-service-accounts
      expression: request.userInfo.username.startsWith("system:serviceaccount:mcp-eval:")
  variables:
    - name: saName
      expression: request.userInfo.username.replace("system:serviceaccount:mcp-eval:", "")
    - name: server
      expression: >-
        variables.saName.matches("^mcp-eval-.+-sa$")
          ? variables.saName.substring(9, variables.saName.size() - 3) : ""
    # The pipeline-run-uid parameter when it is set exactly once as a string,
    # otherwise "".
    - name: pipelineRunUid
      expression: >-
        has(object.spec.params) &&
          object.spec.params.exists_one(p, p.name == "pipeline-run-uid") &&
          type(object.spec.params.filter(p, p.name == "pipeline-run-uid")[0].value) == string
          ? object.spec.params.filter(p, p.name == "pipeline-run-uid")[0].value : ""
  validations:
    # First, so an UPDATE is reported with this message.
    - expression: request.operation == "CREATE"
      message: "server ServiceAccounts may not update runner PipelineRuns"
    - expression: variables.server != ""
      message: "only ServiceAccounts named mcp-eval-<server>-sa may request MCP evaluations"
    - expression: >-
        has(object.spec.pipelineRef) && has(object.spec.pipelineRef.name) &&
        object.spec.pipelineRef.name == "mcp-eval-runner" &&
        object.spec.pipelineRef.all(k, k == "name") &&
        !has(object.spec.pipelineSpec)
      message: "a runner PipelineRun must reference the mcp-eval-runner Pipeline by name only and must not set pipelineSpec"
    - expression: >-
        has(object.spec.taskRunTemplate) &&
        has(object.spec.taskRunTemplate.serviceAccountName) &&
        object.spec.taskRunTemplate.serviceAccountName == "mcp-eval-runner-sa" &&
        !has(object.spec.taskRunTemplate.podTemplate) &&
        object.spec.taskRunTemplate.all(k, k == "serviceAccountName") &&
        !has(object.spec.taskRunSpecs) &&
        !has(object.spec.status)
      message: "a runner PipelineRun must run as mcp-eval-runner-sa and must not set podTemplate, taskRunSpecs or status"
    # Tekton always sets timeouts.pipeline, so it cannot be forbidden. It is
    # capped, and 0s (no timeout) is rejected. tasks and finally are allowed
    # so a runner timeout still runs the finally cleanup; tasks+finally must
    # not exceed pipeline.
    - expression: >-
        !has(object.spec.timeouts) ||
        (object.spec.timeouts.all(k, k in ["pipeline", "tasks", "finally"]) &&
          (!has(object.spec.timeouts.pipeline) ||
            (duration(object.spec.timeouts.pipeline) > duration("0s") &&
              duration(object.spec.timeouts.pipeline) <= duration("3h"))) &&
          (!has(object.spec.timeouts.tasks) ||
            duration(object.spec.timeouts.tasks) > duration("0s")) &&
          (!has(object.spec.timeouts.finally) ||
            duration(object.spec.timeouts.finally) > duration("0s")) &&
          (!(has(object.spec.timeouts.tasks) && has(object.spec.timeouts.finally) &&
              has(object.spec.timeouts.pipeline)) ||
            (duration(object.spec.timeouts.tasks) + duration(object.spec.timeouts.finally) <=
              duration(object.spec.timeouts.pipeline))))
      message: "a runner PipelineRun may set timeouts pipeline, tasks and finally; each must be >0s, tasks+finally must not exceed pipeline, and pipeline must be at most 3h"
    # Binding a Secret, ConfigMap or existing volume would mount
    # runner-namespace data into runner pods. The claim is exactly what
    # request-mcp-evaluation renders: no data source, selector, storage
    # class, size or access mode of the owner's choosing.
    - expression: >-
        has(object.spec.workspaces) && object.spec.workspaces.size() == 1 &&
        object.spec.workspaces.all(w,
          w.name == "data" &&
          w.all(k, k in ["name", "volumeClaimTemplate"]) &&
          has(w.volumeClaimTemplate) &&
          w.volumeClaimTemplate.all(k, k in ["metadata", "spec", "status"]) &&
          (!has(w.volumeClaimTemplate.metadata) ||
            w.volumeClaimTemplate.metadata.all(k,
              k == "creationTimestamp" && w.volumeClaimTemplate.metadata[k] == null)) &&
          (!has(w.volumeClaimTemplate.status) || w.volumeClaimTemplate.status.size() == 0) &&
          has(w.volumeClaimTemplate.spec) &&
          w.volumeClaimTemplate.spec.all(k, k in ["accessModes", "resources"]) &&
          has(w.volumeClaimTemplate.spec.accessModes) &&
          w.volumeClaimTemplate.spec.accessModes == ["ReadWriteOnce"] &&
          has(w.volumeClaimTemplate.spec.resources) &&
          w.volumeClaimTemplate.spec.resources == {"requests": {"storage": "1Gi"}})
      message: >-
        a runner PipelineRun must bind exactly one workspace, data, to a
        volumeClaimTemplate with only accessModes [ReadWriteOnce] and a 1Gi
        storage request
    - expression: >-
        !has(object.spec.params) ||
        object.spec.params.all(p, p.name in ["component-name", "server-namespace",
          "pipeline-run-uid", "service-name", "service-port", "mcp-path",
          "openapi-url", "openapi-endpoints", "source-artifact", "image-pull-secret",
          "run-behavioral"])
      message: "a runner PipelineRun may only set the allowed parameters"
    # Formats of the owner's values. The runner's tasks put them into object
    # names, URLs and manifests, so they are checked here, not by the request
    # task.
    - expression: >-
        !has(object.spec.params) ||
        object.spec.params.all(p, type(p.value) == string &&
          (!(p.name in ["server-namespace", "service-name"]) ||
            (size(p.value) <= 63 && p.value.matches("^[a-z0-9]([-a-z0-9]*[a-z0-9])?$"))) &&
          (p.name != "image-pull-secret" ||
            (size(p.value) <= 253 && p.value.matches("^[a-z0-9]([-a-z0-9.]*[a-z0-9])?$"))) &&
          (p.name != "service-port" ||
            (p.value.matches("^[0-9]{1,5}$") && int(p.value) >= 1 && int(p.value) <= 65535)) &&
          (p.name != "run-behavioral" || p.value in ["true", "false"]) &&
          (!(p.name in ["mcp-path", "openapi-url", "openapi-endpoints", "source-artifact"]) ||
            p.value.matches("^[ -~]*$")))
      message: >-
        server-namespace and service-name must be lowercase DNS labels,
        image-pull-secret a lowercase DNS subdomain, service-port 1-65535,
        run-behavioral true or false, and mcp-path, openapi-url,
        openapi-endpoints and source-artifact printable ASCII
    - expression: >-
        has(object.spec.params) &&
        object.spec.params.exists_one(p, p.name == "component-name") &&
        object.spec.params.all(p, p.name != "component-name" ||
          (type(p.value) == string && p.value == variables.server))
      message: "component-name must be the server named by your ServiceAccount"
    # A label value and part of the PipelineRun name: mcp-eval-<uid> must fit
    # in 63 characters.
    - expression: >-
        size(variables.pipelineRunUid) <= 54 &&
        variables.pipelineRunUid.matches("^[a-z0-9]([-a-z0-9]*[a-z0-9])?$")
      message: "pipeline-run-uid must be set once, as a lowercase DNS label of at most 54 characters"
    - expression: >-
        has(object.metadata.labels) &&
        "abevalflow/server" in object.metadata.labels &&
        object.metadata.labels["abevalflow/server"] == variables.server
      message: "the abevalflow/server label must be the server named by your ServiceAccount"
    - expression: >-
        has(object.metadata.labels) &&
        "abevalflow/server-pipeline-run-uid" in object.metadata.labels &&
        object.metadata.labels["abevalflow/server-pipeline-run-uid"] == variables.pipelineRunUid
      message: "the abevalflow/server-pipeline-run-uid label must be the pipeline-run-uid parameter"
    # With the two checks above: exactly those two labels.
    - expression: >-
        has(object.metadata.labels) && object.metadata.labels.size() == 2 &&
        (!has(object.metadata.annotations) || object.metadata.annotations.size() == 0) &&
        !has(object.metadata.ownerReferences) &&
        !has(object.metadata.finalizers) &&
        !has(object.metadata.generateName)
      message: >-
        a runner PipelineRun may only have the abevalflow/server and
        abevalflow/server-pipeline-run-uid labels, and no annotations,
        ownerReferences, finalizers or generateName
    - expression: object.metadata.name == "mcp-eval-" + variables.pipelineRunUid
      message: "the PipelineRun name must be mcp-eval-<pipeline-run-uid>"
    # Anything else in spec (for example managedBy) is not allowed.
    - expression: >-
        object.spec.all(k, k in ["pipelineRef", "params", "workspaces",
          "taskRunTemplate", "timeouts"])
      message: "a runner PipelineRun may only set pipelineRef, params, workspaces, taskRunTemplate and timeouts"
---
apiVersion: admissionregistration.k8s.io/v1
kind: ValidatingAdmissionPolicyBinding
metadata:
  name: mcp-eval-pipelinerun-guard
  labels:
    app.kubernetes.io/name: mcp-eval
spec:
  policyName: mcp-eval-pipelinerun-guard
  validationActions: [Deny]
  matchResources:
    namespaceSelector:
      matchLabels:
        kubernetes.io/metadata.name: mcp-eval-runner
GUARD_EOF
kubectl get validatingadmissionpolicybinding mcp-eval-pipelinerun-guard \
  -o 'jsonpath={.spec.matchResources.namespaceSelector.matchLabels}' | grep -qF "\"${RUNNER_NS}\""

# The test impersonates a server ServiceAccount to check the guard.
kubectl apply -f - <<EOF
apiVersion: rbac.authorization.k8s.io/v1
kind: ClusterRole
metadata:
  name: test-request-mcp-evaluation-impersonate
rules:
  - apiGroups: [""]
    resources: ["serviceaccounts"]
    resourceNames: ["mcp-eval-foo-sa"]
    verbs: ["impersonate"]
---
apiVersion: rbac.authorization.k8s.io/v1
kind: ClusterRoleBinding
metadata:
  name: test-request-mcp-evaluation-impersonate
roleRef:
  apiGroup: rbac.authorization.k8s.io
  kind: ClusterRole
  name: test-request-mcp-evaluation-impersonate
subjects:
  - kind: ServiceAccount
    name: appstudio-pipeline
    namespace: ${TEST_NS}
EOF

echo "Pre-requirements setup complete for namespace: $TEST_NS (runner namespace: $RUNNER_NS)"
