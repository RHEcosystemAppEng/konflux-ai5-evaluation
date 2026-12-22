# check-pr-label

Check a pull or merge request for a label, or select evaluation tiers for a plugin build.

| Mode | Inputs | Results |
|---|---|---|
| [Generic](#generic-label-check) | `git-url`, `target-label` and a request number or Git revision | `has-label` |
| [Plugin](#plugin-evaluation-tiers) | `tiers` set to `1` or `1,2`, or `auto` with `current-sha`, `target-branch` and repository settings | `tiers`, `should-evaluate` |

Setting either `git-url` or `target-label` selects generic mode, which requires
both. Leave both empty for plugin mode. The [plugin Pipeline](../../pipelines/plugin-component-build/plugin-component-build.yaml)
maps its `git-url` to the Task's `source-url`.

The Task logs the selected mode before validation and includes it in errors.
If a generic check starts in plugin mode, verify that the Pipeline passes
nonempty values for both `git-url` and `target-label`.

Both modes verify TLS. For an internal CA, put the PEM chain in `ca-bundle.crt`
in the namespace's `trusted-ca` ConfigMap or set `ca-bundle-configmap` to
another ConfigMap with that key.

## Generic label check

Use this mode to gate a downstream Task on a GitHub, GitHub Enterprise or
GitLab label. The [example](#usage) checks for `evaluate` on a merged request.

### Parameters

| name | description | default value | required |
|---|---|---|---|
| git-url | HTTPS repository URL on GitHub or GitLab | | true |
| git-revision | Commit SHA used when no PR/MR number is available | `""` | For commit lookup |
| pr-number | Repository-scoped GitHub PR number or GitLab MR IID | `""` | false |
| target-label | Label to look for | | true |
| pr-status-is | Filter commit lookups by `open`, `merged` or `closed`. Leave empty for any status. | `""` | false |
| git-token-secret-name | Secret containing the Git API token | `check-pr-label-default` | false |
| git-token-secret-key | Key containing the token in that Secret | `password` | false |

### Results

| name | description |
|---|---|
| has-label | `true` if the selected request has the label, `false` if it lacks the label. |

The Task checks `pr-number` first, then `CONTEXT_PR_NUMBER`. A direct lookup
ignores `pr-status-is`. If it fails, the Task stops without trying a commit lookup.

When neither number is set, the Task reads all pages of requests associated
with `git-revision` and applies `pr-status-is` before selection. If several
requests qualify, it logs a warning and checks only the newest by `created_at`.

If no request qualifies, credentials are missing or the API response is
unusable, the Task fails without writing `has-label`.

### Secrets

Generic mode requires a token in the Task's namespace. The default
`check-pr-label-default` selects `git-secret`, key `password`. The repository
hostname must contain `github` or `gitlab`. The Task sends the token in GitHub's `Authorization` header
or GitLab's `PRIVATE-TOKEN` header.

### Usage

Set `bundle` to the [verified bundle reference](../../docs/build-and-update.md#3-publish-one-reviewed-task-and-verify-its-digest)
including its digest.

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

## Plugin evaluation tiers

| `tiers` | Behavior |
|---|---|
| `1` | Tier 1 with no API lookup |
| `1,2` | Both tiers with no API lookup |
| `auto` | Both tiers when a matching merge has the configured label. Otherwise Tier 1. |

For `auto`, pass the clone result as `current-sha`, the configured Component
branch as `target-branch` and the build repository URL as `source-url`.
If `mirror-source` is set, the Task queries that repository exclusively.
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
`git-token-secret-key`. The default GitLab Secret is `agentic-plugins-gitlab-sa`,
key `password`.

Public GitHub.com repositories work anonymously.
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
Tier 1. Malformed responses, ambiguous matches and TLS errors fail the Task.

In `auto` mode, one API error counts as no match. If the first GitHub page
returns HTTP 422 with `No commit found for SHA: <current-sha>` for the exact
build SHA, the Task selects Tier 1. For a mirror, check whether the upstream
repository has received that commit. Other API errors fail the Task.

The Task writes `tiers` (`1` or `1,2`) and `should-evaluate` (`true` when Tier 2
is selected). Apply the label before merging. To run both tiers later for the
same revision, set `tiers` to `1,2`.

When [rolling out a new bundle](../../docs/build-and-update.md#4-roll-out-and-verify-a-build),
update `label-task-bundle` in both the PR and push PipelineRuns.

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
