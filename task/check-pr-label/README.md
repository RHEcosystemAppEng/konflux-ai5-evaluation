# check-pr-label

Version 0.2.0 adds plugin tier selection alongside the generic label check.
Both interfaces run in one Python step. The [changelog](CHANGELOG.md) explains
why the original PR #40 bundle reports 0.4.2.

| Existing inputs | Results |
|---|---|
| `git-url`, `target-label`, and PR number or Git revision | `has-label` |
| `tiers`, `current-sha`, `target-branch`, and repository settings | `tiers`, `should-evaluate` |

The Task selects the generic interface when `git-url` or `target-label` is
supplied. Plugin Pipelines pass `source-url` and optionally `mirror-source`.
Each interface writes its own results. The [plugin Pipeline](../../pipelines/plugin-component-build/plugin-component-build.yaml)
maps its `git-url` to Task `source-url`. Leave the Task's `git-url` and
`target-label` empty for that path. [Test a Konflux PR bundle](../../docs/build-and-update.md#test-a-konflux-selector-bundle).

The first log line identifies the selected mode before validation. Errors
include the same mode. If you expected a generic check but see
`plugin mode (tiers='auto')`, check that the Pipeline passes both `git-url`
and `target-label` to the Task with nonempty values.

**Upgrading to 0.2.0** — Both interfaces verify TLS. Generic checks previously
skipped verification. If your Git API uses an internal CA, put the PEM chain
in `ca-bundle.crt` in the namespace's `trusted-ca` ConfigMap, or set
`ca-bundle-configmap` to another ConfigMap with that key. System CAs remain trusted.

## Generic label check

Checks whether a specific pull request or merge request, or one associated with
a commit, has a target label. Supports GitHub, GitHub Enterprise, and GitLab hosts.
Returns a string result that can gate an optional evaluation task.

For the skills evaluation gate using commit lookup, set `target-label: evaluate`
and `pr-status-is: merged`.

## Parameters

| name | description | default value | required |
|---|---|---|---|
| git-url | HTTPS repository URL; its host selects the GitHub or GitLab API | | true |
| git-revision | Commit SHA used when no PR/MR number is available | `""` | For commit lookup |
| pr-number | Repository-scoped GitHub PR number or GitLab MR IID | `""` | false |
| target-label | Label to look for | | true |
| pr-status-is | Commit lookup only: `open`, `merged`, `closed`, or empty for any status. | `""` | false |
| git-token-secret-name | The default selects `git-secret` for generic lookup and `agentic-plugins-gitlab-sa` for GitLab tier selection. | `check-pr-label-default` | false |
| git-token-secret-key | Key containing the token in that Secret | `password` | false |

## Results

| name | description |
|---|---|
| has-label | `true` if the selected request has the label, `false` if it lacks the label. |

The task writes `has-label` after checking the selected request for the label. Missing
credentials, API errors (including authentication failures and direct-lookup
404s), malformed or unusable responses, and no associated requests fail the
task without writing a result. Unsupported hosts and invalid status values
for commit lookup also fail the task.

Request selection uses explicit `pr-number` first, then the optional
`CONTEXT_PR_NUMBER` environment variable injected by the calling PipelineRun.
When both are empty, commit lookup is used and all response pages are read.
The optional status filter is applied before selecting a request. If no associated
request matches the requested status, the task fails. If exactly one
candidate remains, it is selected. If multiple candidates remain, the task warns
and checks only the most recently created request, using
`created_at` rather than API response order or update time. Invalid or missing
creation dates fail selection when multiple candidates remain.

Only the selected candidate's label is checked; an older candidate with the label
cannot enable the gate when the newest candidate lacks it.
A direct lookup failure fails the task without falling back to SHA lookup.
Direct pushes with no associated PR/MR are unsupported and fail the task.

## Workspaces

None.

## Secrets

| Secret (param) | Keys | Source | Purpose |
|---|---|---|---|
| `git-token-secret-name` | `git-token-secret-key` | Namespace running the Task | Required token to read pull or merge requests from the Git API. |

The task sends the token through the GitHub `Authorization` header or GitLab
`PRIVATE-TOKEN` header. Hostnames must contain `github` or `gitlab`, matching
the source task's platform detection.

## Usage

Set `bundle` to the verified digest-qualified reference for 0.2.0. Keep the
resolver name and your existing inputs. [Build and verify the bundle](../../docs/build-and-update.md#3-publish-one-reviewed-task-and-verify-its-digest)

```yaml
- name: check-pr-label
  taskRef:
    resolver: bundles
    params:
    - name: name
      value: check-pr-label
    - name: bundle
      value: <digest-qualified-check-pr-label-bundle>
    - name: kind
      value: task
  params:
  - name: git-url
    value: $(tasks.parse-snapshot.results.git-url)
  - name: git-revision
    value: $(tasks.parse-snapshot.results.git-revision)
  - name: target-label
    value: evaluate
  - name: pr-status-is
    value: merged
```

Use `$(tasks.check-pr-label.results.has-label)` in a downstream task's `when`
expression to run it only when the result is `true`.

The published 0.4.0 bundle is
`quay.io/ecosystem-appeng/konflux-skill-evaluation/check-pr-label:0.4.0@sha256:8859848c691746bf4f5760de3297809511984457a2503e529501275b600a18c5`.
It applies the status filter after selecting a request, including on direct lookups.

## Plugin evaluation tiers

| `tiers` | Behavior |
|---|---|
| `1` | Tier 1 with no API lookup |
| `1,2` | Both tiers with no API lookup |
| `auto` | Both tiers when a matching merge has `evaluate`. Otherwise Tier 1. |

Pass `current-sha` from the trusted clone result and `target-branch` from the
configured Component branch. In `auto` mode, pass the build repository URL as
`source-url`. The shared Pipeline supplies it from `git-url`. If
`mirror-source` is set, the Task queries that repository exclusively.
`label-name` defaults to `evaluate`.

| Build repository | `mirror-source` | Label lookup |
|---|---|---|
| GitHub.com | Empty | Build repository on GitHub |
| GitLab | Empty | Build repository on GitLab |
| GitLab mirror | Upstream GitHub.com repository URL | Upstream repository on GitHub |
| GitHub mirror | Upstream GitLab repository URL | Upstream repository on GitLab |

The Task accepts HTTPS repository URLs and Git SSH clone URLs. Mirrors between
repositories on the same provider also work. Configure the sync to preserve
commit SHAs and use the same target branch on both sides.

For GitLab lookups, set `gitlab-server-url` to the selected GitLab server. The
server defaults to `https://gitlab.cee.redhat.com`. This setting also scopes
where the Task sends the read-API token from `git-token-secret-name` and
`git-token-secret-key`. Public GitHub.com repositories work anonymously.
For authenticated GitHub lookups, pass a pull request read token via
`github-token-secret-name` and `github-token-secret-key`, which default to
`github-pr-read-token` and `token`.

Callers that omit both repository URLs continue to use the previous
`source-provider`, `gitlab-project-path`, and `github-repository` settings.
Only in this legacy mode can a GitLab lookup fall back to a configured GitHub
repository. It does so after three attempts find no matching merge. An
unlabeled match or an API failure never triggers fallback.

The Task matches only merged changes for the exact build SHA and target branch.
GitLab supports merge, squash and fast-forward commit identities, with a short
retry while a push webhook can precede the MR state update. A GitHub PR must
target the configured repository. A lookup with no matching change selects
Tier 1. API and TLS errors, invalid responses, and ambiguous matches fail the
Task.

Results are `tiers` (`1` or `1,2`) and `should-evaluate` (`true` when Tier 2 was
selected). The pipeline passes the resolved tiers into the evaluator and records
them in signed results. The label requests execution; managed qualification
policy still decides which evidence and outcomes are required for release.

Apply the label before merging the final relevant MR or PR. The evaluation covers the
entire affected plugin at that merged revision, including earlier merged changes.
An unrelated plugin's path does not start this Component. For later evaluation
without a new relevant merge, use an explicit `tiers=1,2` build for the selected
Component and immutable revision. Rechecking ITS evidence alone does not run
missing trials.

For a durable rollout, set `label-task-bundle` to the new digest-qualified
`check-pr-label` bundle in both PipelineRuns. Keep your existing Pipeline
bundle, selector input names, and `evaluate` label.
[Bundle rollout](../../docs/build-and-update.md#4-roll-out-and-verify-a-build)

## Test locally

From the catalog root, use yq v4 and Python 3.11 or later. The tests run the
Task script with simulated API responses and require no credentials.

```sh
(
  set -eu
  script=$(mktemp)
  trap 'rm -f "$script"' EXIT
  yq -r '.spec.steps[0].script' task/check-pr-label/check-pr-label.yaml > "$script"
  CHECK_PR_LABEL_SCRIPT="$script" python3 -m unittest discover -s task/check-pr-label/tests -p test_check_pr_label.py
)
```
