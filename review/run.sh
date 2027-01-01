#!/usr/bin/env bash
set -euo pipefail
cd source
export HOME="$RUNNER_TEMP/reviewer"
mkdir -p "$HOME"
ocr="$RUNNER_TEMP/ocr"
args=(review --from "$GITHUB_SHA" --to "$PR_HEAD" --format json --audience agent
      --effort low --concurrency 1 --timeout 2 --max-tokens-budget 30000)
if [[ -f REVIEW.md && ! -L REVIEW.md ]]; then
  args+=(--background-file REVIEW.md)
fi
if [[ $1 == preview ]]; then
  "$ocr" "${args[@]}" --preview -o "$RUNNER_TEMP/preview.json" >/dev/null 2>&1
else
  [[ $1 == review ]]
  "$ocr" config set provider bedrock >/dev/null
  "$ocr" config set model jp.anthropic.claude-sonnet-4-6 >/dev/null
  # Do not pass runner control variables, GitHub tokens or the OIDC endpoint to OCR.
  timeout 160 env -i HOME="$HOME" PATH="$PATH" AWS_REGION="$AWS_REGION" \
    AWS_ACCESS_KEY_ID="$AWS_ACCESS_KEY_ID" AWS_SECRET_ACCESS_KEY="$AWS_SECRET_ACCESS_KEY" \
    AWS_SESSION_TOKEN="$AWS_SESSION_TOKEN" AWS_EC2_METADATA_DISABLED=true \
    "$ocr" "${args[@]}" -o "$RUNNER_TEMP/result.json" >/dev/null 2>&1
fi
