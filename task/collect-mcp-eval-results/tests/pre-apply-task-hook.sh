#!/bin/bash
# Prepares the collect-mcp-eval-results test like the mcp-eval-runner: the test
# namespace plays the runner namespace. Creates the server namespace, makes sure
# the "gone" server namespace does not exist, creates the "foreign" namespace
# (labeled with another server), creates objects of runs "a", "b" and
# "too-large", a PVC for the too-large case, and grants the
# appstudio-pipeline SA the same narrow access the runner ServiceAccount gets.
set -e

TEST_NS="$2"
# Must match the namespaces in test-collect-mcp-eval-results.yaml
SERVER_NS=mcp-eval-collect-x
GONE_NS=mcp-eval-collect-gone-x
FOREIGN_NS=mcp-eval-collect-foreign-x

kubectl create namespace "$SERVER_NS" --dry-run=client -o yaml | kubectl apply -f -
kubectl label namespace "$SERVER_NS" abevalflow/server=foo --overwrite
kubectl delete namespace "$GONE_NS" --ignore-not-found --wait=true
kubectl create namespace "$FOREIGN_NS" --dry-run=client -o yaml | kubectl apply -f -
kubectl label namespace "$FOREIGN_NS" abevalflow/server=bar --overwrite

# Objects of other runs in the runner (test) namespace. Jobs are suspended so
# they never start pods. All carry the same server labels: cleanup must
# select on abevalflow/run only.
for RUN in a b too-large; do
  kubectl apply -n "$TEST_NS" -f - <<EOF
apiVersion: batch/v1
kind: Job
metadata:
  name: collect-fixture-${RUN}
  labels:
    abevalflow/run: "${RUN}"
    abevalflow/server: foo
    abevalflow/server-pipeline-run-uid: shared-konflux-uid
spec:
  suspend: true
  template:
    spec:
      restartPolicy: Never
      containers:
        - name: noop
          image: registry.access.redhat.com/ubi9/ubi-minimal:latest
          command: ["true"]
---
apiVersion: v1
kind: ConfigMap
metadata:
  name: collect-fixture-${RUN}
  labels:
    abevalflow/run: "${RUN}"
    abevalflow/server: foo
    abevalflow/server-pipeline-run-uid: shared-konflux-uid
data:
  run: "${RUN}"
---
apiVersion: networking.k8s.io/v1
kind: NetworkPolicy
metadata:
  name: collect-fixture-${RUN}
  labels:
    abevalflow/run: "${RUN}"
    abevalflow/server: foo
    abevalflow/server-pipeline-run-uid: shared-konflux-uid
spec:
  podSelector:
    matchLabels:
      abevalflow/run: "${RUN}"
  policyTypes: [Egress]
  egress: []
EOF
done

# Workspace of the too-large case, shared by its seed and collect TaskRuns.
kubectl apply -n "$TEST_NS" -f - <<EOF
apiVersion: v1
kind: PersistentVolumeClaim
metadata:
  name: collect-too-large-data
spec:
  accessModes: [ReadWriteOnce]
  resources:
    requests:
      storage: 64Mi
EOF

kubectl apply -f - <<EOF
apiVersion: rbac.authorization.k8s.io/v1
kind: ClusterRole
metadata:
  name: test-collect-mcp-eval-results-namespaces
rules:
  - apiGroups: [""]
    resources: ["namespaces"]
    verbs: ["get"]
---
apiVersion: rbac.authorization.k8s.io/v1
kind: ClusterRoleBinding
metadata:
  name: test-collect-mcp-eval-results-namespaces
roleRef:
  apiGroup: rbac.authorization.k8s.io
  kind: ClusterRole
  name: test-collect-mcp-eval-results-namespaces
subjects:
  - kind: ServiceAccount
    name: appstudio-pipeline
    namespace: ${TEST_NS}
---
apiVersion: rbac.authorization.k8s.io/v1
kind: Role
metadata:
  name: test-collect-mcp-eval-results
  namespace: ${SERVER_NS}
rules:
  - apiGroups: [""]
    resources: ["configmaps"]
    verbs: ["get", "create"]
---
apiVersion: rbac.authorization.k8s.io/v1
kind: RoleBinding
metadata:
  name: test-collect-mcp-eval-results
  namespace: ${SERVER_NS}
roleRef:
  apiGroup: rbac.authorization.k8s.io
  kind: Role
  name: test-collect-mcp-eval-results
subjects:
  - kind: ServiceAccount
    name: appstudio-pipeline
    namespace: ${TEST_NS}
---
apiVersion: rbac.authorization.k8s.io/v1
kind: Role
metadata:
  name: test-collect-mcp-eval-results
  namespace: ${TEST_NS}
rules:
  - apiGroups: ["batch"]
    resources: ["jobs"]
    verbs: ["get", "list", "delete"]
  - apiGroups: [""]
    resources: ["configmaps"]
    verbs: ["get", "list", "delete"]
  - apiGroups: ["networking.k8s.io"]
    resources: ["networkpolicies"]
    verbs: ["get", "list", "delete"]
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
  name: test-collect-mcp-eval-results
  namespace: ${TEST_NS}
roleRef:
  apiGroup: rbac.authorization.k8s.io
  kind: Role
  name: test-collect-mcp-eval-results
subjects:
  - kind: ServiceAccount
    name: appstudio-pipeline
    namespace: ${TEST_NS}
EOF

# The foreign namespace: the SA may read ConfigMaps there to verify no results
# were written, but the task itself should skip the write.
kubectl apply -f - <<EOF
apiVersion: rbac.authorization.k8s.io/v1
kind: Role
metadata:
  name: test-collect-mcp-eval-results
  namespace: ${FOREIGN_NS}
rules:
  - apiGroups: [""]
    resources: ["configmaps"]
    verbs: ["get", "list", "create", "update"]
---
apiVersion: rbac.authorization.k8s.io/v1
kind: RoleBinding
metadata:
  name: test-collect-mcp-eval-results
  namespace: ${FOREIGN_NS}
roleRef:
  apiGroup: rbac.authorization.k8s.io
  kind: Role
  name: test-collect-mcp-eval-results
subjects:
  - kind: ServiceAccount
    name: appstudio-pipeline
    namespace: ${TEST_NS}
EOF

echo "Pre-requirements setup complete for namespace: $TEST_NS (server namespace: $SERVER_NS, foreign: $FOREIGN_NS)"
