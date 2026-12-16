#!/usr/bin/env bash
set -euo pipefail

TASK_COPY="$1"
TEST_NS="$2"
TESTS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$TESTS_DIR/../../.." && pwd)"
CONTEXT="$(kubectl config current-context)"
if [[ "$CONTEXT" != kind-* ]]; then
  echo "publish-to-db tests require a Kind context" >&2
  exit 1
fi
KUBE=(kubectl --context "$CONTEXT" -n "$TEST_NS")
TARGET_NS="${TEST_NS}-writer"
TARGET=(kubectl --context "$CONTEXT" -n "$TARGET_NS")
kubectl --context "$CONTEXT" create namespace "$TARGET_NS" --dry-run=client -o yaml \
  | kubectl --context "$CONTEXT" apply -f -

# Test the writer from this checkout on the published MCP runtime.
PSYCOPG_VERSION="$(sed -n 's/^ARG PSYCOPG_VERSION=//p' "$ROOT/containers/mcp-eval/Containerfile")"
JOB_TEMPLATE=$(mktemp)
trap 'rm -f "$JOB_TEMPLATE"' EXIT
cp "$TESTS_DIR/../templates/publish-to-db-job.yaml" "$JOB_TEMPLATE"
TEST_SETUP=$(cat <<'SH'
set -euo pipefail
python3 -m pip install --no-cache-dir --target /tmp/publish-to-db-deps \
  "psycopg[binary]==$(cat /opt/publish_to_db/psycopg-version)"
export PYTHONPATH="/tmp/publish-to-db-deps:${PYTHONPATH:-}"
SH
)
export TEST_SETUP
yq -i '
  .spec.template.spec.volumes += [{
    "name": "test-assets",
    "configMap": {
      "name": "publish-to-db-test-assets",
      "items": [
        {"key": "store_mcp_results.py", "path": "writer/scripts/store_mcp_results.py"},
        {"key": "db_tls_tunnel.py", "path": "writer/scripts/db_tls_tunnel.py"},
        {"key": "mcp_eval_report_schema.json", "path": "schemas/mcp_eval_report_schema.json"},
        {"key": "scorecard.yaml", "path": "config/scorecard.yaml"},
        {"key": "psycopg-version", "path": "writer/psycopg-version"}
      ]
    }
  }] |
  .spec.template.spec.containers[0].volumeMounts += [
    {"name": "test-assets", "mountPath": "/opt/publish_to_db", "subPath": "writer", "readOnly": true},
    {"name": "test-assets", "mountPath": "/opt/schemas", "subPath": "schemas", "readOnly": true},
    {"name": "test-assets", "mountPath": "/opt/config", "subPath": "config", "readOnly": true}
  ] |
  .spec.template.spec.containers[0].args[0] |= (strenv(TEST_SETUP) + "\n" + .)
' "$JOB_TEMPLATE"

"${KUBE[@]}" create configmap publish-to-db-test-assets \
  --from-file="$TESTS_DIR/../sql/001_create_mcp_tables.sql" \
  --from-file="$TESTS_DIR/test_store_mcp_results.py" \
  --from-file="$TESTS_DIR/../scripts/store_mcp_results.py" \
  --from-file="$ROOT/schemas/mcp_eval_report_schema.json" \
  --from-file="$TESTS_DIR/../scripts/get_pipeline_run_metadata.py" \
  --from-file=publish-to-db-job.yaml="$JOB_TEMPLATE" \
  --dry-run=client -o yaml | "${KUBE[@]}" apply -f -
"${TARGET[@]}" create configmap publish-to-db-test-assets \
  --from-file="$TESTS_DIR/../scripts/store_mcp_results.py" \
  --from-file="$TESTS_DIR/../scripts/db_tls_tunnel.py" \
  --from-file="$ROOT/schemas/mcp_eval_report_schema.json" \
  --from-file="$ROOT/config/scorecard.yaml" \
  --from-literal=psycopg-version="$PSYCOPG_VERSION" \
  --dry-run=client -o yaml | "${TARGET[@]}" apply -f -

