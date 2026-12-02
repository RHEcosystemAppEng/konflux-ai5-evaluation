#!/bin/bash
# Test-environment setup for publish-to-oci.
#
# The task under test attaches evidence to a registry over HTTPS using
# Konflux credentials. The test environment has no Konflux registry, so
# this hook deploys a local OCI registry (zot) with a self-signed TLS
# certificate into the test namespace and publishes the CA that the test
# injects into the task run via podTemplate env (SSL_CERT_FILE) -- see
# test-publish-to-oci.yaml. The task itself is applied unmodified.
#
# It also grants the appstudio-pipeline service account (which the test
# runner uses) permission to create the nested PipelineRun that drives
# the task end to end.
set -euo pipefail

TASK_COPY="$1" # unused: the task is applied as-is
NS="$2"

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

# --- CA + server certificate for the in-cluster registry service -------
openssl req -x509 -newkey rsa:2048 -nodes -days 1 \
  -subj "/CN=publish-to-oci test CA" \
  -keyout "$TMP/ca.key" -out "$TMP/ca.crt" 2>/dev/null

openssl req -newkey rsa:2048 -nodes -days 1 \
  -subj "/CN=mock-registry" \
  -keyout "$TMP/tls.key" -out "$TMP/tls.csr" 2>/dev/null

openssl x509 -req -in "$TMP/tls.csr" \
  -CA "$TMP/ca.crt" -CAkey "$TMP/ca.key" -CAcreateserial -days 1 2>/dev/null \
  -extfile <(printf 'subjectAltName=DNS:mock-registry,DNS:mock-registry.%s.svc,DNS:mock-registry.%s.svc.cluster.local' "$NS" "$NS") \
  -out "$TMP/tls.crt"

# --- Publish the CA for the test's podTemplate env injection -----------
kubectl -n "$NS" create configmap publish-to-oci-test-ca \
  --from-file=ca.crt="$TMP/ca.crt" \
  --dry-run=client -o yaml | kubectl apply -f - >/dev/null

# --- The mock registry: zot with TLS, anonymous read-write -------------
kubectl -n "$NS" create secret generic mock-registry-tls \
  --from-file=tls.crt="$TMP/tls.crt" --from-file=tls.key="$TMP/tls.key" \
  --dry-run=client -o yaml | kubectl apply -f - >/dev/null

cat > "$TMP/config.json" <<'EOF'
{
  "distSpecVersion": "1.1.1",
  "storage": { "rootDirectory": "/var/lib/registry" },
  "http": {
    "address": "0.0.0.0",
    "port": "5000",
    "tls": { "cert": "/etc/zot/tls/tls.crt", "key": "/etc/zot/tls/tls.key" }
  },
  "log": { "level": "info" }
}
EOF
kubectl -n "$NS" create configmap mock-registry-config \
  --from-file=config.json="$TMP/config.json" \
  --dry-run=client -o yaml | kubectl apply -f - >/dev/null

kubectl -n "$NS" apply -f - <<'EOF'
apiVersion: apps/v1
kind: Deployment
metadata:
  name: mock-registry
spec:
  replicas: 1
  selector:
    matchLabels:
      app: mock-registry
  template:
    metadata:
      labels:
        app: mock-registry
    spec:
      containers:
        - name: zot
          image: ghcr.io/project-zot/zot-linux-amd64:v2.1.23
          args: ["serve", "/etc/zot/config/config.json"]
          ports:
            - containerPort: 5000
          volumeMounts:
            - name: config
              mountPath: /etc/zot/config
              readOnly: true
            - name: tls
              mountPath: /etc/zot/tls
              readOnly: true
            - name: storage
              mountPath: /var/lib/registry
      volumes:
        - name: config
          configMap:
            name: mock-registry-config
        - name: tls
          secret:
            secretName: mock-registry-tls
        - name: storage
          emptyDir: {}
---
apiVersion: v1
kind: Service
metadata:
  name: mock-registry
spec:
  selector:
    app: mock-registry
  ports:
    - port: 5000
      targetPort: 5000
EOF

kubectl -n "$NS" rollout status deployment/mock-registry --timeout=180s

# --- RBAC: let the test pipeline create and watch the nested run -------
kubectl -n "$NS" apply -f - <<'EOF'
apiVersion: rbac.authorization.k8s.io/v1
kind: Role
metadata:
  name: publish-to-oci-test-runner
rules:
  - apiGroups: ["tekton.dev"]
    resources: ["pipelineruns", "taskruns"]
    verbs: ["create", "delete", "get", "list", "watch"]
  - apiGroups: [""]
    resources: ["pods", "pods/log"]
    verbs: ["get", "list"]
---
apiVersion: rbac.authorization.k8s.io/v1
kind: RoleBinding
metadata:
  name: publish-to-oci-test-runner
subjects:
  - kind: ServiceAccount
    name: appstudio-pipeline
roleRef:
  kind: Role
  name: publish-to-oci-test-runner
  apiGroup: rbac.authorization.k8s.io
EOF

echo "publish-to-oci test environment ready in namespace $NS"
