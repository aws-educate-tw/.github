# Instantiate once per enrolled repository in its own AWS stack. Reuse its OIDC provider.
terraform {
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.73"
    }
  }
}

variable "repository_id" {
  type = string
  validation {
    condition     = can(regex("^[0-9]+$", var.repository_id))
    error_message = "Use the immutable numeric repository ID."
  }
}
variable "oidc_provider_arn" { type = string }
variable "caller_subject" { type = string }
variable "review_sha" {
  type = string
  validation {
    condition     = can(regex("^[0-9a-f]{40}$", var.review_sha))
    error_message = "Pin a full commit SHA."
  }
}

data "aws_bedrock_inference_profile" "review" {
  inference_profile_id = "jp.anthropic.claude-sonnet-4-6"
}

resource "aws_iam_role" "review" {
  name = "pr-review-${var.repository_id}"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = "sts:AssumeRoleWithWebIdentity"
      Principal = { Federated = var.oidc_provider_arn }
      Condition = {
        StringEquals = {
          "token.actions.githubusercontent.com:aud"              = "sts.amazonaws.com"
          "token.actions.githubusercontent.com:sub"              = var.caller_subject
          "token.actions.githubusercontent.com:repository_id"    = var.repository_id
          "token.actions.githubusercontent.com:job_workflow_ref" = "aws-educate-tw/.github/.github/workflows/review.yml@${var.review_sha}"
          "token.actions.githubusercontent.com:ref"              = "refs/heads/main"
        }
      }
    }]
  })
}

resource "aws_iam_role_policy" "inference" {
  name = "review-inference"
  role = aws_iam_role.review.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect = "Allow"
      Action = ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"]
      Resource = concat(
        [data.aws_bedrock_inference_profile.review.inference_profile_arn],
        [for model in data.aws_bedrock_inference_profile.review.models : model.model_arn]
      )
    }]
  })
}

output "review_role" { value = aws_iam_role.review.arn }
