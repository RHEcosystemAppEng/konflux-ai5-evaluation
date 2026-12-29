import contextlib
import io
import json
import os
from pathlib import Path
import runpy
import ssl
import tempfile
import unittest
from unittest.mock import patch
import urllib.error


SCRIPT = Path(os.environ["CHECK_PR_LABEL_SCRIPT"])


def response(data, link="", **headers):
    body = data if isinstance(data, str) else json.dumps(data)
    page = io.BytesIO(body.encode())
    page.headers = {"Link": link, **headers}
    return page


class LabelCheckTests(unittest.TestCase):
    def run_case(self, fixture, *, host="gitlab.example.com", status="merged",
                 label="evaluate", token="fixture-token", error=None,
                 pr_number="", context_pr_number=None, pages=None, revision="deadbeef",
                 expect_failure=False, expected_error=None, warning=None):
        if isinstance(error, urllib.error.HTTPError):
            self.addCleanup(error.close)

        with tempfile.TemporaryDirectory() as temp:
            result = Path(temp) / "result"
            env = {"GIT_URL": f"https://{host}/group/sub/repo.git" if host else "", "REVISION": revision,
                   "TARGET_LABEL": label, "PR_STATUS": status, "GIT_TOKEN": token,
                   "PR_NUMBER": pr_number, "RESULT_PATH": str(result)}
            with patch.dict(os.environ, env), patch("urllib.request.urlopen") as lookup:
                if context_pr_number is None:
                    os.environ.pop("CONTEXT_PR_NUMBER", None)
                else:
                    os.environ["CONTEXT_PR_NUMBER"] = context_pr_number
                lookup.return_value = response(fixture)
                lookup.side_effect = ([page if isinstance(page, Exception) else response(*page)
                                       for page in pages] if pages is not None else error)
                stderr = io.StringIO()
                with contextlib.redirect_stdout(io.StringIO()) as stdout, contextlib.redirect_stderr(stderr):
                    if expect_failure:
                        with self.assertRaises(SystemExit) as failure:
                            runpy.run_path(str(SCRIPT), run_name="__main__")
                        self.assertTrue(str(failure.exception.code).startswith("ERROR: [generic mode]"))
                        if expected_error is not None:
                            self.assertIn(expected_error, str(failure.exception.code))
                        self.assertFalse(result.exists(), "A failed check must not write has-label")
                    else:
                        runpy.run_path(str(SCRIPT), run_name="__main__")
                self.assertTrue(stdout.getvalue().startswith("Running check-pr-label in generic mode"))
                if warning is None:
                    self.assertNotIn("WARNING: Found ", stderr.getvalue())
                else:
                    self.assertIn(warning, stderr.getvalue())
                return result.read_text() if result.exists() else None, lookup

    def test_incomplete_generic_inputs_fail_before_lookup(self):
        for missing in ({"host": ""}, {"label": ""}):
            _, lookup = self.run_case(None, **missing, expect_failure=True,
                                      expected_error="both git-url and target-label")
            lookup.assert_not_called()
        _, lookup = self.run_case(None, revision="", expect_failure=True,
                                  expected_error="pr-number or git-revision")
        lookup.assert_not_called()

    def test_generic_default_token_and_tls(self):
        with patch.dict(os.environ, GIT_TOKEN_SECRET_NAME="check-pr-label-default",
                        DEFAULT_GIT_TOKEN="generic", DEFAULT_GITLAB_TOKEN="plugin", TIERS="1"):
            result, lookup = self.run_case({"labels": ["evaluate"]}, pr_number="7")
        self.assertEqual(result, "true")
        self.assertEqual(lookup.call_args.args[0].get_header("Private-token"), "generic")
        self.assertEqual(lookup.call_args.kwargs["context"].verify_mode, ssl.CERT_REQUIRED)

    def test_gitlab_legacy_gate(self):
        cases = [
            ("merged matching", [{"state": "merged", "labels": ["evaluate"]}], "true"),
            ("later merged matching", [{"iid": 16, "created_at": "2026-11-14T10:00:00Z", "state": "opened", "labels": ["other"]},
                                       {"iid": 17, "created_at": "2026-11-15T10:00:00Z", "state": "merged", "labels": ["evaluate"]}], "true"),
            ("open matching", [{"state": "opened", "labels": ["evaluate"]}], None),
            ("closed matching", [{"state": "closed", "labels": ["evaluate"]}], None),
            ("merged wrong label", [{"state": "merged", "labels": ["other"]}], "false"),
            ("separate matching fields", [{"iid": 16, "created_at": "2026-11-14T10:00:00Z", "state": "opened", "labels": ["evaluate"]},
                                          {"iid": 17, "created_at": "2026-11-15T10:00:00Z", "state": "merged", "labels": []}], "false"),
        ]
        for name, fixture, expected in cases:
            with self.subTest(name=name):
                result, lookup = self.run_case(fixture, expect_failure=expected is None,
                    expected_error="No associated PR/MR matches the requested status: merged")
                self.assertEqual(result, expected)
                self.assertEqual(lookup.call_args.args[0].full_url,
                                 "https://gitlab.example.com/api/v4/projects/group%2Fsub%2Frepo/repository/commits/deadbeef/merge_requests")
                self.assertEqual(lookup.call_args.args[0].get_header("Private-token"), "fixture-token")

    def test_gitlab_optional_status_and_label(self):
        for status in ("", "open"):
            with self.subTest(status=status):
                result, _ = self.run_case([{"state": "opened", "labels": ["mcpchecker"]}], status=status, label="mcpchecker")
                self.assertEqual(result, "true")
        result, _ = self.run_case([{"state": "closed", "labels": ["evaluate"]}], status="closed")
        self.assertEqual(result, "true")

    def test_github_and_enterprise(self):
        cases = [
            ("github.com", "merged", "closed", "2026-11-09", "true"),
            ("github.com", "open", "open", None, "true"),
            ("github.com", "merged", "open", None, None),
            ("github.com", "closed", "closed", "2026-11-09", None),
            ("github.com", "closed", "closed", None, "true"),
            ("github.example.com", "merged", "closed", "2026-11-09", "true"),
        ]
        for host, status, state, merged, expected in cases:
            with self.subTest(host=host, status=status, state=state, merged=merged):
                result, lookup = self.run_case([{"state": state, "merged_at": merged,
                                                "labels": [{"name": "evaluate"}]}], host=host, status=status,
                    expect_failure=expected is None,
                    expected_error=f"No associated PR/MR matches the requested status: {status}")
                self.assertEqual(result, expected)
                api = "https://api.github.com" if host == "github.com" else "https://github.example.com/api/v3"
                self.assertEqual(lookup.call_args.args[0].full_url,
                                 api + "/repos/group/sub/repo/commits/deadbeef/pulls")
                self.assertEqual(lookup.call_args.args[0].get_header("Authorization"), "token fixture-token")

    def test_missing_token_fails_without_api(self):
        for host in ("github.com", "gitlab.example.com"):
            with self.subTest(host=host):
                _, lookup = self.run_case([], host=host, token="", expect_failure=True)
                lookup.assert_not_called()

    def test_lookup_failures_fail_without_result(self):
        errors = [urllib.error.URLError("fixture connection refused"),
                  TimeoutError("fixture timeout")]
        errors += [urllib.error.HTTPError("https://example.com", code, "fixture error", {}, None)
                   for code in (401, 403, 404, 500, 503)]
        for host in ("github.com", "gitlab.example.com"):
            for error in errors:
                with self.subTest(host=host, error=type(error).__name__):
                    self.run_case([], host=host, error=error, expect_failure=True)
            self.run_case("not-json", host=host, expect_failure=True)

    def test_invalid_configuration_fails(self):
        for options in ({"status": "invalid"}, {"host": "unsupported.example.com"}):
            with self.subTest(options=options):
                self.run_case([], expect_failure=True, **options)

    def test_direct_github_pr_lookup(self):
        for host in ("github.com", "github.example.com"):
            with self.subTest(host=host):
                result, lookup = self.run_case(
                    {"state": "closed", "merged_at": "2026-11-09", "labels": [{"name": "evaluate"}]},
                    host=host, pr_number="17")
                self.assertEqual(result, "true")
                lookup.assert_called_once()
                api = "https://api.github.com" if host == "github.com" else "https://github.example.com/api/v3"
                self.assertEqual(lookup.call_args.args[0].full_url, api + "/repos/group/sub/repo/pulls/17")

    def test_direct_gitlab_mr_lookup(self):
        result, lookup = self.run_case(
            {"iid": 17, "id": 987654, "state": "merged", "labels": ["evaluate"]}, pr_number="17")
        self.assertEqual(result, "true")
        lookup.assert_called_once()
        self.assertEqual(lookup.call_args.args[0].full_url,
                         "https://gitlab.example.com/api/v4/projects/group%2Fsub%2Frepo/merge_requests/17")

    def test_explicit_pr_overrides_context(self):
        for host, path in [("github.com", "/pulls/17"), ("gitlab.example.com", "/merge_requests/17")]:
            with self.subTest(host=host):
                fixture = {"state": "merged", "labels": ["evaluate"]} if "gitlab" in host else {
                    "state": "closed", "merged_at": "2026-11-09", "labels": [{"name": "evaluate"}]}
                _, lookup = self.run_case(fixture, host=host, pr_number="17", context_pr_number="99")
                lookup.assert_called_once()
                self.assertTrue(lookup.call_args.args[0].full_url.endswith(path))

    def test_context_pr_number_used(self):
        for host, path in [("github.com", "/pulls/99"), ("gitlab.example.com", "/merge_requests/99")]:
            with self.subTest(host=host):
                fixture = {"state": "merged", "labels": ["evaluate"]} if "gitlab" in host else {
                    "state": "closed", "merged_at": "2026-11-09", "labels": [{"name": "evaluate"}]}
                value, lookup = self.run_case(fixture, host=host, status="open", context_pr_number="99")
                self.assertEqual(value, "true")
                lookup.assert_called_once()
                self.assertTrue(lookup.call_args.args[0].full_url.endswith(path))

    def test_no_pr_number_uses_commit_lookup(self):
        for host, path in [("github.com", "/commits/deadbeef/pulls"),
                           ("gitlab.example.com", "/repository/commits/deadbeef/merge_requests")]:
            for context in (None, ""):
                with self.subTest(host=host, context=context):
                    fixture = {"state": "merged", "labels": []} if "gitlab" in host else {
                        "state": "closed", "merged_at": "2026-11-09", "labels": []}
                    result, lookup = self.run_case([fixture], host=host, context_pr_number=context)
                    self.assertEqual(result, "false")
                    lookup.assert_called_once()
                    self.assertTrue(lookup.call_args.args[0].full_url.endswith(path))

    def test_direct_lookup_ignores_status(self):
        cases = [
            ("open", "", ["evaluate"], "true"),
            ("open", "open", ["evaluate"], "true"),
            ("open", "merged", ["evaluate"], "true"),
            ("merged", "merged", ["evaluate"], "true"),
            ("merged", "closed", ["evaluate"], "true"),
            ("closed", "closed", ["evaluate"], "true"),
            ("merged", "merged", ["other"], "false"),
            ("merged", "merged", [], "false"),
            ("open", "merged", [], "false"),
        ]
        for host in ("github.com", "gitlab.example.com"):
            for state, status, labels, expected in cases:
                with self.subTest(host=host, state=state, status=status, labels=labels):
                    if "github" in host:
                        fixture = {"state": "closed" if state == "merged" else state,
                                   "merged_at": "2026-11-09" if state == "merged" else None,
                                   "labels": [{"name": label} for label in labels]}
                    else:
                        fixture = {"state": "opened" if state == "open" else state, "labels": labels}
                    result, lookup = self.run_case(fixture, host=host, status=status, pr_number="17")
                    self.assertEqual(result, expected)
                    lookup.assert_called_once()

    def test_direct_lookup_requires_only_label_data(self):
        for host in ("github.com", "gitlab.example.com"):
            with self.subTest(host=host):
                labels = [{"name": "evaluate"}] if "github" in host else ["evaluate"]
                result, _ = self.run_case({"labels": labels}, host=host, status="unused", pr_number="17")
                self.assertEqual(result, "true")

    def test_direct_failure_does_not_fall_back(self):
        errors = [urllib.error.URLError("fixture connection refused"),
                  urllib.error.HTTPError("https://example.com", 404, "fixture not found", {}, None),
                  TimeoutError("fixture timeout")]
        failures = [(None, error) for error in errors] + [("not-json", None), ("", None)]
        for host, path in [("github.com", "/pulls/17"), ("gitlab.example.com", "/merge_requests/17")]:
            for source in ("explicit", "context"):
                for fixture, error in failures:
                    with self.subTest(host=host, source=source, error=error, fixture=fixture):
                        options = {"pr_number": "17"} if source == "explicit" else {"context_pr_number": "17"}
                        _, lookup = self.run_case(fixture, host=host, error=error, expect_failure=True, **options)
                        lookup.assert_called_once()
                        self.assertTrue(lookup.call_args.args[0].full_url.endswith(path))

    def test_no_associated_pr_fails(self):
        for host in ("github.com", "gitlab.example.com"):
            with self.subTest(host=host):
                _, lookup = self.run_case([], host=host, expect_failure=True)
                lookup.assert_called_once()

    def test_invalid_response_fails(self):
        for host in ("github.com", "gitlab.example.com"):
            merged = {"state": "closed", "merged_at": "2026-11-09"} if "github" in host else {"state": "merged"}
            invalid_items = [{}, merged]
            invalid_items += [dict(merged, labels=labels) for labels in (None, "evaluate", [None])]
            invalid_status_items = [{"labels": []}, {"state": "invalid", "labels": []}]
            if "github" in host:
                invalid_status_items += [{"state": "invalid", "merged_at": "2026-11-09", "labels": []},
                                  {"state": "closed", "merged_at": False, "labels": [{"name": "evaluate"}]},
                                  {"state": "closed", "merged_at": "", "labels": []}]
            for item in invalid_items:
                for number, fixture in (("17", item), ("", [item])):
                    with self.subTest(host=host, fixture=fixture, pr_number=number):
                        self.run_case(fixture, host=host, pr_number=number, expect_failure=True)
            for item in invalid_status_items:
                with self.subTest(host=host, fixture=item):
                    self.run_case([item], host=host, expect_failure=True)
            for number, fixture in (("17", []), ("17", None), ("", {}), ("", [None])):
                with self.subTest(host=host, fixture=fixture, pr_number=number):
                    self.run_case(fixture, host=host, pr_number=number, expect_failure=True)

    def test_status_filter_before_latest_pr_and_label(self):
        for host in ("github.com", "gitlab.example.com"):
            for status, newest_matches_label, newest_is_merged, expected in (
                    ("", False, True, "false"), ("merged", False, True, "false"),
                    ("merged", True, False, "true"), ("", True, False, "true"),
                    ("merged", True, True, "true"), ("open", True, False, "true"),
                    ("open", True, True, None), ("closed", True, False, None)):
                older = {"created_at": "2026-11-14T10:00:00Z", "updated_at": "2026-11-16T10:00:00Z"}
                newer = {"created_at": "2026-11-15T10:00:00Z", "updated_at": "2026-11-15T10:00:00Z"}
                if "github" in host:
                    older.update(number=16, state="closed", merged_at="2026-11-14", labels=[{"name": "evaluate"}])
                    newer.update(number=17, state="closed" if newest_is_merged else "open",
                                 merged_at="2026-11-15" if newest_is_merged else None,
                                 labels=[{"name": "evaluate"}] if newest_matches_label else [])
                else:
                    older.update(iid=16, state="merged", labels=["evaluate"])
                    newer.update(iid=17, state="merged" if newest_is_merged else "opened",
                                 labels=["evaluate"] if newest_matches_label else [])
                for fixtures in ([older, newer], [newer, older]):
                    with self.subTest(host=host, status=status, fixtures=fixtures):
                        value, lookup = self.run_case(fixtures, host=host, status=status,
                            expect_failure=expected is None,
                            expected_error=f"No associated PR/MR matches the requested status: {status}",
                            warning=("Found 2 PRs/MRs without a PR number; checking only the latest PR/MR 17"
                                     if not status or (newest_is_merged and status == "merged") else None))
                        self.assertEqual(value, expected)
                        lookup.assert_called_once()

    def test_closed_status_excludes_newer_merged_request(self):
        for host in ("github.com", "gitlab.example.com"):
            older = {"created_at": "2026-11-14T10:00:00Z", "state": "closed"}
            newer = {"created_at": "2026-11-15T10:00:00Z"}
            if "github" in host:
                older.update(number=16, merged_at=None, labels=[{"name": "evaluate"}])
                newer.update(number=17, state="closed", merged_at="2026-11-15", labels=[])
            else:
                older.update(iid=16, labels=["evaluate"])
                newer.update(iid=17, state="merged", labels=[])
            with self.subTest(host=host):
                value, _ = self.run_case([older, newer], host=host, status="closed")
                self.assertEqual(value, "true")

    def test_invalid_creation_date_fails_when_selection_is_ambiguous(self):
        for host in ("github.com", "gitlab.example.com"):
            if "github" in host:
                merged = {"state": "closed", "merged_at": "2026-11-09", "labels": []}
                number_key = "number"
            else:
                merged = {"state": "merged", "labels": []}
                number_key = "iid"
            older = {**merged, number_key: 16, "created_at": "2026-11-14T10:00:00Z"}
            for bad, error in (({}, "'created_at'"), ({"created_at": "not-a-date"}, "Invalid isoformat string")):
                with self.subTest(host=host, bad=bad):
                    newer = {**merged, number_key: 17, **bad}
                    self.run_case([older, newer], host=host, expect_failure=True, expected_error=error)

    def test_invalid_labels_on_unselected_request_are_ignored(self):
        for host in ("github.com", "gitlab.example.com"):
            older = {"created_at": "2026-11-14T10:00:00Z", "labels": None}
            newer = {"created_at": "2026-11-15T10:00:00Z"}
            if "github" in host:
                older.update(number=16, state="open", merged_at=None)
                newer.update(number=17, state="closed", merged_at="2026-11-15", labels=[{"name": "evaluate"}])
            else:
                older.update(iid=16, state="opened")
                newer.update(iid=17, state="merged", labels=["evaluate"])
            for status in ("", "merged"):
                with self.subTest(host=host, status=status):
                    value, _ = self.run_case([older, newer], host=host, status=status,
                        warning="checking only the latest PR/MR 17" if not status else None)
                    self.assertEqual(value, "true")

    def test_pagination_selects_latest_pr(self):
        for host in ("github.com", "gitlab.example.com"):
            if "github" in host:
                url = "https://api.github.com/repos/group/sub/repo/commits/deadbeef/pulls"
                older = {"number": 16, "state": "closed", "merged_at": "2026-11-14", "labels": [{"name": "evaluate"}]}
                newer = {"number": 17, "state": "closed", "merged_at": "2026-11-15", "labels": []}
            else:
                url = "https://gitlab.example.com/api/v4/projects/group%2Fsub%2Frepo/repository/commits/deadbeef/merge_requests"
                older = {"iid": 16, "state": "merged", "labels": ["evaluate"]}
                newer = {"iid": 17, "state": "merged", "labels": []}
            older["created_at"] = "2026-11-14T10:00:00Z"
            newer["created_at"] = "2026-11-15T10:00:00Z"
            with self.subTest(host=host):
                value, lookup = self.run_case(None, host=host,
                    pages=[([older], f'<{url}?page=2>; rel="next"'), ([newer], "")],
                    warning="Found 2 PRs/MRs without a PR number; checking only the latest PR/MR 17")
                self.assertEqual(value, "false")
                self.assertEqual(lookup.call_count, 2)
                self.assertEqual(lookup.call_args.args[0].full_url, url + "?page=2")
                unmatched = dict(newer, state="open" if "github" in host else "opened")
                if "github" in host:
                    unmatched["merged_at"] = None
                value, lookup = self.run_case(None, host=host,
                    pages=[([older], f'<{url}?page=2>; rel="next"'), ([unmatched], "")])
                self.assertEqual(value, "true")
                self.assertEqual(lookup.call_count, 2)
                self.run_case(None, host=host,
                    pages=[([older], f'<{url}?page=2>; rel="next"'), TimeoutError("fixture timeout")],
                    expect_failure=True)

    def test_pagination_rejects_another_host(self):
        _, lookup = self.run_case(None, pages=[([], '<https://other.example.com/page2>; rel="next"')],
                                  expect_failure=True)
        lookup.assert_called_once()


