mock_provider "aws" {
  mock_data "aws_bedrock_inference_profile" {
    defaults = {
      inference_profile_arn = "example-profile"
      models                = [{ model_arn = "example-model" }]
    }
  }
}

variables {
  repository_id     = "123"
  oidc_provider_arn = "example-provider"
  caller_subject    = "example-caller"
  review_sha        = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
}

run "public_caller" {
  command = plan
  assert {
    condition = jsondecode(aws_iam_role.review.assume_role_policy).Statement[0].Condition.StringEquals == {
      "token.actions.githubusercontent.com:aud"              = "sts.amazonaws.com"
      "token.actions.githubusercontent.com:repository_id"    = "123"
      "token.actions.githubusercontent.com:ref"              = "refs/heads/main"
      "token.actions.githubusercontent.com:sub"              = "example-caller"
      "token.actions.githubusercontent.com:job_workflow_ref" = "aws-educate-tw/.github/.github/workflows/review.yml@aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    }
    error_message = "Trust must require the exact caller, repository, branch, audience and reviewer revision."
  }
  assert {
    condition     = jsondecode(aws_iam_role_policy.inference.policy).Statement[0].Action == ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"]
    error_message = "Only inference operations are allowed."
  }
}

run "private_caller" {
  command = plan
  variables {
    repository_id  = "456"
    caller_subject = "other-caller"
  }
  assert {
    condition     = jsondecode(aws_iam_role.review.assume_role_policy).Statement[0].Condition.StringEquals["token.actions.githubusercontent.com:repository_id"] == "456"
    error_message = "Never reuse another repository's trust."
  }
}

run "reject_branch_instead_of_sha" {
  command = plan
  variables {
    review_sha = "main"
  }
  expect_failures = [var.review_sha]
}
