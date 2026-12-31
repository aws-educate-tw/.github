"""Check the team's branch and commit convention on new revisions."""
import re
import subprocess
import sys

BRANCH = re.compile(r"(?:feature|bugfix|hotfix|refactor|docs|test|chore|ci|build|perf|style|revert)/"
                    r"(SCRUM-[1-9][0-9]*)-[a-z0-9]+(?:-[a-z0-9]+)*")
SUBJECT = re.compile(r"(?:feat|fix|docs|style|refactor|perf|test|build|ci|chore|revert)"
                     r"\([a-zA-Z0-9._/-]+\)!?: \S(?:.*\S)? \((SCRUM-[1-9][0-9]*)\)")


def check(branch, subjects):
    match = BRANCH.fullmatch(branch)
    if not match:
        raise SystemExit("Use a team branch such as feature/SCRUM-123-add-review")
    for text in subjects:
        subject = SUBJECT.fullmatch(text)
        if not subject or subject[1] != match[1] or not text.isascii():
            raise SystemExit("Use an English scoped Conventional Commit with the matching issue key.")


if __name__ == "__main__":
    log = subprocess.check_output(["git", "log", "--format=%s", "--no-merges", "--end-of-options",
                                   sys.argv[2], "--"], text=True)
    check(sys.argv[1], log.splitlines())
