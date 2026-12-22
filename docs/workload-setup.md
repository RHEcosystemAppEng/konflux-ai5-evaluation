# Configure model access and OpenShift trials

[Onboarding step 4](onboarding.md#4-configure-models-and-trial-pods) starts here. Use this checklist with your Konflux tenant operator and the administrator of the workload OpenShift cluster (OCP). A trial is one attempt to answer a test case. Trials create temporary pods and consume model quota.

## Where each credential goes

The build runs the evaluator in Konflux. The evaluator uses a kubeconfig to ask OpenShift to start trial pods. The pods read their own provider credentials. The same Secret name can appear in two namespaces with different keys.

| Location | Resource or parameter | What to provision |
|---|---|---|
| Konflux developer namespace | `llm-secret` | Secret with key `api-key`. The [evaluation Task](../task/aeh-skill-eval/aeh-skill-eval.yaml) passes that one key to its review, agent and judge clients. Check access to all selected models. |
| Konflux developer namespace | `aeh-kubeconfig-secret` | Secret with key `kubeconfig`. Supply a self-contained kubeconfig for the workload identity, including cluster trust. The Task mounts it at `/var/workload/kubeconfig`. The Pipeline default Secret is `agentic-plugins-konflux-sa-kubeconfig`. |
| Konflux developer namespace | `ca-bundle-configmap` | ConfigMap with `ca-bundle.crt` for the evaluator and Compass reader. Keep `insecure-ssl: 'false'`. Confirm the build pods can reach the workload API and model endpoints. |
| Workload cluster | `workload-namespace` | A namespace for temporary pods, with quota for concurrent trials and network access to the registry and model endpoints. The example uses `agentic-plugins-evaluation`. |
| Workload namespace | `workload-credentials-secret` | Secret read as environment variables inside trial pods. For the Anthropic-compatible example use `ANTHROPIC_API_KEY` and the gateway’s `ANTHROPIC_BASE_URL`. Add the corresponding provider keys for any other in-pod clients, for example `OPENAI_API_KEY` and `OPENAI_BASE_URL` for an OpenAI-compatible client. A key called only `api-key` will not configure those SDKs. |
| Workload namespace | `workload-service-account` | The service account **used by the trial pod**. Ensure it can pull the digest in `trial-image`, linking an image pull Secret if the registry is private. An empty value leaves service account selection to the runtime and cluster. |
| Trial image and environment | Internal certificate trust | The build ConfigMap does not mount into trial pods. For internal CAs, provide trusted certificates in the trial environment and point `SSL_CERT_FILE` or `NODE_EXTRA_CA_CERTS` at files present there as needed. |

Use the tenant’s Secret provisioning process. Give trial pods only the credentials needed for the tests. Keep build, registry and Compass write credentials out of the trial provider Secret. [Build access for Tier 1](onboarding.md#build-access-for-tier-1) covers clone, workspace, selector and catalog access.

## Configure EnMaaS or another provider

The [rh-sre push](https://github.com/RHEcosystemAppEng/agentic-plugins/blob/9fe17c24c1dfd4063ea8dad32af22f0a02d540b8/.tekton/rh-sre-push.yaml) uses EnMaaS with GLM 5.3. The agent writes an answer, judges score it, and optional reviews assess the skill and submission. These roles can use different models.

Merge these entries into the push PipelineRun’s `spec.params` by name. Replace sample Secret names, workload settings and endpoints with the ones your operators provisioned. Do not duplicate parameters already in the file.

```yaml
- name: llm-secret
  value: rh-sre-enmaas-credentials
- name: llm-api-base
  value: https://api.enmaas.devshift.net/v1
- name: llm-model
  value: rits/zai-org/glm-5-3
- name: agent-api-base
  value: https://api.enmaas.devshift.net
- name: aeh-kubeconfig-secret
  value: agentic-plugins-konflux-sa-kubeconfig
- name: workload-namespace
  value: agentic-plugins-evaluation
- name: workload-credentials-secret
  value: rh-sre-enmaas-credentials
- name: workload-service-account
  value: example-trial-runner
- name: ca-bundle-configmap
  value: trusted-ca
- name: insecure-ssl
  value: 'false'
- name: skill-review
  value: 'true'
- name: submission-review
  value: 'on'
- name: n-concurrent
  value: '1'
```

Start with one concurrent case while checking quota. Both reviews can make model calls on a Tier 1 push. Leave the PR reviews off for the static test when policy permits.

For EnMaaS, the example agent uses the gateway root and the review client uses the `/v1` endpoint. The Task also uses `llm-api-base` for the judge client. Set the workload endpoints to match the corresponding provider. Check the [control profile](https://github.com/RHEcosystemAppEng/agentic-plugins/blob/9fe17c24c1dfd4063ea8dad32af22f0a02d540b8/submissions/rh-sre/system-context/eval-control.yaml) for the model names.

```yaml
models:
  skill: anthropic/rits/zai-org/glm-5-3
  judge: anthropic:/rits/zai-org/glm-5-3
```

The judge uses a colon after `anthropic`. Keep the same models across both arms. Setting `llm-model` changes reviews only. The GitHub example inherits agent and judge names from each submission. Use `aeh-model-override` and `aeh-judge-model-override` only to override the batch deliberately.

**Another provider?** Confirm that the agent client and judges support its API and [model syntax](https://github.com/RHEcosystemAppEng/agentic_eval_flow/blob/skill-evaluator/Docs/submission-formats.md#models-and-effort). Set the two base URLs, review model, submission models, per-judge settings and workload provider keys together. If the build clients need separate tokens, ask the platform team about a compatible gateway or Task. This Task maps all three build clients to one Secret key.

## Check OpenShift access before merging

The **identity in the kubeconfig** creates and cleans up pods. It can differ from the trial service account. Ask the workload operator to run these read-only checks using the same identity, with `WORKLOAD_KUBECONFIG` set to its approved local file path. The commands do not switch your current context.

```sh
WORKLOAD_NS=agentic-plugins-evaluation
PROVIDER_SECRET=rh-sre-enmaas-credentials
for verb in create get list watch delete; do
  oc --kubeconfig="$WORKLOAD_KUBECONFIG" -n "$WORKLOAD_NS" auth can-i "$verb" pods
done
oc --kubeconfig="$WORKLOAD_KUBECONFIG" -n "$WORKLOAD_NS" auth can-i create pods --subresource=exec
oc --kubeconfig="$WORKLOAD_KUBECONFIG" -n "$WORKLOAD_NS" auth can-i get pods --subresource=log
oc --kubeconfig="$WORKLOAD_KUBECONFIG" -n "$WORKLOAD_NS" auth can-i get "secret/$PROVIDER_SECRET"
```

Expect `yes` for each check. The [evaluator preflight](https://github.com/RHEcosystemAppEng/agentic_eval_flow/blob/skill-evaluator/abevalflow/workflow/readiness.py) reads the named provider Secret. Scope that permission to the named Secret. These checks do not test image pulls, model authorization or network routes.

If you have local workload access, use the [preflight walkthrough](https://github.com/RHEcosystemAppEng/agentic-plugins/blob/konflux-p02/docs/native-plugin-publication.md#live-trials) with your own skill and settings. Otherwise, coordinate the first push with the operator. For a pending pod check events, quota and image pulls. For TLS or 403 errors identify which client failed and check its CA, endpoint, Secret and model access.

[Continue to the merge push and request both tiers](onboarding.md#5-request-a-full-evaluation).
