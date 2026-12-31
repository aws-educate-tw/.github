import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import release
import review


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.output = Path(self.tmp.name, "output")
        self.base, self.head, self.merged = "a" * 40, "b" * 40, "c" * 40
        self.repo = "example/project"
        self.pr = {"state": "open", "draft": False, "title": "feat(module): add reports (SCRUM-123)",
                   "user": {"login": "author"}, "requested_reviewers": [], "requested_teams": [],
                   "base": {"ref": "main", "sha": self.base, "repo": {"full_name": self.repo}},
                   "head": {"sha": self.head, "repo": {"full_name": self.repo}},
                   "changed_files": 1, "additions": 1, "deletions": 0,
                   "mergeable": True, "mergeable_state": "clean"}
        self.ci = {"head_sha": self.head, "status": "completed", "event": "pull_request",
                   "path": ".github/workflows/ci.yml", "conclusion": "success",
                   "pull_requests": [{"number": 7, "head": {"sha": self.head}, "base": {"sha": self.base}}]}
        self.file = {"filename": "lib/main.go", "status": "added", "changes": 1,
                     "patch": "@@ -0,0 +1 @@\n+package lib"}
        self.tag = "lib/v0.1.0"
        self.data = {
            "pulls/7": self.pr, "branches/main": {"commit": {"sha": self.base}},
            "pulls/7/reviews": [], "pulls/7/comments": [], "git/matching-refs/tags/" + self.tag: [],
            "actions/workflows/ci.yml/runs": {"workflow_runs": [self.ci]},
            f"compare/{self.base}...{self.head}": {
                "merge_base_commit": {"sha": self.base}, "files": [self.file]},
            "git/trees/" + self.head: {"truncated": False, "tree": [{"path": "lib/main.go", "mode": "100644"}]},
            "git/commits/" + self.head: {"tree": {"sha": "tree"}},
            "git/commits/" + self.merged: {"tree": {"sha": "tree"}, "parents": [{"sha": self.base}]},
        }
        self.writes = []
        for mock in [patch.multiple(release, REPO=self.repo, HEAD=self.head, BASE=self.base,
                                    MODULE="lib", NUMBER="7", VERSION="v0.1.0", CI="ci.yml"),
                     patch.dict(os.environ, GITHUB_OUTPUT=str(self.output), GITHUB_RUN_ID="1",
                                PUBLISH="true", VERDICT="pass", MERGED=self.merged),
                     patch.object(release, "api", self.api)]:
            mock.start()
            self.addCleanup(mock.stop)

    def api(self, path, method="GET", **data):
        if method == "GET":
            return self.data[path.split("?")[0]]
        self.writes.append((path, data))
        if path == "pulls/7/reviews":
            return {"state": "APPROVED", "commit_id": self.head, "user": {"login": "github-actions[bot]"}}
        if path == "pulls/7/merge":
            return {"merged": True, "sha": self.merged}
        if path == "git/refs":
            self.data["git/ref/tags/" + self.tag] = {"object": {"sha": self.merged}}
            return self.data["git/ref/tags/" + self.tag]
        if path == "releases":
            return {"draft": False, "tag_name": self.tag, "html_url": "example release"}
        self.fail(path)

    def test_release_targets_tested_tree(self):
        release.changes(release.current())
        release.decide()
        self.assertEqual(self.writes[0][1]["event"], "APPROVE")
        self.assertEqual(self.writes[0][1]["commit_id"], self.head)
        self.assertEqual(self.writes[1][1]["sha"], self.head)
        self.assertEqual(self.output.read_text().strip(), "merged=" + self.merged)
        self.data["branches/main"]["commit"]["sha"] = self.merged
        release.release()
        self.assertEqual(self.writes[2][1], {"ref": "refs/tags/" + self.tag, "sha": self.merged})
        self.assertEqual(self.writes[3][1]["target_commitish"], self.merged)

    def test_reject_stale_fork_draft_and_failed_checks(self):
        for obj, key, bad in [(self.pr, "draft", True), (self.pr["head"], "sha", self.base),
                              (self.pr["head"]["repo"], "full_name", "another/repo"),
                              (self.pr, "requested_reviewers", ["human"]), (self.ci, "conclusion", "failure"),
                              (self.ci, "head_sha", self.base), (self.ci["pull_requests"][0]["base"], "sha", "old"),
                              (self.data, "pulls/7/reviews", [{"state": "CHANGES_REQUESTED"}]),
                              (self.data, "branches/main", {"commit": {"sha": self.head}})]:
            with patch.dict(obj, {key: bad}), self.assertRaises(ValueError):
                release.decide()
        self.assertFalse(self.writes)

    def test_scope_and_patch_completeness(self):
        for path in [".github/workflows/ci.yml", "lib/go.mod", "lib/go.sum", "lib/iam.tf",
                     "lib/../other.go", "scripts/main.go", "lib/scripts/run.sh"]:
            with patch.dict(self.file, filename=path), self.assertRaises(ValueError):
                release.changes(self.pr)
        for key, bad in [("patch", ""), ("changes", 3), ("status", "renamed")]:
            with patch.dict(self.file, {key: bad}), self.assertRaises(ValueError):
                release.changes(self.pr)

    def test_trial_limit_counts_previous_runs_and_has_a_hard_ceiling(self):
        with patch.dict(os.environ, GITHUB_ACTOR="maintainer", RUNNER_TEMP=self.tmp.name), \
                patch.dict(self.data, {"collaborators/maintainer/permission": {"role_name": "maintain"}}):
            for limit, run in (("6", "7"), ("8", "9"), ("10", "11"), ("11", "1"), ("10", "0")):
                with patch.dict(os.environ, TRIAL_LIMIT=limit, GITHUB_RUN_NUMBER=run), \
                        self.assertRaisesRegex(ValueError, "Trial limit reached"):
                    release.prepare()
            self.assertFalse(Path(self.tmp.name, "patches.json").exists())
            for limit, run in (("6", "6"), ("8", "8"), ("10", "9"), ("10", "10")):
                with patch.dict(os.environ, TRIAL_LIMIT=limit, GITHUB_RUN_NUMBER=run):
                    release.prepare()
            self.assertTrue(Path(self.tmp.name, "patches.json").exists())

    def test_review_must_cover_every_file_and_finish(self):
        files = [{"file": "a.go"}, {"file": "b.go"}]
        rows = [dict(f, status="pass", reason="Validates the entire input.") for f in files]

        def response(items):
            content = [{"reasoningContent": {}}, {"text": json.dumps({"files": items})}]
            return {"stopReason": "end_turn", "output": {"message": {"content": content}}}

        self.assertEqual(review.check(response(rows), files), rows)
        for bad in [[], rows[:1], rows[::-1], rows[:1] * 2, [rows[0], dict(rows[1], status="unknown")]]:
            with self.assertRaises(ValueError):
                review.check(response(bad), files)
        with self.assertRaises(ValueError):
            review.check(dict(response(rows), stopReason="max_tokens"), files)
        result = response(rows)
        parts = result["output"]["message"]["content"]
        for bad in ([], [parts[0]], parts * 2, [*parts, {"toolUse": {}}], [{"text": "{"}]):
            with patch.dict(result["output"]["message"], content=bad), self.assertRaises(ValueError):
                review.check(result, files)
        for status in ("block", "unsure", "pass"):
            for reason in ("OK", "A repeated event is counted once. " * 30, "Valid input — accepted."):
                with patch.dict(rows[1], status=status, reason=reason):
                    checked = review.check(response(rows), files)[1]
                    self.assertEqual((checked["status"], checked["reason"]), (status, reason))
            for reason in (None, "", " \n\t ", 12):
                with patch.dict(rows[1], status=status, reason=reason), \
                        self.assertRaisesRegex(ValueError, "Invalid reason for file 2"):
                    review.check(response(rows), files)

    def test_cli_can_reopen_private_input_without_github_credentials(self):
        paths = []

        def invoke(args, env, **kwargs):
            path = Path(args[args.index("--cli-input-json") + 1].removeprefix("file://"))
            paths.append(path)
            self.assertEqual(path.stat().st_mode & 0o077, 0)
            request = json.loads(path.read_text())
            self.assertEqual(request["modelId"], "jp.anthropic.claude-opus-5-5")
            self.assertNotIn("toolConfig", request)
            self.assertEqual(set(request["inferenceConfig"]), {"maxTokens"})
            fmt = request["outputConfig"]["textFormat"]
            self.assertEqual(fmt["type"], "json_schema")
            schema = json.loads(fmt["structure"]["jsonSchema"]["schema"])
            self.assertIs(schema["additionalProperties"], False)
            item = schema["properties"]["files"]["items"]
            self.assertIs(item["additionalProperties"], False)
            self.assertEqual(item["properties"]["status"]["enum"], ["pass", "block", "unsure"])
            self.assertEqual(item["properties"]["reason"], {"type": "string"})
            self.assertNotIn("GH_TOKEN", env)
            self.assertNotIn("ACTIONS_ID_TOKEN_REQUEST_TOKEN", env)
            self.assertNotIn("source fixture", str(args))
            raise TimeoutError

        with patch.dict(os.environ, GH_TOKEN="mock", ACTIONS_ID_TOKEN_REQUEST_TOKEN="mock",
                        AWS_REGION="test", AWS_ACCESS_KEY_ID="test", AWS_SECRET_ACCESS_KEY="test",
                        AWS_SESSION_TOKEN="test"), patch.object(review.subprocess, "run", invoke):
            with self.assertRaises(TimeoutError):
                review.review([{"file": "main.go", "patch": "source fixture"}])
        self.assertFalse(paths[0].exists())

    def test_findings_and_preview_never_approve(self):
        with patch.dict(os.environ, VERDICT="hold"), self.assertRaises(ValueError):
            release.decide()
        with patch.dict(os.environ, PUBLISH="false"):
            release.decide()
        self.assertEqual([d["event"] for _, d in self.writes], ["COMMENT", "COMMENT"])
        self.assertFalse(self.output.exists())

    def test_changed_merge_tree_stops_release(self):
        self.data["git/commits/" + self.merged]["tree"]["sha"] = "other"
        with self.assertRaises(ValueError):
            release.decide()
        self.assertFalse(self.output.exists())

    def test_moved_main_or_existing_tag(self):
        with self.assertRaises(ValueError):
            release.release()
        self.data["branches/main"]["commit"]["sha"] = self.merged
        self.data["git/matching-refs/tags/" + self.tag] = [{"ref": "existing"}]
        with self.assertRaises(ValueError):
            release.release()
        self.assertFalse(self.writes)
