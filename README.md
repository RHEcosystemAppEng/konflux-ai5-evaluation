# Reusable Konflux plugin build Tasks

This catalog supplies four Tekton Tasks for building a plugin Component. The developer-tenant operator and plugin owner review the approved bundle references in the consumer PipelineRun. The evaluator and evidence Tasks produce facts about the selected image. Enterprise Contract (EC) uses those facts when it evaluates the Snapshot.

## Start with the job you need to do

| Job | Guide |
|---|---|
| Add a plugin, author a Tier 2 submission or request evaluation | [Plugin owner guide](https://gitlab.cee.redhat.com/ai5-marketplace/agentic-plugins/-/blob/per-plugin-componnent/docs/native-plugin-publication.md) |
| Connect the prepared inventory, evaluator, report and evidence Tasks | [Consumer wiring](docs/onboarding.md) |
| Build or update an evaluator image or Task bundle | [Build, test and roll out a bundle](docs/build-and-update.md) |
| Diagnose an EC denial or run a release | [Managed operator runbook](https://gitlab.cee.redhat.com/ai5-marketplace/plugin-pipeline/-/blob/per-plugin-componnent/RUNBOOK.md) |

## Task interfaces

| Task | Result used downstream |
|---|---|
| [aeh-skill-eval](task/aeh-skill-eval/README.md) | Evaluates every ID in the package. Emits `PLUGIN_EVALUATION`, tier and publication results, and the digest-addressed report reference. |
| [verify-plugin-evidence](task/verify-plugin-evidence/README.md) | Compares the actual image, complete inventory, report archive and compact scores. Emits `PLUGIN_VERIFICATION`. |
| [collect-plugin-context](task/collect-plugin-context/README.md) | Reads Compass ownership, lifecycle and requested SoundChecks. Emits `COMPASS_CONTEXT` bound to the package, image and source revision. |
| [check-pr-label](task/check-pr-label/README.md) | Resolves explicit tiers or looks up the merged change and emits `tiers` and `should-evaluate`. |

The catalog provides evaluator 4.0.0, verifier and context collector 1.0.0, and label selector 0.2.2. The Telco reference build uses evaluator 4.0.0 with v5.1 runner and trial images and a newer 0.3.0 label selector. See [consumer wiring](docs/onboarding.md) for the full runtime pins and [bundle inspection](docs/build-and-update.md#inspect-a-consumers-bundles) for how to read the exact Task used by a build.

The upstream `run-script-oci-ta` preparation Task and shared `plugin-component-build` Pipeline are separately resolved build dependencies. The build Pipeline's bundle reference is recorded in the consumer PipelineRun. The catalog's Makefile builds the Task bundles in this repository. [Shared CI and Task integration tests](SHARED-CI.md)
