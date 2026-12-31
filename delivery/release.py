"""Gate a single Go module release. The privileged jobs never load caller code."""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

REPO = os.environ.get("GITHUB_REPOSITORY")
BASE = os.environ.get("GITHUB_SHA")
HEAD = os.environ.get("CANDIDATE")
NUMBER = os.environ.get("PR_NUMBER")
MODULE = os.environ.get("MODULE")
VERSION = os.environ.get("VERSION")
CI = os.environ.get("CI_FILE")


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def api(path, method="GET", **data):
    cmd = ["gh", "api", f"repos/{REPO}/{path}", "--method", method]
    if data:
        cmd.extend(["--input", "-"])
    response = subprocess.run(cmd, input=json.dumps(data).encode() if data else None,
                              capture_output=True, timeout=30)
    require(response.returncode == 0, "GitHub request failed: " + path.split("?")[0])
    return json.loads(response.stdout)


def inputs():
    require(re.fullmatch(r"[1-9]\d*", NUMBER) and re.fullmatch("[a-f0-9]{40}", HEAD)
            and re.fullmatch(r"[a-zA-Z0-9_-]+\.yml", CI)
            and re.fullmatch(r"[\w-]+(?:/[\w-]+)*", MODULE)
            and re.fullmatch(r"v[01]\.(0|[1-9]\d*)\.(0|[1-9]\d*)", VERSION),
            "Invalid release parameters")
    require(os.environ["GITHUB_REF"] == "refs/heads/main"
            and os.environ["GITHUB_EVENT_NAME"] == "workflow_dispatch"
            and os.environ["GITHUB_RUN_ATTEMPT"] == "1", "Use a fresh dispatch on main")


def current():
    pr = api(f"pulls/{NUMBER}")
    require(pr["state"] == "open" and not pr["draft"] and pr["base"]["ref"] == "main"
            and pr["base"]["sha"] == BASE and pr["head"]["sha"] == HEAD
            and (pr["head"]["repo"] or {}).get("full_name") == REPO
            and pr["base"]["repo"]["full_name"] == REPO
            and pr["user"]["login"] != "github-actions[bot]"
            and not pr["requested_reviewers"] and not pr["requested_teams"],
            "Stale, ineligible or awaiting review")
    require(api("branches/main")["commit"]["sha"] == BASE, "Main moved")
    require(not api(f"git/matching-refs/tags/{MODULE}/{VERSION}"), "Tag already exists")
    reviews = api(f"pulls/{NUMBER}/reviews?per_page=100")
    require(len(reviews) < 100 and not any(r["state"] == "CHANGES_REQUESTED" for r in reviews)
            and not api(f"pulls/{NUMBER}/comments?per_page=1"), "Review hold")
    runs = api(f"actions/workflows/{CI}/runs?event=pull_request&head_sha={HEAD}&per_page=1")
    run = runs["workflow_runs"][0] if runs["workflow_runs"] else {}
    require(run.get("conclusion") == "success" and run["status"] == "completed"
            and run["path"] == f".github/workflows/{CI}" and run["head_sha"] == HEAD
            and run["event"] == "pull_request" and any(
                p["number"] == int(NUMBER) and p["head"]["sha"] == HEAD and p["base"]["sha"] == BASE
                for p in run["pull_requests"]), "Require successful CI on this exact pair")
    return pr


def changes(pr):
    require(0 < pr["changed_files"] <= 20 and pr["additions"] + pr["deletions"] <= 1500,
            "Change exceeds review limits")
    comparison = api(f"compare/{BASE}...{HEAD}?per_page=1")
    require(comparison["merge_base_commit"]["sha"] == BASE, "Update from main first")
    files = comparison["files"]
    require(len(files) == pr["changed_files"], "Missing file")
    tree = api(f"git/trees/{HEAD}?recursive=1")
    require(not tree["truncated"], "Incomplete source tree")
    regular = {entry["path"] for entry in tree["tree"] if entry["mode"] == "100644"}
    patches = []
    for f in files:
        path, patch = f["filename"], f.get("patch", "")
        relative = path.removeprefix(MODULE + "/")
        require(relative != path and path in regular and f["status"] in ("added", "modified")
                and re.fullmatch(r"(?:[\w-]+/)*[\w-]+\.go|README\.md|testdata/[\w-]+\.(?:nd)?json", relative),
                "Change requires separate maintainer review")
        require(patch.startswith("@@ ") and f["changes"] > 0
                and sum(line.startswith(("+", "-")) for line in patch.split("\n")) == f["changes"],
                "Incomplete patch")
        patches.append({"file": relative, "patch": patch})
    require(sum(len(f["patch"].encode()) for f in patches) <= 48000, "Patch too large")
    return patches


