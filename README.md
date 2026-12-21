# Reusable Konflux plugin builds

The Tekton build Pipeline and its versioned Tasks produce signed build evidence
for native, per-plugin Konflux Components. `plugin-pipeline` owns Enterprise
Contract integration scenarios, policies, and managed release wiring.

Task layout, versioning, linting, and integration tests follow `task-repo-shared-ci`.
[Shared CI setup](SHARED-CI.md)

## Start with the job you need to do

| Job | Guide |
|---|---|
| Existing plugin, no Konflux Component yet | [Register it, connect PaC and verify both tiers](docs/onboarding.md) |
| Configure EnMaaS or another provider | [Model credentials and OpenShift trial pods](docs/workload-setup.md) |
| Send skill facts to Compass | [Install the optional publication scenario](docs/compass-publication.md) |
| Author a Tier 2 submission | [Plugin owner guide](https://github.com/RHEcosystemAppEng/agentic-plugins/blob/konflux-p02/docs/README.md) |
| Connect a plugin build to the catalog | [PipelineRun setup](docs/onboarding.md#1-connect-pipelines-as-code) and [rh-sre walkthrough](docs/examples/skills-evaluation-usage.md) |
| Build or update an evaluator image or Task bundle | [Build and roll out a bundle](docs/build-and-update.md) |
| Diagnose an EC denial or run a release | [Managed operator runbook](https://gitlab.cee.redhat.com/ai5-marketplace/plugin-pipeline/-/blob/per-plugin-componnent/RUNBOOK.md) |

The catalog lives on `RHEcosystemAppEng/konflux-ai5-evaluation`, branch `main`.
The [evaluator](https://github.com/RHEcosystemAppEng/agentic_eval_flow/blob/skill-evaluator/Docs/konflux-integration-guide.md) lives on `skill-evaluator`.
Use the consumer's pinned digests to reproduce an existing build.

## Build Pipeline

[`plugin-component-build`](pipelines/plugin-component-build/plugin-component-build.yaml)
packages and evaluates one plugin, then produces the image and evidence for EC.
Its PipelineRun supplies the Task bundle and runtime image digests as parameters.
Build the Pipeline bundle using `tekton-bundle-builder-oci-ta` with
`pipelines/plugin-component-build` as the Component source context. Set the
generated PipelineRun's `path-context` to
`pipelines/plugin-component-build/plugin-component-build.yaml`.
Pull requests targeting `main` build a temporary bundle tagged `on-pr-<sha>`.
Pushes to `main` that change the Pipeline or its publish configuration publish
a bundle tagged with the commit SHA. Pin that bundle's digest in consumers.

Automatic tier selection reads the `tiers` result of `check-pr-label`.
The [rh-sre invocation](https://github.com/RHEcosystemAppEng/agentic-plugins/blob/9d7589a95411f2931d15bf75d20d027545c014ca/.tekton/rh-sre-push.yaml) pins 0.4.2. The
[current Task](task/check-pr-label/README.md) supports the same inputs as well
as a separate generic label check. The Pipeline maps its `git-url` to
`source-url` on the Task. For a mirror, use `mirror-source` to query only
the upstream where requests are merged. Preserve the merge SHA and target branch.
[Verify a candidate bundle](docs/build-and-update.md#test-a-konflux-selector-bundle).

For CLI 0.8, pass an empty `persist` in both PipelineRuns. Pipeline 2.0.0
defaults to `postgres`, which this runner rejects. The build attaches an
OCI archive and emits results for Chains independently of this setting.

## Compass publication

The build reads Compass to capture catalog context. To write facts, install the
[publication PipelineRun](pipelines/compass-publication/compass-publication.yaml)
as a separate integration scenario. It selects the triggering Component when
`custom.appstudio.openshift.io/compass-publish=true`.

Enterprise Contract verifies the signed build statement (attestation) for the
Snapshot image. The publisher reads `report-json.json` from the shared workspace,
matches the approved attestation, then retrieves and verifies the report archive
it identifies. The `publish-compass` Task sends a batch per skill and records the
total in `COMPASS_PUBLICATION`. [Trace a missing fact](https://github.com/RHEcosystemAppEng/agentic-plugins/blob/konflux-p02/docs/evaluation-pipelines.md#how-do-my-facts-reach-compass)
or [inspect the internal architecture](https://gitlab.cee.redhat.com/ai5-marketplace/plugin-pipeline/-/blob/per-plugin-componnent/docs/ARCHITECTURE.md#how-facts-reach-compass).

The `pipeline-compass-publication` Component uses the same Tekton bundle builder
as the build Pipeline. The IntegrationTestScenario resolves the PipelineRun
from its digest-pinned bundle with `resourceKind: pipelinerun`.

## Supported Task catalog

| Task | Version | Responsibility |
|---|---|---|
| [aeh-skill-eval](task/aeh-skill-eval/README.md) | 4.0.0 | Evaluate the package, emit schema-2 scores for Chains and attach complete reports |
| [verify-plugin-evidence](task/verify-plugin-evidence/README.md) | 1.0.0 | Bind actual image, package inventory, report hashes and score evidence |
| [collect-plugin-context](task/collect-plugin-context/README.md) | 1.0.0 | Collect ownership, lifecycle and requested Compass observations |
| [check-pr-label](task/check-pr-label/README.md) | 0.4.2 | Check a PR or MR for a label, or resolve plugin evaluation tiers. |
| [parse-snapshot](task/parse-snapshot/README.md) | 0.1.0 | Parses a Konflux Snapshot JSON to extract component image, git URL, revision, and name |
| [create-namespace](task/create-namespace/README.md) | 0.1.0 | Creates an ephemeral namespace on a remote cluster for MCP server evaluation |
| [deploy-mcp](task/deploy-mcp/README.md) | 0.1.0 | Deploys an MCP server into the ephemeral namespace via Helm chart |
| [deploy-mcp-oci-ta](task/deploy-mcp/README.md#trusted-artifacts-variant) | 0.1.0 | OCI Trusted Artifacts variant of deploy-mcp |
| [wait-ready](task/wait-ready/README.md) | 0.1.0 | Waits for all Deployments/StatefulSets in the namespace to complete rollout |
| [mcp-static-eval](task/mcp-static-eval/README.md) | 0.1.0 | Static checks (secrets, code execution, license) against MCP server source |
| [mcp-static-eval-oci-ta](task/mcp-static-eval/README.md#trusted-artifacts-variant) | 0.1.0 | OCI Trusted Artifacts variant of mcp-static-eval |
| [mcp-conformance-eval](task/mcp-conformance-eval/README.md) | 0.1.0 | Deterministic conformance probes against a deployed MCP server (no LLM) |
| [mcp-behavioral-eval](task/mcp-behavioral-eval/README.md) | 0.1.0 | LLM-driven behavioral evaluation using mcpchecker against a deployed MCP server |
| [generate-compass-facts](task/generate-compass-facts/README.md) | 0.1.0 | Generates Compass SoundCheck fact payloads from MCP evaluation summaries |
| [publish-to-compass](task/publish-to-compass/README.md) | 0.1.0 | Publishes generated fact payloads to Compass SoundCheck |
| [publish-to-oci](task/publish-to-oci/README.md) | 0.1.0 | Attaches MCP evaluation facts and reports to the built image as an OCI referrer, with a best-effort `summary.json` |
| [teardown-namespace](task/teardown-namespace/README.md) | 0.1.0 | Deletes the ephemeral evaluation namespace (`finally` block) |

The rh-sre example always selects Tier 1. The label is not required for redhat-only. Missing
behavior stays unavailable. Task success records evidence collection/execution;
it does not grant market eligibility. Tekton Chains includes the declared results
in signed image provenance. Native EC checks approved producers and every skill.

Start with [onboarding](docs/onboarding.md). Task READMEs describe interfaces,
Secrets and workspaces.

Preparation uses the official Konflux `run-script-oci-ta` Task and the
[shared plugin tools image](docs/onboarding.md#choose-the-plugin-tools-image).
The same image can verify evidence, read Compass context and publish facts in
the separate [Compass scenario](docs/compass-publication.md).

The separate MCP Task `publish-to-compass` creates a temporary ConfigMap on the target cluster to
mount generated fact files into its publishing Job. The task deletes that
ConfigMap after the Job finishes.

## Publication and validation

Task bundles can also be published manually under
`quay.io/ecosystem-appeng/konflux-skill-evaluation/<task-name>:<version>`:

```sh
hack/build-and-push-bundles.sh TASK_NAME
```

Pin the returned digest in consumers and their managed producer allowlists.
You can also re-resolve a published digest with
`skopeo inspect docker://quay.io/ecosystem-appeng/konflux-skill-evaluation/<task-name>:<version>`.
Task changes require a version bump and CHANGELOG entry; see
[shared CI standards](SHARED-CI.md).

Run the local checks with the commands below. The shared CI workflow discovers
Tekton test Pipelines under each Task's `tests/` directory.
[Task validation and integration tests](SHARED-CI.md#task-validation-and-integration-tests)

```sh
hack/checkton-local.sh
hack/missing-ta-tasks.sh
python3 hack/check-plugin-component-build.py
python3 hack/check-compass-publication.py
```

Legacy Matrix aggregation, catalog-SHA discovery/registration Tasks and their
onboarding examples have been removed. Plugin coverage comes from the immutable
package inventory; publication is governed by native Snapshots, EC and managed
ReleasePlans/Admissions. Historical implementations remain in Git history.
