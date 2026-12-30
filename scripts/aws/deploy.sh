#!/usr/bin/env bash
# Deploy ClaimSense to AWS, or roll back to an earlier release (docs/aws-deployment.md, ADR-032).
#
#   ALARM_EMAIL=oncall@example.com scripts/aws/deploy.sh                # build, push and deploy this commit
#   IMAGE_TAG=sha-abc1234 scripts/aws/deploy.sh                          # roll back: redeploy an earlier tag
#
# Environment (all optional except ALARM_EMAIL on the first deploy):
#   AWS_REGION   default us-east-1        STACK     default claimsense
#   DATASET      client_sample|synthetic  IMAGE_TAG default sha-<short commit>
#   ALARM_EMAIL  who the error-rate alarm emails (confirm the subscription email AWS sends)
#
# Needs: aws CLI v2 signed in to the target account, docker, git.
set -euo pipefail

REGION="${AWS_REGION:-us-east-1}"
STACK="${STACK:-claimsense}"
DATASET="${DATASET:-client_sample}"
TAG="${IMAGE_TAG:-sha-$(git rev-parse --short HEAD)}"
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cf() { aws cloudformation "$@" --region "$REGION"; }
output() { cf describe-stacks --stack-name "$1" --query "Stacks[0].Outputs[?OutputKey=='$2'].OutputValue" --output text; }
stack_exists() { cf describe-stacks --stack-name "$1" >/dev/null 2>&1; }

echo "==> Account $(aws sts get-caller-identity --query Account --output text), region $REGION, stack $STACK, release $TAG"

echo "==> 1/4 Image registry"
cf deploy --stack-name "$STACK-registry" --template-file "$ROOT/infra/aws/registry.yaml" --no-fail-on-empty-changeset
REPO="$(output "$STACK-registry" RepositoryUri)"

echo "==> 2/4 Image $REPO:$TAG"
if aws ecr describe-images --region "$REGION" --repository-name "${REPO#*/}" --image-ids imageTag="$TAG" >/dev/null 2>&1; then
  echo "    already in the registry (rolling back or redeploying): not rebuilding"
else
  if [[ -n "${IMAGE_TAG:-}" ]]; then
    echo "    $TAG is not in the registry. To roll back, pick a tag that is:" >&2
    aws ecr describe-images --region "$REGION" --repository-name "${REPO#*/}" \
      --query 'reverse(sort_by(imageDetails,&imagePushedAt))[:10].[imageTags[0],imagePushedAt]' --output table >&2
    exit 1
  fi
  if [[ -n "$(git -C "$ROOT" status --porcelain)" ]]; then
    echo "    working tree has uncommitted changes; commit them so the tag names exactly what runs" >&2
    exit 1
  fi
  aws ecr get-login-password --region "$REGION" | docker login --username AWS --password-stdin "${REPO%%/*}"
  docker build --platform linux/amd64 -t "$REPO:$TAG" "$ROOT"
  docker push "$REPO:$TAG"
fi

echo "==> 3/4 Services, sign-in, load balancer, CloudFront (the first deploy takes 15-25 minutes)"
EXTRA=()
if ! stack_exists "$STACK"; then
  EXTRA+=("OriginVerifySecret=$(openssl rand -hex 32)")  # first deploy only; later deploys keep it
fi
cf deploy --stack-name "$STACK" --template-file "$ROOT/infra/aws/claimsense.yaml" \
  --capabilities CAPABILITY_IAM --no-fail-on-empty-changeset \
  --parameter-overrides "ImageUri=$REPO:$TAG" "Dataset=$DATASET" ${EXTRA[@]+"${EXTRA[@]}"}

echo "==> 4/4 Dashboard and alarm"
if [[ -n "${ALARM_EMAIL:-}" ]] || stack_exists "$STACK-observability"; then
  OBS=("LoadBalancerFullName=$(output "$STACK" LoadBalancerFullName)" "TargetGroupFullName=$(output "$STACK" ApiTargetGroupFullName)")
  [[ -n "${ALARM_EMAIL:-}" ]] && OBS+=("AlarmEmail=$ALARM_EMAIL")
  cf deploy --stack-name "$STACK-observability" --template-file "$ROOT/infra/aws/observability.yaml" \
    --no-fail-on-empty-changeset --parameter-overrides "${OBS[@]}"
else
  echo "    skipped: set ALARM_EMAIL to create the dashboard and alarm" >&2
fi

URL="$(output "$STACK" Url)"
cat <<EOF

Deployed release $TAG.
  Console:          $URL
  Sign-in page:     $(output "$STACK" SignInPage)
  User pool:        $(output "$STACK" UserPoolId)

First deploy only:
  1. Set the OpenAI key:   scripts/aws/set_openai_key.sh
  2. Create the users:     python scripts/aws/create_users.py --users-file data/$DATASET/users.json
  3. Confirm the alarm subscription in the email AWS sent to \$ALARM_EMAIL
  4. Open $URL, sign in, and check it with docs/aws-deployment.md ("Check the deployment")
EOF