yq -i '
  .spec.volumes += [{"name": "test-assets", "configMap": {"name": "publish-to-db-test-assets"}}] |
  (.spec.steps[] | select(.name == "prepare-job")).volumeMounts += [
    {"name": "test-assets", "mountPath": "/opt/publish_to_db/scripts/get_pipeline_run_metadata.py",
     "subPath": "get_pipeline_run_metadata.py", "readOnly": true},
    {"name": "test-assets", "mountPath": "/opt/publish_to_db/templates/publish-to-db-job.yaml",
     "subPath": "publish-to-db-job.yaml", "readOnly": true}
  ]
' "$TASK_COPY"

password="$(openssl rand -hex 16)"
"${KUBE[@]}" create secret generic publish-to-db-test \
  --from-literal=database-url="postgresql+psycopg://postgres:$password@publish-to-db-test.$TEST_NS.svc:5432/mcp_test" \
  --from-literal=postgres-password="$password" \
  --dry-run=client -o yaml | "${KUBE[@]}" apply -f -
"${KUBE[@]}" apply -f - <<'YAML'
apiVersion: rbac.authorization.k8s.io/v1
kind: Role
metadata:
  name: publish-to-db-test
rules:
  - apiGroups: ["tekton.dev"]
    resources: ["pipelineruns"]
    verbs: ["get"]
  - apiGroups: [""]
    resources: ["secrets"]
    resourceNames: ["publish-to-db-test"]
    verbs: ["get"]
YAML
"${KUBE[@]}" create rolebinding publish-to-db-test --role=publish-to-db-test \
  --serviceaccount="$TEST_NS:appstudio-pipeline" \
  --dry-run=client -o yaml | "${KUBE[@]}" apply -f -

"${TARGET[@]}" apply -f - <<'YAML'
apiVersion: rbac.authorization.k8s.io/v1
kind: Role
metadata:
  name: publish-to-db-test
rules:
  - apiGroups: ["batch"]
    resources: ["jobs"]
    verbs: ["get", "create", "delete"]
  - apiGroups: [""]
    resources: ["configmaps", "secrets"]
    verbs: ["get", "create", "delete"]
  - apiGroups: [""]
    resources: ["pods"]
    verbs: ["get", "list", "watch"]
  - apiGroups: [""]
    resources: ["pods/log"]
    verbs: ["get"]
YAML
"${TARGET[@]}" create rolebinding publish-to-db-test --role=publish-to-db-test \
  --serviceaccount="$TEST_NS:appstudio-pipeline" \
  --dry-run=client -o yaml | "${TARGET[@]}" apply -f -

# A fresh database applies the current SQL on every test run.
"${KUBE[@]}" delete pod publish-to-db-test --ignore-not-found
"${KUBE[@]}" apply -f - <<'YAML'
apiVersion: v1
kind: Pod
metadata:
  name: publish-to-db-test
  labels:
    app: publish-to-db-test
spec:
  containers:
    - name: postgres
      image: docker.io/library/postgres:16.14-alpine
      env:
        - name: POSTGRES_DB
          value: mcp_test
        - name: POSTGRES_PASSWORD
          valueFrom:
            secretKeyRef:
              name: publish-to-db-test
              key: postgres-password
      readinessProbe:
        exec:
          command: [pg_isready, -h, 127.0.0.1, -U, postgres, -d, mcp_test]
      volumeMounts:
        - name: schema
          mountPath: /docker-entrypoint-initdb.d
          readOnly: true
  volumes:
    - name: schema
      configMap:
        name: publish-to-db-test-assets
        items:
          - key: 001_create_mcp_tables.sql
            path: 001_create_mcp_tables.sql
---
apiVersion: v1
kind: Service
metadata:
  name: publish-to-db-test
spec:
  selector:
    app: publish-to-db-test
  ports:
    - port: 5432
YAML
"${KUBE[@]}" wait --for=condition=Ready pod/publish-to-db-test --timeout=180s
