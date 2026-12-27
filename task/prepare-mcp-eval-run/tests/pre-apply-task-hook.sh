#!/bin/bash
# Prepares the prepare-mcp-eval-run test like the mcp-eval-runner: the test
# namespace plays the runner namespace. Creates two server namespaces, one owned
# by "foo" and one by "bar", and grants the appstudio-pipeline SA the same
# access to namespaces the runner ServiceAccount gets.
set -e

TEST_NS="$2"
# Must match the namespaces in test-prepare-mcp-eval-run.yaml
OWNED_NS=mcp-eval-owned-x
FOREIGN_NS=mcp-eval-foreign-x

kubectl create namespace "$OWNED_NS" --dry-run=client -o yaml | kubectl apply -f -
kubectl label namespace "$OWNED_NS" abevalflow/server=foo --overwrite
kubectl create namespace "$FOREIGN_NS" --dry-run=client -o yaml | kubectl apply -f -
kubectl label namespace "$FOREIGN_NS" abevalflow/server=bar --overwrite

kubectl apply -f - <<EOF
apiVersion: rbac.authorization.k8s.io/v1
kind: ClusterRole
metadata:
  name: test-prepare-mcp-eval-server-namespaces
rules:
  - apiGroups: [""]
    resources: ["namespaces"]
    verbs: ["get"]
---
apiVersion: rbac.authorization.k8s.io/v1
kind: ClusterRoleBinding
metadata:
  name: test-prepare-mcp-eval-server-namespaces
roleRef:
  apiGroup: rbac.authorization.k8s.io
  kind: ClusterRole
  name: test-prepare-mcp-eval-server-namespaces
subjects:
  - kind: ServiceAccount
    name: appstudio-pipeline
    namespace: ${TEST_NS}
EOF

# Runner (test) namespace: NetworkPolicies and the
# TaskRuns the negative cases start and inspect.
kubectl apply -f - <<EOF
apiVersion: rbac.authorization.k8s.io/v1
kind: Role
metadata:
  name: test-prepare-mcp-eval-run
  namespace: ${TEST_NS}
rules:
  - apiGroups: ["networking.k8s.io"]
    resources: ["networkpolicies"]
    verbs: ["get", "list", "create", "delete", "deletecollection"]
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
  name: test-prepare-mcp-eval-run
  namespace: ${TEST_NS}
roleRef:
  apiGroup: rbac.authorization.k8s.io
  kind: Role
  name: test-prepare-mcp-eval-run
subjects:
  - kind: ServiceAccount
    name: appstudio-pipeline
    namespace: ${TEST_NS}
EOF

echo "Pre-requirements setup complete for namespace: $TEST_NS (server namespaces: $OWNED_NS, $FOREIGN_NS)"
