#!/usr/bin/env bash
# Preview, deploy or destroy the AWS stack.
#
#   infra/cvr-infra.sh preview | up | destroy | output [name] | verify-zero
#   infra/cvr-infra.sh releases              what has been deployed, and what is live
#   infra/cvr-infra.sh rollback [revision]   go back to the previous (or a named) release
#
# A release is a git commit. `up` builds images tagged with it, runs database
# migrations, and waits until the new API reports that release.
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

# The commit being deployed. Uncommitted changes get a tag of their own, so an
# image tag always means one exact set of files.
release_tag() {
  local sha; sha="$(git rev-parse --short=12 HEAD)"
  if [ -n "$(git status --porcelain -- ..)" ]; then
    echo "${sha}-dirty-$(date -u +%Y%m%d%H%M%S)"
  else
    echo "$sha"
  fi
}

service_field() {  # service_field <jmespath>
  aws ecs describe-services --cluster "$(pulumi stack output ecs_cluster)" \
    --services "$(pulumi stack output ecs_service)" --query "services[0].$1" --output text
}

revision_release() {  # revision_release <task definition arn or family:revision>
  aws ecs describe-task-definition --task-definition "$1" --output text --query \
    'taskDefinition.containerDefinitions[?name==`api`]|[0].environment[?name==`CVR_VERSION`]|[0].value'
}

# Fails unless the API that answers at the public address reports this release.
confirm_live() {  # confirm_live <release>
  local url got; url="$(pulumi stack output url)"
  for _ in $(seq 30); do
    got="$(curl -fsS --max-time 10 "$url/healthz" 2>/dev/null |
      sed -n 's/.*"version" *: *"\([^"]*\)".*/\1/p')" || true
    if [ "$got" = "$1" ]; then echo "live: release $1 at $url"; return 0; fi
    sleep 5
  done
  die "expected release $1 at $url/healthz, got '${got:-no answer}'"
}

releases() {
  local family live arns
  family="$(pulumi stack output task_family)"
  live="$(service_field taskDefinition)"
  arns="$(aws ecs list-task-definitions --family-prefix "$family" --sort DESC --max-items 15 \
    --query 'taskDefinitionArns' --output text)"
  printf '%-10s %-40s %s\n' REVISION RELEASE ""
  for arn in $arns; do
    [ "$arn" = "None" ] && continue
    printf '%-10s %-40s %s\n' "${arn##*:}" "$(revision_release "$arn")" \
      "$([ "$arn" = "$live" ] && echo '<- live')"
  done
}

# Points the service at an earlier task definition. Nothing is rebuilt: the old
# revision still names its own images and settings. The database is not changed;
# migrations are written so the previous release works on the newer schema.
rollback() {
  local family live target
  family="$(pulumi stack output task_family)"
  live="$(service_field taskDefinition)"
  if [ -n "${1:-}" ]; then
    target="$family:$1"
  else
    target="$family:$(( ${live##*:} - 1 ))"
  fi
  local release; release="$(revision_release "$target")" || die "no such revision: $target"
  echo "moving the service from revision ${live##*:} to ${target##*:} (release $release)"
  aws ecs update-service --cluster "$(pulumi stack output ecs_cluster)" \
    --service "$(pulumi stack output ecs_service)" --task-definition "$target" >/dev/null
  aws ecs wait services-stable --cluster "$(pulumi stack output ecs_cluster)" \
    --services "$(pulumi stack output ecs_service)"
  confirm_live "$release"
  echo "note: the next \`up\` deploys the checked-out commit again"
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
  count "EFS filesystems" "$(aws efs describe-file-systems \
    --query 'length(FileSystems[?Tags[?Key==`project` && Value==`cvr`]])' --output text)"
  count "ECR repositories" "$(aws ecr describe-repositories \
    --query 'length(repositories[?starts_with(repositoryName, `cvr`)])' --output text)"
  count "Cognito user pools" "$(aws cognito-idp list-user-pools --max-results 60 \
    --query 'length(UserPools[?starts_with(Name, `cvr`)])' --output text)"
  echo "kept on purpose: the artifact bucket(s), the Pulumi state bucket and its KMS key"
  aws s3api list-buckets --query 'Buckets[?starts_with(Name, `cvr-`)].Name' --output text
}

cmd="${1:-}"; shift || true
case "$cmd" in
  preview)
    bootstrap_state; select_stack
    pulumi config set cvr:release "$(release_tag)"
    pulumi preview "$@" ;;
  up)
    bootstrap_state; select_stack
    release="$(release_tag)"
    pulumi config set cvr:release "$release"
    echo "deploying release $release"
    pulumi up --yes "$@"
    confirm_live "$release" ;;
  releases) select_stack >/dev/null; releases ;;
  rollback) select_stack >/dev/null; rollback "$@" ;;
  destroy) select_stack; pulumi destroy --yes "$@"; verify_zero ;;
  output) select_stack >/dev/null; pulumi stack output "$@" ;;
  verify-zero) verify_zero ;;
  *) die "usage: $0 preview | up | destroy | output [name] | verify-zero | releases | rollback [revision]" ;;
esac
