# Shared PR checks

Both workflows are opt-in. Pin the workflow and its IAM trust to the same full commit
in this repository. A caller can be public or private. Protect main, require current CI
and review changes to both workflow files before enrolling any repository.

Inspect [the proposed main ruleset](require-ci.json) and import it in this repository
after the validation job has passed. Check its effect on existing maintainers first.
Both callers require the strict GitHub Actions check on shared main and a pin in its
merged history. If the PR is squashed, repin the callers and trust to the resulting
main commit. Keep both trials disabled until that check succeeds.

## Advisory review

Call `aws-educate-tw/.github/.github/workflows/review.yml@<commit>` from
`.github/workflows/review-pilot.yml` on main with `workflow_dispatch`, a numeric
`number`, a full `head` SHA, and run name `Review PR ${{ inputs.number }}`.
Use the default CI filename `ci.yml` or pass `ci_file`. Grant Actions, contents and
pull requests read access plus OIDC token issuance. The only secret is `review_role`.

1. Confirm the repository can send the base code and diff to the chosen model.
   Instantiate [the IAM module](terraform/iam.tf) in its own stack with the existing
   OIDC provider, default tags, repository ID, exact OIDC subject for the dispatch
   workflow and pinned reviewer SHA. Verify the plan and deny another caller before rollout.
   Keep the account and role ARN in private deployment settings.
2. Set `REVIEW_PILOT_LIMIT` to an approved number from 1 to 10, then set
   `REVIEW_PILOT_ENABLED=true`. Only maintainers or admins may dispatch.
   The dedicated workflow's monotonically increasing run number consumes a slot
   even on failure or cancellation. No monthly resets or automatic retries.
   One request per PR. Missing history stops admission. Keep the workflow file and run history.
3. Require a successful current build. A fork, draft, old revision, missing patch,
   over 10 files, over 400 changed lines or over 32,000 patch bytes stops before
   assuming the role. The reviewer checks out the trusted base and previews coverage first.
   The pinned Open Code Review CLI uses Bedrock, one worker, a two-minute review
   timeout and a soft 30,000-token budget. A run can make multiple model requests.
   Inference and runner time are metered. These limits are not a dollar guarantee.
4. Read the job summary for coverage, file positions and the exact revision.
   Treat any incomplete report, error or timeout as a request for manual review.
   The job cannot post comments, approve, push, merge or deploy. Never use it as release approval.

## PR Steward

Call `aws-educate-tw/.github/.github/workflows/steward.yml@<commit>` from
`.github/workflows/steward.yml` on a completed CI `workflow_run`. Set the literal
`data_file` to the approved public preset catalog. Pass `publisher_id` and
`app_client_id` as secrets. Grant read access to actions, contents, pull requests
and issues plus OIDC token issuance. Leave `PR_STEWARD_ENABLED` unset until ready.

Use a dedicated, organization-owned private GitHub App installed only on the caller.
[Workload federation](https://docs.github.com/en/actions/how-tos/secure-your-work/security-harden-deployments/workload-federation-in-github-apps)
is in public preview. Trust only the caller's Steward file on main for `workflow_run`.
Allow contents write only. Exclude workflows, approval permissions and ruleset bypass.
Protect main against App writes. Contents write by itself does not prevent merging.
If this separation cannot be verified, keep repair disabled. No private key is needed.

Require the caller's single CI job on current main with GitHub Actions as the
check source. A review request, comment or submitted review puts the repair on hold.
Set `PR_STEWARD_ENABLED=true` for the controlled trial. The only recognized failure
is the final `Check JSON formatting` step of the single CI job in `ci.yml`.
The runner never checks out PR code, processes instructions in logs or comments,
or invokes a model. It verifies one eligible commit and an append-only catalog,
then trims trailing spaces and tabs. It rechecks everything with read access before
one conditional `createCommitOnBranch` mutation on the original branch.
A head mismatch stops immediately. A second commit or rewritten history prevents another repair.
The App push must trigger fresh CI and independent review. The caller must exclude
all repaired branches from automatic delivery and require a human decision.

## Acceptance and recovery

Run `python3 -m unittest discover -s review` and `terraform test` in the initialized
module directory for the IAM tests. Before enabling live writes, exercise public and
private test callers. Record one formatting fix and one unsupported failure for each.
Verify a second push wins a race, CI runs again, no approval is posted, and the
caller reports a single actionable update to the authorized thread. A conflict,
review request, unknown check or finding requires a maintainer. Never retry by force.
Unset either enable variable and cancel the corresponding active runs to pause.
The normal CI and manual review process remain independent.
