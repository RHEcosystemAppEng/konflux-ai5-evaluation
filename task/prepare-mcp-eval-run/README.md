# prepare-mcp-eval-run task

First task of an MCP evaluation run in the `mcp-eval-runner` namespace. It:

1. Checks that `server-namespace` belongs to the MCP server: the namespace must
   exist and its `abevalflow/server` label must equal `component-name`.
   Otherwise the task fails with `server namespace <ns> does not belong to
   <component-name>`. `runner-pipeline-run-uid`, `component-name` and
   `server-pipeline-run-uid` must be lowercase DNS labels of at most 63
   characters.
2. Creates this run's egress NetworkPolicies in the runner namespace. Each policy:
   - selects pods through its `podSelector`, which always includes
     `abevalflow/run=<runner-pipeline-run-uid>`, so it governs only this run's
     pods;
   - carries the same label in its own `metadata.labels`, so that
     `collect-mcp-eval-results` can find and delete the policy;
   - also carries `abevalflow/server=<component-name>` and
     `abevalflow/server-pipeline-run-uid=<server-pipeline-run-uid>` in its
     `metadata.labels` for traceability. These two labels are informational;
     no policy or cleanup step selects on them.

   | NetworkPolicy | pods | egress to |
   |---|---|---|
   | `mcp-eval-<runner-pipeline-run-uid>-mcp` | all of this run's MCP evaluators | pods labeled `abevalflow/mcp-server=true` in `server-namespace` on `service-port`, and DNS |
   | `mcp-eval-<runner-pipeline-run-uid>-openapi` | `abevalflow/openapi-access=true` | `openapi-endpoints` |

   `openapi-endpoints` is a comma-separated list of `IPv4:port` entries, which
   the task validates. The `-openapi` policy is created only if the list is
   not empty; without it the OpenAPI pod has no egress. Egress to the LLM and
   Compass endpoints is not created here; the maintainers' static
   NetworkPolicies allow it.

The task uses the TaskRun's in-cluster ServiceAccount. It needs `get` on
namespaces and `create` on NetworkPolicies in the runner namespace.

## Parameters

| name | description | default value | required |
|---|---|---|---|
| component-name | MCP server name; must equal the server namespace's `abevalflow/server` label | | true |
| server-namespace | Namespace where the MCP server is deployed for this run | | true |
| service-port | MCP server port the MCP evaluators may connect to | | true |
| runner-pipeline-run-uid | Run identifier (the runner PipelineRun UID); lowercase DNS label, at most 63 characters | | true |
| server-pipeline-run-uid | UID of the MCP owner's PipelineRun that requested this run, set as the `abevalflow/server-pipeline-run-uid` label on the NetworkPolicies; lowercase DNS label, at most 63 characters | | true |
| openapi-endpoints | Comma-separated `IPv4:port` list of the external addresses the OpenAPI MCP evaluator may reach; empty means none | `""` | false |
| dns-namespace | Namespace of the cluster DNS resolver | `openshift-dns` | false |
| dns-port | DNS endpoint port for UDP and TCP | `5353` | false |

## Usage

```yaml
- name: prepare-mcp-eval-run
  taskRef:
    resolver: bundles
    params:
    - name: name
      value: prepare-mcp-eval-run
    - name: bundle
      value: "quay.io/ecosystem-appeng/konflux-skill-evaluation/prepare-mcp-eval-run:0.1.0"
    - name: kind
      value: task
  params:
  - name: component-name
    value: $(params.component-name)
  - name: server-namespace
    value: $(params.server-namespace)
  - name: service-port
    value: $(params.service-port)
  - name: runner-pipeline-run-uid
    value: $(context.pipelineRun.uid)
  - name: server-pipeline-run-uid
    value: $(params.pipeline-run-uid)
  - name: openapi-endpoints
    value: $(params.openapi-endpoints)
```
