#!/bin/bash
# Deploy the Fraud Ops Analyst demo (synthetic data only). Safe to re-run.
#   1. build + push the tool-runner image (Docker or Colima)
#   2. stack pass 1: bucket, roles, runtime
#   3. upload the world-engine Lambda zip, stack pass 2: Lambda + schedules (DISABLED by default)
# Extra args are passed to the final deploy, e.g.  ./deploy.sh SchedulesEnabled=ENABLED ShiftSchedule="rate(1 hour)"
set -euo pipefail
cd "$(dirname "$0")"
export AWS_REGION=${AWS_REGION:-us-east-1}   # AWS_PROFILE: your role profile
: "${CMA_TOOL_RUNNER:?set CMA_TOOL_RUNNER to bin/cma-tool-runner-linux-arm64 from AWS claude-managed-agents-tool-runner.zip}"
stack=fraud-ops

image=$(./image/build.sh)
echo "image: $image"
if ! aws cloudformation describe-stacks --stack-name $stack >/dev/null 2>&1; then
    # first deploy only: create the bucket so the Lambda code has somewhere to live
    aws cloudformation deploy --stack-name $stack --template-file infra/fraud-ops.yaml \
        --capabilities CAPABILITY_IAM --parameter-overrides ImageUri="$image"
fi
bucket=$(aws cloudformation describe-stacks --stack-name $stack --query "Stacks[0].Outputs[?OutputKey=='Bucket'].OutputValue" --output text)

zipdir=$(mktemp -d); trap 'rm -rf "$zipdir"' EXIT
cp world/world.py world/handler.py "$zipdir/"
(cd "$zipdir" && touch -t 202601010000 *.py && zip -q -X engine.zip world.py handler.py)
key="code/engine-$(shasum -a 256 "$zipdir/engine.zip" | cut -c1-12).zip"
aws s3 cp "$zipdir/engine.zip" "s3://$bucket/$key" --quiet
aws cloudformation deploy --stack-name $stack --template-file infra/fraud-ops.yaml \
    --capabilities CAPABILITY_IAM --no-fail-on-empty-changeset \
    --parameter-overrides ImageUri="$image" CodeKey="$key" "$@"
aws cloudformation describe-stacks --stack-name $stack --query "Stacks[0].Outputs[].[OutputKey,OutputValue]" --output text
