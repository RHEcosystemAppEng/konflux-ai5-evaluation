#!/bin/bash
# Prepares the publish-to-compass test like the mcp-eval-runner: the
# Compass and CA Secrets live in the test namespace (the TaskRun's
# namespace), where the facts ConfigMap and the publish Job are created.
set -e

TEST_NS="$2"

# The TaskRun's in-cluster ServiceAccount creates the facts ConfigMap and
# the publish Job in its own namespace and reads the Job's logs.
kubectl apply -f - <<EOF
apiVersion: rbac.authorization.k8s.io/v1
kind: Role
metadata:
  name: test-publish-job-runner
  namespace: ${TEST_NS}
rules:
  - apiGroups: [""]
    resources: ["configmaps"]
    verbs: ["get", "list", "create", "delete"]
  - apiGroups: ["batch"]
    resources: ["jobs"]
    verbs: ["get", "list", "watch", "create", "patch", "delete"]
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
  name: test-publish-job-runner
  namespace: ${TEST_NS}
roleRef:
  apiGroup: rbac.authorization.k8s.io
  kind: Role
  name: test-publish-job-runner
subjects:
  - kind: ServiceAccount
    name: appstudio-pipeline
    namespace: ${TEST_NS}
EOF

# Dummy Compass Secret and a CA Secret (holding the cluster's root CA as a
# stand-in certificate) in the test namespace, which the publish Job mounts
# directly.
kubectl apply -f - <<EOF
apiVersion: v1
kind: Secret
metadata:
  name: mcp-eval-compass
  namespace: ${TEST_NS}
type: Opaque
stringData:
  api-key: dummy-api-key
  compass-url: https://compass.example.com
EOF

CA_FILE=$(mktemp)
trap 'rm -f "$CA_FILE"' EXIT
kubectl get configmap kube-root-ca.crt -n "${TEST_NS}" -o jsonpath='{.data.ca\.crt}' > "$CA_FILE"
kubectl create secret generic mcp-eval-ca -n "${TEST_NS}" \
  --from-file=ca.crt="$CA_FILE" --dry-run=client -o yaml | kubectl apply -f -

echo "Pre-requirements setup complete for namespace: $TEST_NS"
