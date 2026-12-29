#!/bin/bash
# Prepares the mcp-conformance-eval test like the mcp-eval-runner: the
# probe Job runs in the test namespace (the TaskRun's namespace) and the
# MCP stub Service lives in a separate namespace.
set -e

TASK_COPY="$1"
TEST_NS="$2"
# Must match the stub namespace in test-mcp-conformance-eval.yaml
STUB_NS="${TEST_NS}-mcp-stub"

# The TaskRun's in-cluster ServiceAccount creates the probe Job in its own
# namespace and reads its logs.
kubectl apply -f - <<EOF
apiVersion: rbac.authorization.k8s.io/v1
kind: Role
metadata:
  name: test-probe-job-runner
  namespace: ${TEST_NS}
rules:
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
  name: test-probe-job-runner
  namespace: ${TEST_NS}
roleRef:
  apiGroup: rbac.authorization.k8s.io
  kind: Role
  name: test-probe-job-runner
subjects:
  - kind: ServiceAccount
    name: appstudio-pipeline
    namespace: ${TEST_NS}
EOF

# MCP stub Service in a separate namespace. The test ServiceAccount only
# gets read access there (to wait for the stub to become available).
kubectl create namespace "${STUB_NS}" --dry-run=client -o yaml | kubectl apply -f -

kubectl apply -n "${STUB_NS}" -f - <<'EOF'
apiVersion: apps/v1
kind: Deployment
metadata:
  name: mock-mcp-server
spec:
  replicas: 1
  selector:
    matchLabels:
      app: mock-mcp
  template:
    metadata:
      labels:
        app: mock-mcp
    spec:
      containers:
        - name: http-server
          image: registry.access.redhat.com/ubi9/httpd-24:latest
          ports:
            - containerPort: 8080
          resources:
            requests:
              memory: "32Mi"
              cpu: "50m"
            limits:
              memory: "64Mi"
              cpu: "100m"
---
apiVersion: v1
kind: Service
metadata:
  name: mock-mcp-server
spec:
  selector:
    app: mock-mcp
  ports:
    - protocol: TCP
      port: 8080
      targetPort: 8080
EOF

kubectl apply -f - <<EOF
apiVersion: rbac.authorization.k8s.io/v1
kind: RoleBinding
metadata:
  name: test-stub-reader
  namespace: ${STUB_NS}
roleRef:
  apiGroup: rbac.authorization.k8s.io
  kind: ClusterRole
  name: view
subjects:
  - kind: ServiceAccount
    name: appstudio-pipeline
    namespace: ${TEST_NS}
EOF

# In Kind (unlike OpenShift) there is no SCC to assign a consistent UID
# across steps.  ose-cli runs as root while mcp-eval-image runs as non-root,
# causing PermissionError on shared workspace files.  Add a stepTemplate so
# every step runs as root, matching the OpenShift restricted-SCC behaviour.
yq -i '.spec.stepTemplate.securityContext.runAsUser = 0' "$TASK_COPY"

echo "Pre-requirements setup complete for namespace: $TEST_NS (stub: $STUB_NS)"
