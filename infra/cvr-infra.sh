#!/usr/bin/env bash
# Preview, deploy or destroy the AWS stack.
#
#   infra/cvr-infra.sh preview | up | destroy | output [name] | verify-zero
#
# Refuses to do anything unless the signed-in AWS identity is exactly the account
# and IAM user named in infra/.env (see .env.example). Pulumi state goes to an S3
# bucket in that account, encrypted with a KMS key; neither is part of the stack.
set -euo pipefail
cd "$(dirname "$0")"

die() { echo "error: $*" >&2; exit 1; }

[ -f .env ] || die "infra/.env is missing; copy .env.example and fill it in"
set -a; . ./.env; set +a
: "${CVR_AWS_ACCOUNT_ID:?}" "${CVR_AWS_USER:?}" "${AWS_PROFILE:?}" "${AWS_REGION:?}"
export AWS_PROFILE AWS_REGION AWS_DEFAULT_REGION="$AWS_REGION"

want="arn:aws:iam::${CVR_AWS_ACCOUNT_ID}:user/${CVR_AWS_USER}"
have="$(aws sts get-caller-identity --query Arn --output text)" || die "not signed in to AWS"
[ "$have" = "$want" ] || die "signed in as a different identity than infra/.env allows; refusing"

STACK="${CVR_STACK:-dev}"
STATE_BUCKET="cvr-pulumi-state-${CVR_AWS_ACCOUNT_ID}-${AWS_REGION}"
KMS_ALIAS="alias/cvr-pulumi"

bootstrap_state() {
  if ! aws s3api head-bucket --bucket "$STATE_BUCKET" 2>/dev/null; then
    echo "creating state bucket" >&2
    aws s3api create-bucket --bucket "$STATE_BUCKET" \
      --create-bucket-configuration "LocationConstraint=$AWS_REGION" >/dev/null
    aws s3api put-bucket-versioning --bucket "$STATE_BUCKET" \
      --versioning-configuration Status=Enabled
    aws s3api put-public-access-block --bucket "$STATE_BUCKET" --public-access-block-configuration \
      BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true
  fi
  if ! aws kms describe-key --key-id "$KMS_ALIAS" >/dev/null 2>&1; then
    echo "creating state encryption key" >&2
    key_id="$(aws kms create-key --description "cvr Pulumi secrets" \
      --query KeyMetadata.KeyId --output text)"
    aws kms create-alias --alias-name "$KMS_ALIAS" --target-key-id "$key_id"
  fi
}

select_stack() {
  export PULUMI_BACKEND_URL="s3://${STATE_BUCKET}?region=${AWS_REGION}&awssdk=v2"
  pulumi stack select "$STACK" 2>/dev/null ||
    pulumi stack init "$STACK" --secrets-provider "awskms://${KMS_ALIAS}?region=${AWS_REGION}"
  pulumi config set aws:region "$AWS_REGION"
  pulumi config set aws:profile "$AWS_PROFILE"
  pulumi config set --path 'aws:allowedAccountIds[0]' "$CVR_AWS_ACCOUNT_ID"
  pulumi config set cvr:accountId "$CVR_AWS_ACCOUNT_ID"
  pulumi config set cvr:iamUser "$CVR_AWS_USER"
}

# Everything this stack can leave running that costs money, counted by tag or name.
verify_zero() {
  echo "resources still present (all should be 0 after destroy):"
  count() { printf '  %-28s %s\n' "$1" "$2"; }
  count "ECS services" "$(aws ecs list-clusters --query 'clusterArns[?contains(@, `cvr`)]' --output text |
    wc -w | tr -d ' ')"
  count "RDS instances" "$(aws rds describe-db-instances \
    --query 'length(DBInstances[?starts_with(DBInstanceIdentifier, `cvr`)])' --output text)"
  count "load balancers" "$(aws elbv2 describe-load-balancers \
    --query 'length(LoadBalancers[?starts_with(LoadBalancerName, `cvr`)])' --output text)"
  count "CloudFront distributions" "$(aws cloudfront list-distributions \
    --query 'length(DistributionList.Items[?Comment==`cvr research platform`] || `[]`)' --output text)"
  count "VPCs" "$(aws ec2 describe-vpcs --filters Name=tag:project,Values=cvr \
    --query 'length(Vpcs)' --output text)"
  count "ECR repositories" "$(aws ecr describe-repositories \
    --query 'length(repositories[?starts_with(repositoryName, `cvr`)])' --output text)"
  count "Cognito user pools" "$(aws cognito-idp list-user-pools --max-results 60 \
    --query 'length(UserPools[?starts_with(Name, `cvr`)])' --output text)"
  echo "kept on purpose: the artifact bucket(s), the Pulumi state bucket and its KMS key"
  aws s3api list-buckets --query 'Buckets[?starts_with(Name, `cvr-`)].Name' --output text
}

cmd="${1:-}"; shift || true
case "$cmd" in
  preview) bootstrap_state; select_stack; pulumi preview "$@" ;;
  up) bootstrap_state; select_stack; pulumi up --yes "$@" ;;
  destroy) select_stack; pulumi destroy --yes "$@"; verify_zero ;;
  output) select_stack >/dev/null; pulumi stack output "$@" ;;
  verify-zero) verify_zero ;;
  *) die "usage: $0 preview | up | destroy | output [name] | verify-zero" ;;
esac
