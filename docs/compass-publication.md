# Publish evaluation facts to Compass

An **IntegrationTestScenario (ITS)** tells Konflux which pipeline to run when a Snapshot is created. A Snapshot identifies the source and image that were built. This optional scenario verifies the signed evidence for one plugin and sends its facts to Compass SoundCheck. The GitHub rh-sre build alone does not install it.

| Setting | Effect |
|---|---|
| `evaluate` on the PR before merge | Requests Tier 2 on the matching push |
| `custom.appstudio.openshift.io/compass-publish: 'true'` on the push PipelineRun | Opts that build into the installed Compass scenario |
| `test.appstudio.openshift.io/optional: 'true'` on the ITS | Keeps the publication check optional for release. It can still run and write facts. |

An opted-in Tier 1 push can publish static observations. A missing behavioral measurement stays unavailable. To publish a full evaluation, enable the scenario **before** merging the labeled PR.

## 1. Prepare the developer namespace

Save [compass-publication-its.yaml](examples/compass-publication-its.yaml) locally. It pins the [PipelineRun bundle](../pipelines/compass-publication/compass-publication.yaml) used by the rh-sre and rh-telco scenarios on 2026-12-21 and sets `PUBLISHER_IMAGE` to the [shared plugin tools image](onboarding.md#choose-the-plugin-tools-image). Those deployments used an older publisher. For an existing installation, [check pull access and approvals](build-and-update.md#check-the-plugin-tools-image) before updating the scenario. Keep the write Secret in the scenario even when the build uses the same image.

| What to customize | Where to find it |
|---|---|
| `metadata.name`, `spec.application`, `COMPONENT` | Replace `example-app` with your Application and both occurrences of `example-plugin` with your Component name. Keep the scenario name unique. |
| `POLICY_CONFIGURATION` | The tenant’s core evidence EnterpriseContractPolicy in `namespace/name` form. Use the value from the Component’s evidence scenario. If no evidence scenario exists, ask the tenant operator for the policy namespace and name before installing this scenario. The policy must approve the actual producers and verify the package, report and Compass context. |
| `COMPASS_URL`, `COMPASS_SECRET`, `COMPASS_TOKEN_KEY` | Use the same Compass endpoint as the build. Provision a dedicated write Secret and supply its name and actual token key name. Keep the build’s read credential separate. |
| `REGISTRY_SECRET` | Registry read Secret with key `.dockerconfigjson` for the candidate image, signed attestations and report attachment. |
| Trust, storage and access | This PipelineRun mounts ConfigMap `trusted-ca` with key `ca-bundle.crt` and requests a 1 GiB ReadWriteOnce workspace. Confirm integration service account image pulls and network access to the registry and Compass. The publisher uses the fact prefix `ai5-marketplace:default/`. Confirm the target catalog expects it. |

## 2. Register the scenario

The integration service supplies `SNAPSHOT`. Keep `resourceKind: pipelinerun` because the bundle defines a run with a workspace.

Use the [push context](https://konflux-ci.dev/docs/testing/integration/choosing-contexts/). Adding `component_<name>` would also match PRs. Instead, the publisher checks the triggering Component against `COMPONENT` and the opt-in label. Other pushes in the Application may start a scenario that returns `skip`.

With `KONFLUX_CONTEXT` and `DEV_NS` from [step 0](onboarding.md#0-create-the-application-and-component), have the tenant operator review the preview and apply it through the tenant’s normal process.

```sh
oc --context="$KONFLUX_CONTEXT" -n "$DEV_NS" apply --dry-run=server -f compass-publication-its.yaml
```

For tenants using direct apply, after review run these commands.

```sh
oc --context="$KONFLUX_CONTEXT" -n "$DEV_NS" apply -f compass-publication-its.yaml
oc --context="$KONFLUX_CONTEXT" -n "$DEV_NS" get integrationtestscenarios
```

Check the Application’s Integration tests tab for the scenario. See the [official integration guide](https://konflux-ci.dev/docs/testing/integration/creating/) for the resolver, workspace and service account behavior.

## 3. Opt in the push and verify delivery

Add this entry under the existing `metadata.labels` in `.tekton/<plugin>-push.yaml` only. Preserve the Application, Component and build labels. The GitLab renderer may already include it.

```yaml
custom.appstudio.openshift.io/compass-publish: 'true'
```

1. [Merge a matching change](onboarding.md#5-request-a-full-evaluation). Open the resulting push Snapshot and select the Compass integration run. A failed build without a Snapshot cannot start the scenario.
2. Check that the publication run carries `appstudio.openshift.io/component` matching `COMPONENT` and the opt-in label above. If `select-component` returns `skip`, check label propagation and the target name. The selected Component must occur once in the Snapshot.
3. Confirm `verify-enterprise-contract` passed. The publisher uses the signed build statement to locate and verify the report archive. A failed check stops publication.
4. Inspect the `publish-compass` TaskRun’s `COMPASS_PUBLICATION` result for `facts_published`. The build’s `TEST_OUTPUT_PUBLICATION` only covers the registry upload. [Check a specific skill, image and fact](https://github.com/RHEcosystemAppEng/agentic-plugins/blob/konflux-p02/docs/evaluation-pipelines.md#how-do-my-facts-reach-compass).

To check the result from the CLI, set `PUBLICATION_RUN` to the Compass integration PipelineRun name from the push Snapshot. Use the context and namespace from [onboarding](onboarding.md#0-create-the-application-and-component).

```sh
oc --context="$KONFLUX_CONTEXT" -n "$DEV_NS" get taskruns \
  -l "tekton.dev/pipelineRun=$PUBLICATION_RUN" -o json |
  jq '.items[] | {task: .metadata.labels["tekton.dev/pipelineTask"],
    status: .status.conditions[0].reason,
    publication: [.status.results[]? | select(.name == "COMPASS_PUBLICATION") | .value]}'
```

An empty `publication` list is expected for the selection and verification tasks. If the publisher has no result, inspect its status and logs.

Before retrying a failed publisher, check which batches Compass already accepted. A rerun can resend facts from the selected revision.
