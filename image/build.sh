#!/bin/bash
# Build and push the tool-runner image (ARM64). Prints the image URI on stdout; logs go to stderr.
#   CMA_TOOL_RUNNER=/path/to/cma-tool-runner-linux-arm64 ./image/build.sh
# The tag is a hash of everything that goes into the image, so an unchanged image is not rebuilt.
# Needs docker + buildx (Docker Desktop, Colima, ...), the AWS CLI, python3 + pip. Uses AWS_PROFILE / AWS_REGION.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd); root=$(dirname "$here")
region=${AWS_REGION:?set AWS_REGION}
runner=${CMA_TOOL_RUNNER:?set CMA_TOOL_RUNNER to bin/cma-tool-runner-linux-arm64 from AWS claude-managed-agents-tool-runner.zip}
[ "$(head -c 4 "$runner" | od -An -tx1 | tr -d ' ')" = 7f454c46 ] || { echo "$runner is not a Linux binary" >&2; exit 1; }
packages="boto3 awscli"

aws cloudformation deploy --region "$region" --stack-name fraud-ops-image \
  --template-file "$root/infra/image-repo.yaml" --no-fail-on-empty-changeset >&2
repo=$(aws cloudformation describe-stacks --region "$region" --stack-name fraud-ops-image \
  --query "Stacks[0].Outputs[?OutputKey=='RepositoryUri'].OutputValue" --output text)

stage=$(mktemp -d); trap 'rm -rf "$stage"' EXIT
cp "$runner" "$stage/cma-tool-runner"
cp "$here/Dockerfile" "$here/aws" "$stage/"
mkdir "$stage/workspace" "$stage/skills"
cp -R "$root/skills/fraud-ops" "$stage/skills/fraud-ops"

tag=$( (cat "$stage/cma-tool-runner" "$stage/Dockerfile" "$stage/aws"; echo "$packages";
        find "$stage/skills" -type f | sort | xargs cat) | shasum -a 256 | cut -c1-12)
image="$repo:$tag"
if aws ecr describe-images --region "$region" --repository-name "${repo#*/}" --image-ids imageTag="$tag" >/dev/null 2>&1; then
  echo "$image already pushed" >&2; echo "$image"; exit 0
fi
python3 -m pip install --quiet --target "$stage/deps" --only-binary=:all: \
  --platform manylinux2014_aarch64 --python-version 3.12 --implementation cp $packages >&2
rm -rf "$stage/deps/bin"
docker buildx build --pull --platform linux/arm64 --load -t "$image" "$stage" >&2
aws ecr get-login-password --region "$region" | docker login --username AWS --password-stdin "${image%%/*}" >&2
docker push "$image" >&2
echo "$image"
