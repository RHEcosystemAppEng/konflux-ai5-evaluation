# verify-plugin-evidence

Produces `PLUGIN_VERIFICATION` for official EC policies. It makes no market
eligibility decisions and contains no thresholds.

The task consumes the approved prepared source trusted artifact, immutable image
identity, evaluation summary and report artifact. It transports the actual image
and reports, verifies payload/inventory/hash identity, and checks every detailed
score against the inline schema-2 score matrix. It emits compact execution and
behavioral-health observations plus manifest/summary/report bindings.

`TEST_OUTPUT=SUCCESS` means evidence verification completed. Low measured scores
remain visible and are accepted/rejected by the selected EC market policy.
Missing, mismatched or malformed evidence fails the task.

Use a digest-pinned Task bundle and approved `evidence-image`. EC must verify both
pins and bind the supplied evaluation/report inputs to the approved evaluation
Task's attested results. The runtime is `plugin-pipeline`'s component tools image.
It does not execute plugin-authored scripts.

The image and report registry credentials use the native build account's linked
credentials. Results have a 3,500-byte combined budget and fail on overflow.

Follow the [bundle runbook](../../docs/build-and-update.md) to publish and verify this Task.
The internal managed repository documents [policy installation](https://gitlab.cee.redhat.com/ai5-marketplace/plugin-pipeline/-/blob/per-plugin-componnent/policy/README.md)
and the [versioned result format](https://gitlab.cee.redhat.com/ai5-marketplace/plugin-pipeline/-/blob/per-plugin-componnent/docs/ARCHITECTURE.md#attested-build-results).
To compare the evidence digest with the attached file, follow the
[report retrieval guide](https://github.com/RHEcosystemAppEng/agentic-plugins/blob/b7ddd5d5e535e6ef3c616bcbed99982212a077f0/docs/evaluation-pipelines.md#retrieve-the-reports).