class PluginTierTests(unittest.TestCase):
    sha = "e" * 40
    github = "https://github.com/org/plugin.git"
    gitlab = "https://gitlab.example.com/team/sub/plugin.git"
    pr = {"state": "closed", "merged_at": "2026-12-10", "merge_commit_sha": sha,
          "base": {"repo": {"full_name": "org/plugin"}, "ref": "main"},
          "number": 42, "labels": [{"name": "evaluate"}]}
    mr = {"state": "merged", "target_branch": "main", "merge_commit_sha": sha,
          "iid": 42, "labels": ["evaluate"]}

    def check(self, expected, *pages, error_hints=(), **overrides):
        with tempfile.TemporaryDirectory() as temp:
            tiers, evaluate = Path(temp) / "tiers", Path(temp) / "evaluate"
            env = dict(GIT_URL="", TARGET_LABEL="", TIERS="auto", CURRENT_SHA=self.sha,
                       TARGET_BRANCH="main", LABEL_NAME="evaluate", SOURCE_URL=self.github,
                       MIRROR_SOURCE="", SOURCE_PROVIDER="gitlab", GITHUB_UPSTREAM_REPOSITORY="",
                       GITLAB_SERVER_URL="https://gitlab.example.com", GITLAB_PROJECT_PATH="team%2Fplugin",
                       GIT_TOKEN_SECRET_NAME="check-pr-label-default", DEFAULT_GIT_TOKEN="generic",
                       DEFAULT_GITLAB_TOKEN="gitlab", GITHUB_PR_TOKEN="github",
                       TIERS_PATH=str(tiers), EVALUATE_PATH=str(evaluate))
            env.update(overrides)
            with patch.dict(os.environ, env, clear=True), patch("time.sleep"), \
                    patch("urllib.request.urlopen", side_effect=pages) as lookup, \
                    contextlib.redirect_stdout(io.StringIO()) as stdout:
                if expected is None:
                    with self.assertRaises(SystemExit) as failure:
                        runpy.run_path(str(SCRIPT), run_name="__main__")
                    self.assertTrue(str(failure.exception.code).startswith("ERROR: [plugin mode]"))
                    for hint in error_hints:
                        self.assertIn(hint, str(failure.exception.code))
                    self.assertFalse(tiers.exists() or evaluate.exists())
                else:
                    runpy.run_path(str(SCRIPT), run_name="__main__")
                    self.assertEqual(tiers.read_text(), expected)
                    self.assertEqual(evaluate.read_text(), str(expected == "1,2").lower())
            self.assertTrue(stdout.getvalue().startswith(f"Running check-pr-label in plugin mode (tiers={env['TIERS']!r})"))
            self.assertEqual(lookup.call_count, len(pages))
            return [call.args[0] for call in lookup.call_args_list]

    def test_explicit_modes_skip_lookup(self):
        for mode in ("1", "1,2"):
            self.check(mode, TIERS=mode, CURRENT_SHA="", SOURCE_URL="")
        self.check(None, TIERS="2", error_hints=("Set tiers to auto, 1 or 1,2",))
        self.check(None, CURRENT_SHA="123")
        self.check(None, TARGET_BRANCH="")

    def test_default_inputs_explain_both_interfaces(self):
        self.check(None, CURRENT_SHA="", TARGET_BRANCH="", SOURCE_URL="",
                   error_hints=("current-sha", "target-branch", "tiers=1,2", "generic mode", "git-url", "target-label"))

    def test_github_upstream_overrides_both_mirror_types(self):
        for source in (self.gitlab, "https://github.com/other/mirror"):
            req, = self.check("1,2", response([self.pr]), SOURCE_URL=source,
                              MIRROR_SOURCE="git@github.com:org/plugin.git")
            self.assertEqual(req.full_url, f"https://api.github.com/repos/org/plugin/commits/{self.sha}/pulls?per_page=100&page=1")
            self.assertEqual(req.get_header("Authorization"), "Bearer github")
            self.assertIsNone(req.get_header("Private-token"))
        req, = self.check("1", response([]), SOURCE_URL=self.gitlab, MIRROR_SOURCE=self.github,
                          GITHUB_PR_TOKEN="", GIT_TOKEN="other")
        self.assertIsNone(req.get_header("Authorization"))

    def test_gitlab_upstream_overrides_both_mirror_types(self):
        for source in (self.github, "https://gitlab.example.com/other/mirror"):
            for mirror in (self.gitlab, "ssh://git@gitlab.example.com/team/sub/plugin.git"):
                req, = self.check("1,2", response([self.mr]), SOURCE_URL=source, MIRROR_SOURCE=mirror)
                self.assertEqual(req.full_url, "https://gitlab.example.com/api/v4/projects/team%2Fsub%2Fplugin"
                                 f"/repository/commits/{self.sha}/merge_requests?per_page=100&page=1")
                self.assertEqual(req.get_header("Private-token"), "gitlab")
                self.assertIsNone(req.get_header("Authorization"))
        req, = self.check("1", response([dict(self.mr, labels=[])]), MIRROR_SOURCE=self.gitlab,
                          GIT_TOKEN_SECRET_NAME="custom", GIT_TOKEN="custom-token")
        self.assertEqual(req.get_header("Private-token"), "custom-token")

    def test_gitlab_server_with_path_prefix(self):
        server = "https://gitlab.example.com/forge"
        req, = self.check("1,2", response([self.mr]), GITLAB_SERVER_URL=server,
                          MIRROR_SOURCE=server + "/group/repo.git")
        self.assertIn("/forge/api/v4/projects/group%2Frepo/", req.full_url)
        self.check(None, GITLAB_SERVER_URL=server, MIRROR_SOURCE=self.gitlab)

    def test_exact_github_match_and_custom_label(self):
        for other in (dict(self.pr, state="open"), dict(self.pr, merged_at=None),
                      dict(self.pr, merge_commit_sha="d" * 40),
                      dict(self.pr, base=dict(self.pr["base"], ref="dev")),
                      dict(self.pr, base={"repo": {"full_name": "other/plugin"}, "ref": "main"})):
            self.check("1", response([other]))
        self.check("1", response([self.pr]), LABEL_NAME="full")
        self.check("1,2", response([dict(self.pr, labels=[{"name": "full"}])]), LABEL_NAME="full")

    def test_gitlab_merge_squash_and_fast_forward(self):
        for identity in ({"merge_commit_sha": self.sha}, {"squash_commit_sha": self.sha},
                         {"sha": self.sha}, {"diff_refs": {"head_sha": self.sha}}):
            mr = {**self.mr, "merge_commit_sha": None, **identity}
            self.check("1,2", response([mr]), SOURCE_URL=self.gitlab)
        wrong = [dict(self.mr, target_branch="other"), dict(self.mr, state="opened"),
                 dict(self.mr, merge_commit_sha="a" * 40, sha=self.sha)]
        self.check("1", *(response(wrong) for _ in range(3)), MIRROR_SOURCE=self.gitlab)
        self.check("1,2", response([]), response([self.mr]), SOURCE_URL=self.gitlab)

    def test_malformed_requests_fail_before_retry_or_tier_selection(self):
        for source, valid in ((self.github, self.pr), (self.gitlab, self.mr)):
            for invalid in ({}, {"state": "unknown"}, dict(valid, merge_commit_sha=None),
                            dict(valid, merge_commit_sha="invalid")):
                with self.subTest(source=source, row=invalid):
                    self.check(None, response([invalid]), SOURCE_URL=source)
            self.check(None, response([valid, {}]), SOURCE_URL=source)
        self.check(None, response([{"state": "closed"}]))
        self.check(None, response([dict(self.pr, base=dict(self.pr["base"], ref=""))]))
        self.check(None, response([dict(self.mr, target_branch=None)]), SOURCE_URL=self.gitlab)

    def test_valid_nonmatches_do_not_require_merge_fields(self):
        self.check("1", response([{"state": "open"}, {"state": "closed", "merged_at": None}]))
        self.check("1", *(response([{"state": "opened"}]) for _ in range(3)), SOURCE_URL=self.gitlab)

    def test_legacy_fallback_only_without_urls(self):
        calls = self.check("1,2", response([]), response([]), response([]), response([self.pr]),
                           SOURCE_URL="", GITHUB_UPSTREAM_REPOSITORY="org/plugin")
        self.assertIn("projects/team%2Fplugin/", calls[0].full_url)
        self.assertIn("api.github.com/repos/org/plugin/", calls[-1].full_url)
        self.check("1", response([dict(self.mr, labels=[])]), SOURCE_URL="", GITHUB_UPSTREAM_REPOSITORY="org/plugin")
        self.check("1,2", response([self.pr]), SOURCE_URL="", SOURCE_PROVIDER="github", GITHUB_UPSTREAM_REPOSITORY="org/plugin")

    def test_pagination_and_ambiguity(self):
        page2 = '<https://api.github.com/next>; rel="next"'
        self.check("1,2", response([], Link=page2), response([self.pr]))
        self.check(None, response([self.pr], Link=page2), response([self.pr]))
        self.check(None, response([], Link=page2), response([], Link=page2))
        self.check(None, response([], Link='<https://other.example/next>; rel="next"'))
        pages = self.check("1,2", response([], **{"X-Next-Page": "2"}), response([self.mr]), SOURCE_URL=self.gitlab)
        self.assertTrue(pages[-1].full_url.endswith("&page=2"))
        self.check(None, response([self.mr, self.mr]), SOURCE_URL=self.gitlab)
        self.check(None, *(response([], **{"X-Next-Page": str(i)}) for i in range(2, 12)), SOURCE_URL=self.gitlab)

    def test_invalid_mirrors_and_lookup_failures_never_fall_back(self):
        for mirror in ("https://other.example/team/plugin", "http://github.com/org/plugin",
                       "https://gitlab.example.com:8443/team/plugin", "https://github.com/org/.."):
            self.check(None, MIRROR_SOURCE=mirror)
        self.check(None, MIRROR_SOURCE=self.gitlab, DEFAULT_GITLAB_TOKEN="")
        self.check(None, TimeoutError(), MIRROR_SOURCE=self.gitlab)
        self.check(None, response([dict(self.pr, labels="evaluate")]))
        self.check(None, response([dict(self.pr, base={})]))

    def test_only_exact_missing_commit_on_first_github_page_is_a_nonmatch(self):
        missing = f"No commit found for SHA: {self.sha}"
        for message, expected in ((missing, "1"), ("No commit found for SHA: other", None), ("other error", None)):
            error = urllib.error.HTTPError(self.github, 422, "fixture", {}, response({"message": message}))
            self.check(expected, error, SOURCE_URL=self.gitlab, MIRROR_SOURCE=self.github)
        error = urllib.error.HTTPError(self.github, 422, "fixture", {}, response({"message": missing}))
        self.check(None, response([], Link='<https://api.github.com/next>; rel="next"'), error)


if __name__ == "__main__":
    unittest.main()
