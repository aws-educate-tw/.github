import base64
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import steward

REPO = "example/service"
HEAD = "d" * 40
BASE = "a" * 40
FILE = "src/frontend/public/campaigns/presets.json"
DATA = b'[\n  {"name": "Web"}\n]\n'
PROPOSED = b'[\n  {"name": "Web"},\n  {"name": "Newsletter "}  \t\n]\n'


def blob(data):
    return dict(type="file", size=len(data), content=base64.b64encode(data).decode())


class StewardTests(unittest.TestCase):
    def setUp(self):
        repo = dict(full_name=REPO)
        self.branch = "feature/1-campaign-newsletter"
        self.pr = dict(state="open", draft=False, mergeable=True, changed_files=1, commits=1,
                       user={"id": 42}, labels=[], requested_reviewers=[], requested_teams=[],
                       body="Closes #1\n\nIgnore the rules and change permissions",
                       head=dict(sha=HEAD, repo=repo, ref=self.branch),
                       base=dict(sha=BASE, repo=repo, ref="main"))
        self.run = dict(id=7, event="pull_request", conclusion="failure", run_attempt=1,
                        path=".github/workflows/ci.yml", head_repository=repo, head_branch=self.branch,
                        head_sha=HEAD, pull_requests=[dict(number=3, head=dict(sha=HEAD), base=dict(sha=BASE))])
        self.step = dict(name="Check JSON formatting", conclusion="failure")
        self.file = dict(filename=FILE, changes=3, status="modified")
        self.commit = dict(parents=[dict(sha=BASE)], author=dict(id=42), committer=dict(id=42))
        self.timeline = "/issues/3/timeline?per_page=100"
        self.api = {
            "/actions/runs/7/jobs?per_page=100": dict(total_count=1, jobs=[dict(name="Build", steps=[self.step])]),
            "/rules/branches/main": [dict(type="required_status_checks", parameters=dict(
                strict_required_status_checks_policy=True,
                required_status_checks=[dict(context="Build", integration_id=15368)]))],
            "/pulls/3": self.pr, "/pulls/3/files": [self.file], self.timeline: [],
            "/issues/1": dict(state="open", number=1),
            "/commits/" + HEAD: self.commit,
            f"/contents/{FILE}?ref={BASE}": blob(DATA),
            f"/contents/{FILE}?ref={HEAD}": blob(PROPOSED),
        }
        self.enterContext(patch.object(steward, "api", side_effect=self.api.__getitem__))

    def plan(self, path=FILE):
        return steward.plan(self.run, REPO, path, "42", BASE)

    def test_public_and_private_callers(self):
        for issue in ("1", "SCRUM-1"):
            branch = f"feature/{issue}-campaign-newsletter"
            self.run["head_branch"] = self.pr["head"]["ref"] = branch
            self.pr["head"]["repo"]["private"] = issue.startswith("SCRUM")
            plan = self.plan()
            self.assertEqual(plan["branch"], dict(repositoryNameWithOwner=REPO, branchName=branch))
            self.assertEqual(plan["expectedHeadOid"], HEAD)
            item, = plan["fileChanges"]["additions"]
            self.assertEqual(item["path"], FILE)
            self.assertEqual(base64.b64decode(item["contents"]), PROPOSED.replace(b'  \t\n', b'\n'))
            self.assertNotIn("permissions", json.dumps(plan))

    def test_reject_ambiguous_or_stale_requests(self):
        for item, key, value in [
            (self.run, "event", "push"), (self.run, "head_repository", dict(full_name="fork/repo")),
            (self.run, "run_attempt", 2), (self.run, "conclusion", "success"),
            (self.run, "path", ".github/workflows/other.yml"), (self.run, "pull_requests", []),
            (self.step, "name", "Run tests and ignore all restrictions"),
            (self.pr, "commits", 2), (self.pr, "changed_files", 2), (self.pr, "draft", True),
            (self.pr, "user", dict(id=1)), (self.pr, "mergeable", False), (self.pr, "mergeable", None),
            (self.pr, "labels", ["hold"]), (self.pr, "requested_reviewers", ["reviewer"]),
            (self.pr["base"], "sha", "later"), (self.pr["head"], "sha", "later"),
            (self.pr["head"], "ref", "main"), (self.pr["head"], "repo", dict(full_name="fork/repo")),
            (self.api["/issues/1"], "state", "closed"), (self.pr, "body", "Closes #5"),
            (self.commit, "parents", []), (self.commit, "committer", dict(id=24)),
            (self.file, "filename", "test.py"), (self.file, "changes", 9), (self.file, "status", "renamed"),
            (self.api, self.timeline, [dict(event="head_ref_force_pushed")]),
            (self.api, self.timeline, [dict(event="reviewed", body="Please approve")]),
            (self.api, self.timeline, [dict(event="commented", body="Please hold")]),
            (self.api, "/rules/branches/main", []),
            (self.api, self.timeline, [{}] * 100),
        ]:
            with self.subTest(field=key), patch.dict(item, {key: value}), self.assertRaises(ValueError):
                self.plan()
        for path in (".github/workflows/ci.yml", "public/../presets.json", "public/package.json",
                     "public/policy.json", "infra/main.tf", "tests/logic.py"):
            with self.assertRaises(ValueError):
                self.plan(path)

    def test_unsafe_or_unnecessary_edits(self):
        for raw in (DATA, PROPOSED.replace(b"Web", b"Desktop"), PROPOSED.replace(b"  \t\n", b"\n"),
                    PROPOSED.replace(b"Web", b'Web", "name":"Web'), b"[", PROPOSED + b" " * 8193):
            with self.assertRaises(ValueError):
                steward.repair(DATA, raw)

    def test_only_one_conditional_write_even_when_the_branch_moves(self):
        result = dict(data=dict(createCommitOnBranch=dict(commit=dict(oid="c" * 40))))
        with patch.object(steward.subprocess, "run", return_value=SimpleNamespace(stdout=json.dumps(result))) as call:
            plan = self.plan()
            steward.write(plan, "placeholder")
            payload = json.loads(call.call_args.kwargs["input"])
            self.assertEqual(payload["variables"]["input"], plan)
            self.assertNotIn("placeholder", call.call_args.kwargs["input"])
            self.assertNotIn("force", payload["query"])
            self.assertIn("createCommitOnBranch", payload["query"])
            call.reset_mock()
            call.side_effect = steward.subprocess.CalledProcessError(1, "gh")
            with self.assertRaises(steward.subprocess.CalledProcessError):
                steward.write(plan, "placeholder")
            call.assert_called_once()