def prepare():
    require(1 <= int(os.environ["GITHUB_RUN_NUMBER"]) <= int(os.environ["TRIAL_LIMIT"]) <= 10,
            "Trial limit reached")
    actor = api("collaborators/" + os.environ["GITHUB_ACTOR"] + "/permission")
    require(actor.get("role_name") in ("maintain", "admin"), "Maintainer required")
    patches = changes(current())
    Path(os.environ["RUNNER_TEMP"], "patches.json").write_text(json.dumps(patches))
    print("Verified CI and full diff for", HEAD, "files:", len(patches))


def decide():
    pr = current()
    require(os.environ["VERDICT"] in ("pass", "hold"), "Missing verdict")
    passed = os.environ["VERDICT"] == "pass"
    publish = passed and os.environ["PUBLISH"] == "true"
    if publish:
        require(pr["mergeable"] and pr["mergeable_state"] == "clean", "Merge blocked")
        require(pr["title"].isascii() and re.fullmatch(
            r"(?:feat|fix|refactor|test|docs|perf|chore)\([\w.-]+\): [\w .,-]+ \(SCRUM-[1-9]\d*\)",
            pr["title"]), "Expected a scoped team commit title")
    result = "No blocking findings." if passed else "Changes or maintainer review required."
    link = f"https://github.com/{REPO}/actions/runs/" + os.environ["GITHUB_RUN_ID"]
    review = api(f"pulls/{NUMBER}/reviews", "POST", commit_id=HEAD,
                 event="APPROVE" if publish else "COMMENT",
                 body=f"Claude Sonnet 4.6 reviewed {HEAD}. {result} [Review details]({link})")
    if not publish:
        require(passed, "Review blocked. See the review summary.")
        return
    require(review["state"] == "APPROVED" and review["commit_id"] == HEAD
            and review["user"]["login"] == "github-actions[bot]", "Missing bot approval")
    pr = current()
    require(pr["mergeable"] and pr["mergeable_state"] == "clean", "PR is no longer mergeable")
    result = api(f"pulls/{NUMBER}/merge", "PUT", sha=HEAD, merge_method="squash",
                 commit_title=pr["title"], commit_message=f"Reviewed in #{NUMBER}.")
    require(result["merged"] is True, "Merge failed")
    sha = result["sha"]
    commit = api(f"git/commits/{sha}")
    require([p["sha"] for p in commit["parents"]] == [BASE]
            and commit["tree"]["sha"] == api(f"git/commits/{HEAD}")["tree"]["sha"],
            "Unexpected merge tree or parent. Do not release.")
    with open(os.environ["GITHUB_OUTPUT"], "a") as out:
        print("merged=" + sha, file=out)


def release():
    sha = os.environ["MERGED"]
    tag = f"{MODULE}/{VERSION}"
    require(re.fullmatch("[0-9a-f]{40}", sha) and api("branches/main")["commit"]["sha"] == sha,
            "Main moved after verification")
    require(not api("git/matching-refs/tags/" + tag), "Tag already exists")
    # Creating the ref first fails atomically if another publisher won the name.
    ref = api("git/refs", "POST", ref="refs/tags/" + tag, sha=sha)
    require(ref["object"]["sha"] == sha, "Unexpected tag target")
    result = api("releases", "POST", tag_name=tag, name=f"{MODULE.split('/')[-1]} {VERSION}",
                 target_commitish=sha, body=f"Go module {MODULE} at {sha}. Reviewed and verified in #{NUMBER}.")
    require(not result["draft"] and result["tag_name"] == tag
            and api("git/ref/tags/" + tag)["object"]["sha"] == sha, "Check release")
    print(result["html_url"])


if __name__ == "__main__":
    inputs()
    {"prepare": prepare, "decide": decide, "release": release}[sys.argv[1]]()
