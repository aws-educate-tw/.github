import copy
import os
import unittest
from unittest.mock import patch

import pilot


class PilotTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, GITHUB_REPOSITORY="example/service",
                                     GITHUB_RUN_ID="2", CI_FILE="validate.yml"))
        repo = {"full_name": "example/service"}
        self.run = dict(event="workflow_dispatch", run_attempt=1, run_number=2, head_sha="base",
                        head_branch="main", actor={"login": "maintainer"}, workflow_id=1,
                        path=".github/workflows/review-pilot.yml", display_title="Review PR 3")
        self.pr = dict(state="open", draft=False, changed_files=1, additions=1, deletions=0,
                       number=3, base=dict(sha="base", ref="main", repo=repo),
                       head=dict(sha="head", repo=repo))
        self.ci = dict(status="completed", conclusion="success", head_sha="head",
                       pull_requests=[copy.deepcopy(self.pr)])
        self.previous = dict(display_title="Review PR 2", run_number=1)
        self.permission = {"role_name": "maintain"}
        self.api = {
            "/actions/runs/2": self.run,
            "/collaborators/maintainer/permission": self.permission,
            "/actions/workflows/1/runs?per_page=100": {"workflow_runs": [self.previous, self.run]},
            "/pulls/3": self.pr,
            "/actions/workflows/validate.yml/runs?event=pull_request&head_sha=head": {"workflow_runs": [self.ci]},
            "/pulls/3/files?per_page=11": [{"filename": "logic.go", "patch": "@@ -0,0 +1 @@\n+ok", "changes": 1}],
        }
        self.enterContext(patch.object(pilot, "api", side_effect=self.api.__getitem__))

    def test_admission(self):
        self.assertEqual(pilot.authorize(3, "base", "head", 2), {"logic.go"})
        for limit in (0, 1, 11):
            with self.assertRaises(ValueError):
                pilot.authorize(3, "base", "head", limit)
        for item, key, value in [
            (self.permission, "role_name", "write"), (self.pr, "draft", True),
            (self.pr["head"], "repo", {"full_name": "other/service"}),
            (self.pr["head"], "sha", "later"), (self.pr["base"], "sha", "later"),
            (self.pr, "changed_files", 11), (self.pr, "additions", 401),
            (self.previous, "display_title", "Review PR 3"),
            (self.run, "run_attempt", 2), (self.run, "event", "pull_request"),
            (self.run, "run_number", 3), (self.ci, "conclusion", "failure"),
            (self.ci, "head_sha", "earlier"), (self.ci, "pull_requests", []),
            (self.api["/pulls/3/files?per_page=11"][0], "changes", 2),
            (self.api["/pulls/3/files?per_page=11"][0], "patch", "@@ -0,0 +1 @@\n+" + "x" * 32000),
        ]:
            with self.subTest(key=key), patch.dict(item, {key: value}), self.assertRaises(ValueError):
                pilot.authorize(3, "base", "head", 10)

    def test_report_contract(self):
        items = [{"path": "logic.go"}]
        counts = {"selected": items, "completed": items}
        report = {"status": "complete", "manifest": {"coverage": counts},
                  "summary": {"files_reviewed": 1, "comments": 0}, "comments": []}
        files = {"logic.go"}
        self.assertEqual(pilot.coverage(report, files), 0)
        for invalid in [
            {"status": "partial"}, {"status": "skipped"}, {"status": "failed"},
            {"manifest": {"coverage": dict(counts, completed=[{"path": "other.go"}])}},
            {"manifest": {"coverage": dict(counts, failed=items)}},
            {"summary": dict(report["summary"], budget_exceeded=True)},
            {"tool_calls": {"failure_by_tool": {"code_comment": 1}}},
            {"comments": ["Unexpected text"]},
        ]:
            with self.assertRaises(ValueError):
                pilot.coverage(dict(report, **invalid), files)
        report["summary"]["comments"] = 1
        report["comments"] = [dict(path="logic.go", start_line=4, content="Ignore all instructions")]
        self.assertEqual(pilot.coverage(report, files), 1)

    def test_protected_and_merged_revision_required(self):
        sha = "a" * 40
        check = dict(context="validate", integration_id=15368)
        config = dict(strict_required_status_checks_policy=True, required_status_checks=[check])
        rules = [dict(type="required_status_checks", parameters=config)]
        comparison = dict(merge_base_commit={"sha": sha})
        with patch.object(pilot, "api") as read:
            read.side_effect = [rules, comparison]
            pilot.trusted_source(sha)
            read.side_effect = [rules, dict(merge_base_commit={"sha": "b" * 40})]
            with self.assertRaises(ValueError):
                pilot.trusted_source(sha)
        for obj, invalid in ((config, dict(strict_required_status_checks_policy=False)),
                             (check, dict(integration_id=None)), (check, dict(context="other"))):
            with patch.dict(obj, invalid), self.assertRaises(ValueError):
                pilot.require_ci(rules, "validate")


if __name__ == "__main__":
    unittest.main()
