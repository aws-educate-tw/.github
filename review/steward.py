"""One deterministic, compare-and-swap repair. Never run code from a pull request."""
import base64
import json
import os
from pathlib import Path
import re
import subprocess
import sys

from pilot import api, require, require_ci, trusted_source


def unique_keys(pairs):
    require(len(dict(pairs)) == len(pairs), "Repeated key")
    return dict(pairs)


def repair(before, proposed):
    # Only remove trailing horizontal whitespace from a single appended JSON record.
    require(len(before) <= 8192 and len(proposed) <= 8192, "Oversized file")
    old, new = (json.loads(data.decode(), object_pairs_hook=unique_keys) for data in (before, proposed))
    require(type(old) is list and type(new) is list and new[:-1] == old and len(new) == len(old) + 1
            and type(new[-1]) is dict and new[-1]
            and all(type(v) is str for v in new[-1].values()), "Expected a single addition")
    fixed = re.sub(rb"[ \t]+(?=\r?$)", b"", proposed, flags=re.M)
    prefix, closing = before.rstrip().rsplit(b"]", 1)
    require(not closing and prefix.rstrip() and fixed.startswith(prefix.rstrip() + b",")
            and fixed != proposed and json.loads(fixed) == new, "No safe formatting repair")
    return fixed


def data_at(path, sha):
    item = api(f"/contents/{path}?ref={sha}")
    require(item["type"] == "file" and not item.get("target") and item["size"] <= 8192, "Unsafe file")
    return base64.b64decode(item["content"])


def plan(run, repository, path, publisher, base):
    require(re.fullmatch(r"(?:[a-zA-Z0-9_-]+/)*public/(?:[a-zA-Z0-9_-]+/)*presets\.json", path),
            "Expected a public preset catalog")
    require(run["event"] == "pull_request" and run["conclusion"] == "failure"
            and run["path"] == ".github/workflows/ci.yml" and run["run_attempt"] == 1
            and run["head_repository"]["full_name"] == repository
            and len(run["pull_requests"]) == 1, "Unexpected CI event")
    link = run["pull_requests"][0]
    number, head = link["number"], run["head_sha"]
    require(link["head"]["sha"] == head and link["base"]["sha"] == base
            and re.fullmatch("[0-9a-f]{40}", head), "Stale build")
    jobs = api(f"/actions/runs/{run['id']}/jobs?per_page=100")
    failed = [s["name"] for j in jobs["jobs"] for s in j.get("steps", []) if s["conclusion"] == "failure"]
    require(jobs["total_count"] == len(jobs["jobs"]) == 1 and failed == ["Check JSON formatting"],
            "Unknown or multiple failures")
    require_ci(api("/rules/branches/main"), jobs["jobs"][0]["name"])
    pull = f"/pulls/{number}"
    pr = api(pull)
    branch = pr["head"]["ref"]
    issue = re.fullmatch(r"feature/((?:SCRUM-)?[1-9][0-9]*)-[a-z0-9]+(?:-[a-z0-9]+)*", branch)
    require(issue and run["head_branch"] == branch and str(pr["user"]["id"]) == publisher
            and pr["state"] == "open" and not pr["draft"] and pr["mergeable"] is True
            and pr["commits"] == pr["changed_files"] == 1 and not pr["labels"]
            and not pr["requested_reviewers"] and not pr["requested_teams"]
            and pr["head"]["repo"]["full_name"] == pr["base"]["repo"]["full_name"] == repository
            and pr["base"]["ref"] == "main" and pr["base"]["sha"] == base
            and pr["head"]["sha"] == head, "Ineligible PR")
    if issue[1].isdigit():
        ticket = api("/issues/" + issue[1])
        require((pr.get("body") or "").splitlines()[:1] == ["Closes #" + issue[1]]
                and ticket["number"] == int(issue[1]) and ticket["state"] == "open"
                and "pull_request" not in ticket, "Open issue required")
    files = api(pull + "/files")
    require(len(files) == 1 and files[0]["filename"] == path and files[0]["status"] == "modified"
            and files[0]["changes"] <= 8, "Unexpected diff")
    history = api(f"/issues/{number}/timeline?per_page=100")
    require(len(history) < 100 and not any(e.get("event") in (
        "head_ref_force_pushed", "head_ref_deleted", "head_ref_restored", "base_ref_changed",
        "reviewed", "review_requested", "commented"
    ) for e in history), "Rewritten history or review requires a maintainer")
    change = api("/commits/" + head)
    require([p["sha"] for p in change["parents"]] == [base]
            and all(str((change.get(role) or {}).get("id")) == publisher
                    for role in ("author", "committer")), "Unknown commit origin")
    fixed = repair(data_at(path, base), data_at(path, head))
    key = issue[1] if issue[1].startswith("SCRUM-") else "#" + issue[1]
    return {"branch": {"repositoryNameWithOwner": repository, "branchName": branch},
            "expectedHeadOid": head,
            "message": {"headline": f"fix(data): trim trailing JSON whitespace ({key})"},
            "fileChanges": {"additions": [{"path": path, "contents": base64.b64encode(fixed).decode()}]}}


def write(proposal, token):
    query = """mutation($input:CreateCommitOnBranchInput!) {
      createCommitOnBranch(input:$input) { commit { oid } }
    }"""
    result = subprocess.run(["gh", "api", "graphql", "--input", "-"], text=True, timeout=25,
                            env={"PATH": os.environ["PATH"], "GH_TOKEN": token},
                            input=json.dumps({"query": query, "variables": {"input": proposal}}),
                            check=True, capture_output=True)
    revision = json.loads(result.stdout)["data"]["createCommitOnBranch"]["commit"]["oid"]
    require(re.fullmatch("[0-9a-f]{40}", revision) and revision != proposal["expectedHeadOid"],
            "Commit unverified")
    print(f"Repair {revision[:8]} needs fresh CI, review and a maintainer decision.")


if __name__ == "__main__":
    try:
        event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
        require(os.environ["GITHUB_EVENT_NAME"] == "workflow_run"
                and os.environ["GITHUB_RUN_ATTEMPT"] == "1", "Unexpected event")
        trusted_source(os.environ["REVIEW_SHA"])
        proposal = plan(event["workflow_run"], os.environ["GITHUB_REPOSITORY"],
                        os.environ["DATA_FILE"], os.environ["PUBLISHER_ID"], os.environ["GITHUB_SHA"])
        if sys.argv[1] == "check":
            with open(os.environ["GITHUB_OUTPUT"], "a") as out:
                print("repair=true", file=out)
        elif sys.argv[1] == "apply":
            write(proposal, os.environ["WRITER_TOKEN"])
    except (KeyError, ValueError, OSError, TypeError, subprocess.SubprocessError):
        sys.exit("No verified repair. Inspect the PR and current CI before taking further action.")
