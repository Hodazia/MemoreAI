#!/usr/bin/env bash
# Build the AgentCore image for linux/arm64, push to ECR, and print the image URI.
#
# Usage (from repo root or anywhere):
#   ./deployment/agentcore/build_and_push.sh
#
# Optional env overrides:
#   AWS_REGION (default ap-south-1), ECR_REPO (default telegram-agentcore), IMAGE_TAG (default latest)
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
AWS_REGION="${AWS_REGION:-${AWS_DEFAULT_REGION:-ap-south-1}}"
ECR_REPO="${ECR_REPO:-telegram-agentcore}"
IMAGE_TAG="${IMAGE_TAG:-latest}"

for cmd in aws docker; do
  command -v "$cmd" >/dev/null 2>&1 || { echo "ERROR: '$cmd' not found in PATH" >&2; exit 1; }
done

AWS_ACCOUNT_ID="${AWS_ACCOUNT_ID:-$(aws sts get-caller-identity --query Account --output text)}"
if [[ -z "$AWS_ACCOUNT_ID" || "$AWS_ACCOUNT_ID" == "None" ]]; then
  echo "ERROR: could not resolve AWS account ID (check aws configure / credentials)." >&2
  exit 1
fi

REGISTRY="${AWS_ACCOUNT_ID}.dkr.ecr.${AWS_REGION}.amazonaws.com"
IMAGE_URI="${REGISTRY}/${ECR_REPO}:${IMAGE_TAG}"

echo ">> Ensuring ECR repository '${ECR_REPO}' exists in ${AWS_REGION}..."
if ! aws ecr describe-repositories --repository-names "$ECR_REPO" --region "$AWS_REGION" >/dev/null 2>&1; then
  aws ecr create-repository \
    --repository-name "$ECR_REPO" \
    --region "$AWS_REGION" \
    --image-scanning-configuration scanOnPush=true >/dev/null
fi

echo ">> Logging docker into ECR registry ${REGISTRY}..."
aws ecr get-login-password --region "$AWS_REGION" \
  | docker login --username AWS --password-stdin "$REGISTRY" >/dev/null

echo ">> Building linux/arm64 image from ${REPO_ROOT}..."
docker build \
  --platform linux/arm64 \
  -f "${REPO_ROOT}/deployment/agentcore/Dockerfile" \
  -t "$IMAGE_URI" \
  "$REPO_ROOT"

echo ">> Pushing ${IMAGE_URI}..."
docker push "$IMAGE_URI"

echo ""
echo "Pushed image URI:"
echo "export AGENT_IMAGE_URI='${IMAGE_URI}'"
