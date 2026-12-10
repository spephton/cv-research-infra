#!/usr/bin/env bash
# Store a GPU provider's API key in the deployment, without the key appearing on
# screen, in shell history or in the process list.
#
#   scripts/set-skypilot-secret.sh vast              asks for the key; typing is hidden
#   scripts/set-skypilot-secret.sh vast --restart    also restarts the service to load it
#   scripts/set-skypilot-secret.sh --restart         only restarts; no key is asked for
#   pbpaste | scripts/set-skypilot-secret.sh runpod  takes the key from standard input
#
# The key goes to the encrypted parameter /cvr/<provider>-api-key in the deployment's
# AWS account. SkyPilot reads it only when its container starts, so a new key is not
# used until the service restarts: pass --restart, or deploy.
#
# One key serves the whole deployment: every user's jobs on that provider are billed
# to the key's account. Do not restart while a job is running; a restart during a job
# is untested.
#
# Uses the AWS profile, region and identity check from infra/.env when that file
# exists; otherwise AWS_PROFILE and AWS_REGION must be set.
set -euo pipefail

die() { echo "error: $*" >&2; exit 1; }
usage() { die "usage: $0 [runpod|vast] [--restart]"; }

provider=""
restart=no
for arg in "$@"; do
  case "$arg" in
    --restart) restart=yes ;;
    runpod | vast) [ -z "$provider" ] || usage; provider="$arg" ;;
    *) usage ;;
  esac
done
[ -n "$provider" ] || [ "$restart" = yes ] || usage

env_file="$(cd "$(dirname "$0")/.." && pwd)/infra/.env"
# shellcheck source=/dev/null  # infra/.env is per person and gitignored
if [ -f "$env_file" ]; then set -a; . "$env_file"; set +a; fi
: "${AWS_PROFILE:?set AWS_PROFILE, or fill in infra/.env}"
: "${AWS_REGION:?set AWS_REGION, or fill in infra/.env}"
export AWS_PROFILE AWS_REGION AWS_DEFAULT_REGION="$AWS_REGION"

have="$(aws sts get-caller-identity --query Arn --output text)" || die "not signed in to AWS"
if [ -n "${CVR_AWS_ACCOUNT_ID:-}" ] && [ -n "${CVR_AWS_USER:-}" ]; then
  want="arn:aws:iam::${CVR_AWS_ACCOUNT_ID}:user/${CVR_AWS_USER}"
  [ "$have" = "$want" ] || die "signed in as a different identity than infra/.env allows; refusing"
fi

store_key() {
  local param="/cvr/${provider}-api-key" before after key length
  # The stack creates the parameter. Refusing when it is absent stops a key being
  # written to the wrong account or region.
  version() {
    aws ssm describe-parameters --parameter-filters "Key=Name,Values=$param" \
      --query 'Parameters[0].Version' --output text
  }
  before="$(version)"
  [ "$before" != "None" ] || die "$param does not exist in $AWS_REGION; is the stack deployed here?"

  key=""
  if [ -t 0 ]; then
    printf 'Paste the %s API key and press Enter (it will not be shown): ' "$provider" >&2
    IFS= read -rs key || true
    echo >&2
  else
    key="$(cat)"
  fi
  key="${key//[[:space:]]/}"   # a pasted key often carries a newline or stray spaces
  [ -n "$key" ] || die "no key given; nothing was changed"
  [ "$key" != "unset" ] || die "\"unset\" is the placeholder for no key, not a key; nothing was changed"

  # The key reaches the AWS CLI on standard input. As an argument it would be visible
  # to every user of this machine in the process list. printf is part of the shell, so
  # it starts no process either.
  printf '%s' "$key" | aws ssm put-parameter --name "$param" --type SecureString --overwrite \
    --value file:///dev/stdin >/dev/null
  length="${#key}"
  unset key

  after="$(version)"
  [ "$after" != "$before" ] || die "$param is still at version $before; the key was not stored"
  echo "stored: $param is now version $after ($length characters)"
}

if [ -n "$provider" ]; then store_key; fi

if [ "$restart" = no ]; then
  echo "not in use yet: SkyPilot reads the key when it starts."
  echo "  when no job is running, run: $0 --restart"
  echo "  or deploy with infra/cvr-infra.sh up"
  exit 0
fi

cluster="$(aws ecs list-clusters --query 'clusterArns[?contains(@, `cvr`)] | [0]' --output text)"
[ "$cluster" != "None" ] || die "the key is stored, but no cvr ECS cluster was found to restart"
service="$(aws ecs list-services --cluster "$cluster" --query 'serviceArns[0]' --output text)"
[ "$service" != "None" ] || die "the key is stored, but the cluster has no service to restart"
echo "restarting the service (about 5 minutes)"
aws ecs update-service --cluster "$cluster" --service "$service" --force-new-deployment >/dev/null
aws ecs wait services-stable --cluster "$cluster" --services "$service"
echo "restarted: SkyPilot has started with the new key"
