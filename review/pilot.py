"""Read-only review of one explicitly requested PR. Never execute the proposed tree."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def api(path, repository=None):
    result = subprocess.run(["gh", "api", "repos/" + (repository or os.environ["GITHUB_REPOSITORY"]) + path],
                            capture_output=True, check=True, timeout=20)
    return json.loads(result.stdout)


def require_ci(rules, job):
    require(any(rule["type"] == "required_status_checks"
                and rule["parameters"].get("strict_required_status_checks_policy") is True
                and any(check["context"] == job and check.get("integration_id") == 15368
                        for check in rule["parameters"]["required_status_checks"])
                for rule in rules), "A current GitHub Actions check must be required on main")


def trusted_source(sha):
    repo = "aws-educate-tw/.github"
    require(re.fullmatch("[a-f0-9]{40}", sha), "Missing workflow revision")
    require_ci(api("/rules/branches/main", repo), "validate")
    comparison = api(f"/compare/{sha}...main?per_page=1", repo)
    require(comparison["merge_base_commit"]["sha"] == sha, "Use a reviewed revision from main")


def authorize(number, base, head, limit):
    repo = os.environ["GITHUB_REPOSITORY"]
    run = api("/actions/runs/" + os.environ["GITHUB_RUN_ID"])
    require(run["event"] == "workflow_dispatch" and run["run_attempt"] == 1
            and run["head_sha"] == base and run["head_branch"] == "main"
            and run["path"] == ".github/workflows/review-pilot.yml"
            and run["display_title"] == f"Review PR {number}"
            and 1 <= run["run_number"] <= limit <= 10, "Pilot disabled, repeated or exhausted")
    permission = api("/collaborators/" + run["actor"]["login"] + "/permission")
    require(permission.get("role_name") in ("admin", "maintain"), "Maintainer required")
    history = api(f"/actions/workflows/{run['workflow_id']}/runs?per_page=100")
    earlier = [r for r in history["workflow_runs"] if r["run_number"] < run["run_number"]]
    require(len(earlier) == run["run_number"] - 1 and
            not any(r["display_title"] == run["display_title"] for r in earlier),
            "Missing history or PR already requested")
    pr = api(f"/pulls/{number}")
    require(pr["state"] == "open" and not pr["draft"] and pr["base"]["ref"] == "main"
            and pr["base"]["sha"] == base and pr["head"]["sha"] == head
            and (pr["head"]["repo"] or {}).get("full_name") == repo
            and pr["base"]["repo"]["full_name"] == repo, "Fork, draft or stale revision")
    require(0 < pr["changed_files"] <= 10 and pr["additions"] + pr["deletions"] <= 400,
            "Change outside pilot size limits")
    runs = api(f"/actions/workflows/{os.environ['CI_FILE']}/runs?event=pull_request&head_sha={head}")
    ci = runs["workflow_runs"][0] if runs["workflow_runs"] else {}
    require(ci.get("conclusion") == "success" and ci["head_sha"] == head
            and ci["status"] == "completed" and any(
                p["number"] == number and p["base"]["sha"] == base and p["head"]["sha"] == head
                for p in ci["pull_requests"]), "No successful CI on this exact change")
    files = api(f"/pulls/{number}/files?per_page=11")
    require(len(files) == pr["changed_files"] and all(f.get("patch", "").startswith("@@ ") for f in files)
            and sum(len(f["patch"].encode()) for f in files) <= 32000
            and all(sum(line.startswith(("+", "-")) for line in f["patch"].split("\n")) == f["changes"]
                    for f in files), "Incomplete or oversized diff")
    return {f["filename"] for f in files}


def coverage(report, files):
    summary = report["summary"]
    counts = report["manifest"]["coverage"]
    require(report["status"] == "complete" and not summary.get("budget_exceeded")
            and summary["files_reviewed"] == len(files)
            and all(len(counts[key]) == len(files) and {item["path"] for item in counts[key]} == files
                    for key in ("selected", "completed"))
            and not any(counts.get(k) for k in ("failed", "excluded", "waived", "reused"))
            and not report.get("tool_calls", {}).get("failure")
            and not report.get("tool_calls", {}).get("failure_by_tool", {}).get("code_comment"),
            "Incomplete coverage or tool failure")
    comments = report["comments"] if report["comments"] is not None else []
    require(isinstance(comments, list) and summary["comments"] == len(comments),
            "Incomplete report")
    for comment in comments:
        require(comment["path"] in files and type(comment["start_line"]) is int
                and comment["start_line"] > 0 and isinstance(comment["content"], str)
                and comment["content"].strip(), "Invalid finding")
    return len(comments)


def main(mode):
    number = int(os.environ["PR_NUMBER"])
    base, head = os.environ["GITHUB_SHA"], os.environ["PR_HEAD"]
    require(number > 0 and all(re.fullmatch("[0-9a-f]{40}", s) for s in (base, head))
            and re.fullmatch(r"[a-zA-Z0-9_-]+\.ya?ml", os.environ["CI_FILE"]), "Invalid input")
    state = Path(os.environ["RUNNER_TEMP"]) / "review-files.json"
    if mode == "preflight":
        trusted_source(os.environ["REVIEW_SHA"])
        files = authorize(number, base, head, int(os.environ["PILOT_LIMIT"]))
        if state.exists():
            require(files == set(json.loads(state.read_text())), "File list changed")
        else:
            state.write_text(json.dumps(sorted(files)))
        return
    files = set(json.loads(state.read_text()))
    if mode == "report":
        require(files == authorize(number, base, head, int(os.environ["PILOT_LIMIT"])), "Change superseded")
        report = json.loads(state.with_name("result.json").read_text())
        count = coverage(report, files)
        # Only coordinates are published. Model prose and code stay off the public log.
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as out:
            print(f"### PR {number} at `{head[:8]}`\n\n{len(files)} files reviewed, {count} findings. Advisory only.", file=out)
            for item in (report["comments"] or [])[:10]:
                require(re.fullmatch(r"[\w./-]{1,200}", item["path"]), "Unsafe path")
                print(f"- `{item['path']}:{item['start_line']}`", file=out)
        return
    require(mode == "preview", "Unknown operation")
    output = json.loads(state.with_name("preview.json").read_text())
    require({f["path"] for f in output["files"] if f["will_review"]} == files
            and not output["excluded_count"], "Preview misses files")


if __name__ == "__main__":
    try:
        main(sys.argv[1])
    except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError):
        sys.exit("Review unavailable or incomplete. Request maintainer review.")
