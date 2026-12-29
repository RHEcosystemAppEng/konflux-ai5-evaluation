# Trace an rh-sre evaluation

Use the [PR](https://github.com/RHEcosystemAppEng/agentic-plugins/blob/b7ddd5d5e535e6ef3c616bcbed99982212a077f0/.tekton/rh-sre-pull-request.yaml) and
[push](https://github.com/RHEcosystemAppEng/agentic-plugins/blob/b7ddd5d5e535e6ef3c616bcbed99982212a077f0/.tekton/rh-sre-push.yaml) files together. They resolve published
bundles by digest. Editing a Task on `main` leaves those pins unchanged.

| Event | `tiers` | What the selected bundle does |
|---|---|---|
| Matching pull request targeting `main` | `'1'` | Run Tier 1 without a label lookup. |
| Matching push to `main` | `auto` | Find the merged PR for this commit and branch. A matching `evaluate` label requests `1,2`. A successful lookup without a match selects `1`. |

If the first GitHub page returns HTTP 422 with `No commit found for SHA: <current-sha>`
for the build SHA, the selector chooses Tier 1. Check whether the selected
repository has the commit, especially when using a mirror. Other lookup
errors stop the build.

## Follow the data

1. `prepare-plugin` emits the package manifest and ordered skill IDs. The
   [Pipeline](../../pipelines/plugin-component-build/plugin-component-build.yaml)
   passes `$(tasks.prepare-plugin.results.SCRIPT_OUTPUT_ARRAY[*])` as
   `changed-skills`. This includes every packaged skill, even for a one-file change.
2. [aeh-skill-eval](../../task/aeh-skill-eval/README.md) runs one batch in
   `evaluation-image`. The Pipeline maps `trial-image` to the Task's `aeh-image`.
   On push, `llm-model` selects the review model. The [submission profiles](https://github.com/RHEcosystemAppEng/agentic-plugins/blob/b7ddd5d5e535e6ef3c616bcbed99982212a077f0/submissions/rh-sre/cve-validation/eval-control.yaml)
   define the agent and judge. Leave model overrides unset to preserve them.
3. Set `persist` to the empty string explicitly in both PipelineRuns. Pipeline
   2.0.0 defaults to `postgres`. Task 4.0.0 forwards the value to CLI 0.8,
   which rejects nonempty destinations. OCI attachment uses the built image URL
   and digest independently. No database, S3 or Compass writer runs in the CLI.
4. Read `TEST_OUTPUT_TIER_A` and `TEST_OUTPUT_TIER_B` separately.
   `TEST_OUTPUT` reflects Tier 1. `TEST_OUTPUT_PUBLICATION` covers OCI
   attachment. The TaskRun's `skill-reports-ARTIFACT_OUTPUTS` locates the archive.
   Compare `PLUGIN_EVALUATION.evidence_digest` with the bytes of
   `component-evaluation.json` inside it. [Retrieve and inspect the reports](https://github.com/RHEcosystemAppEng/agentic-plugins/blob/b7ddd5d5e535e6ef3c616bcbed99982212a077f0/docs/evaluation-pipelines.md#retrieve-the-reports).
5. Verification binds evidence to the built plugin. Context collection reads
   Compass. Chains signs build results and Enterprise Contract checks policy.
   A separately installed [publisher](../../pipelines/compass-publication/compass-publication.yaml)
   can write facts after verification for opted-in Components. A successful
   attachment alone says nothing about those writes.

## Check the selector

| Task and mode | Selected inputs | Results |
|---|---|---|
| [0.3.0 pin](https://github.com/RHEcosystemAppEng/konflux-ai5-evaluation/blob/8a8d5ac9df34a006004189dea3158cd9a9a73559/task/check-pr-label/check-pr-label.yaml) or [current plugin mode](../../task/check-pr-label/README.md#plugin-evaluation-tiers) | `tiers`, `source-url`, `current-sha`, `target-branch`, `label-name` | `tiers` and `should-evaluate` |
| [generic mode](../../task/check-pr-label/README.md#generic-label-check) | `git-url`, `target-label` and a PR number or revision | `has-label` |

A nonempty Task `git-url` **or** `target-label` selects the generic
mode. Each mode writes only its own results. The Pipeline already maps its
`git-url` to the Task's `source-url` and consumes `tiers`. Keep that mapping.
Setting `mirror-source` makes the plugin lookup use only that repository.

At the catalog root, run the following checks with Python 3 and PyYAML.

```sh
python3 hack/check-plugin-component-build.py
python3 hack/check-compass-publication.py
```

These checks cover the source interfaces. [Inspect the published bundle](../build-and-update.md#test-a-konflux-selector-bundle)
before changing the consumer. An explicit Tier 1 run verifies resolution and
result wiring. To test `auto`, use known merged revisions with and without
`evaluate` and check `EVALUATION_TIERS` for `1,2` and `1` respectively.
