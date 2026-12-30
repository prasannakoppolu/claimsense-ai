#!/usr/bin/env bash
# Store the OpenAI API key in Secrets Manager and restart the co-pilot API so it picks it up.
# The key is read from the terminal without echo; it never appears in shell history or arguments.
#   scripts/aws/set_openai_key.sh            (AWS_REGION and STACK as for deploy.sh)
set -euo pipefail
REGION="${AWS_REGION:-us-east-1}"
STACK="${STACK:-claimsense}"
ARN="$(aws cloudformation describe-stacks --region "$REGION" --stack-name "$STACK" \
  --query "Stacks[0].Outputs[?OutputKey=='OpenAiKeySecretArn'].OutputValue" --output text)"
CLUSTER="$(aws cloudformation describe-stacks --region "$REGION" --stack-name "$STACK" \
  --query "Stacks[0].Outputs[?OutputKey=='ClusterName'].OutputValue" --output text)"
read -r -s -p "OpenAI API key: " KEY && echo
[[ "$KEY" == sk-* ]] || { echo "That doesn't look like an OpenAI key (they start with sk-)." >&2; exit 1; }
TMP="$(mktemp)"; trap 'rm -f "$TMP"' EXIT; chmod 600 "$TMP"; printf '%s' "$KEY" > "$TMP"
aws secretsmanager put-secret-value --region "$REGION" --secret-id "$ARN" --secret-string "file://$TMP" >/dev/null
aws ecs update-service --region "$REGION" --cluster "$CLUSTER" --service api --force-new-deployment >/dev/null
echo "Key stored. The co-pilot API is restarting with it (about 2 minutes)."
