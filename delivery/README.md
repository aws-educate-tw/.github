# Reviewed Go releases

Opt in one module from a trusted `workflow_dispatch` caller on main. Pin
`aws-educate-tw/.github/.github/workflows/go-release.yml` to a reviewed full SHA.
Fix the PR number, module directory, CI filename and semantic version in the caller.
Accept only the expected head SHA and a boolean `publish` (default false) from the
operator. Restrict the caller to its repository and maintainers. Keep it disabled
until its IAM trust, CI and dependency files have been reviewed separately.

Grant the calling job Actions read, contents write, pull requests write and ID
token write. Pass only `review_role`, the ARN of a dedicated Bedrock inference role.
Bind its GitHub OIDC trust to the caller's immutable subject, repository ID, actor ID,
main ref, STS audience and this reusable workflow at its exact revision. Allow only
`bedrock:InvokeModel` on `jp.anthropic.claude-opus-5-5` and its Tokyo and Osaka
target models. Update the model grant alongside the caller pin. There is no fallback.
Enable Actions review submissions only for enrolled repositories.

Other trusted delivery jobs can use the same pinned `review.py` with their own
Bedrock client. Pass ordered `file` and `patch` records and optional base-branch
guidance to `build_request`. Send it once with Converse, then call `check` with the
response and the same records. Only a complete set of `pass` results qualifies.
Keep reasoning blocks and raw responses out of logs and pull requests.

The caller's PR check must run on the actual PR and invoke `bash scripts/check-module.sh`.
The script must test and build the selected module with the workspace disabled.
Keep that script, the workflows, dependencies and repository settings outside the
automated change. Limit access to main and require current CI wherever supported.
These runtime checks cannot enforce branch protections against direct writers.

1. A maintainer dispatches the caller on main. The read-only job checks the current
   CI run and reviews every eligible patch in a single Bedrock request. It accepts
   up to 20 files, 1,500 changed lines and 48,000 patch bytes. Only Go source, the
   module README and JSON or NDJSON fixtures qualify. Review processes untrusted
   text and cannot run it. Enable only for code approved for this model.
2. Read the summary. A hold cannot merge. The developer fixes the original branch,
   waits for new CI and dispatches a new run with the new SHA. Each dispatch uses
   a slot, including failed runs. The dedicated caller defaults to six runs.
   A separately reviewed caller can pin `trial_limit` to an absolute run number
   up to ten. Never expose this setting as a dispatch input or recreate the
   caller to reset its counter.
3. With `publish` enabled, a complete pass allows a separate job to approve and
   squash the same revision. The bot does not receive cloud credentials.
4. A read-only job checks out the merge commit, repeats the module checks and
   compiles an external consumer. It runs explicitly because a merge using the
   built-in token does not trigger another push workflow.
5. The publisher checks main again, creates the module tag and publishes a GitHub
   release. A moved branch, failed validation or existing tag stops publication.

Disable the caller and cancel active runs to pause. Leave existing tags in place.
If verification fails after merge, correct the issue in a new PR. If GitHub fails
after tag creation, verify the tagged commit and complete the release on that
existing tag. Never move a published tag.

Run `python3 -B -m unittest discover -s delivery -v` and actionlint before changing
the workflow. Review workflow or permission changes separately.
