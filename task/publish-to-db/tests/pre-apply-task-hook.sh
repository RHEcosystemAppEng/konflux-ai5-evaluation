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

# Test the writer from this checkout on the published MCP runtime.
PSYCOPG_VERSION="$(sed -n 's/^ARG PSYCOPG_VERSION=//p' "$ROOT/containers/mcp-eval/Containerfile")"
"${KUBE[@]}" create configmap publish-to-db-test-assets \
  --from-file="$TESTS_DIR/../sql/001_create_mcp_tables.sql" \
  --from-file="$TESTS_DIR/test_store_mcp_results.py" \
  --from-file="$TESTS_DIR/../scripts/store_mcp_results.py" \
  --from-file="$ROOT/task/generate-compass-facts/config/scorecard.yaml" \
  --from-literal=psycopg-version="$PSYCOPG_VERSION" \
  --dry-run=client -o yaml | "${KUBE[@]}" apply -f -

yq -i '
  .spec.volumes += [{"name": "test-assets", "configMap": {"name": "publish-to-db-test-assets"}}] |
  .spec.steps[0].volumeMounts += [
    {"name": "test-assets", "mountPath": "/opt/publish_to_db/scripts/store_mcp_results.py",
     "subPath": "store_mcp_results.py", "readOnly": true},
    {"name": "test-assets", "mountPath": "/opt/generate_compass_facts/config/scorecard.yaml",
     "subPath": "scorecard.yaml", "readOnly": true}
  ] |
  .spec.steps[0].env += [{"name": "PYTHONPATH", "value": "$(workspaces.reports.path)/.test-deps"}]
' "$TASK_COPY"

password="$(openssl rand -hex 16)"
"${KUBE[@]}" create secret generic publish-to-db-test \
  --from-literal=database-url="postgresql+psycopg://postgres:$password@publish-to-db-test:5432/mcp_test" \
  --from-literal=postgres-password="$password" \
  --dry-run=client -o yaml | "${KUBE[@]}" apply -f -
"${KUBE[@]}" create role publish-to-db-test --verb=get --resource=pipelineruns.tekton.dev \
  --dry-run=client -o yaml | "${KUBE[@]}" apply -f -
"${KUBE[@]}" create rolebinding publish-to-db-test --role=publish-to-db-test \
  --serviceaccount="$TEST_NS:appstudio-pipeline" \
  --dry-run=client -o yaml | "${KUBE[@]}" apply -f -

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
