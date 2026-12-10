#!/usr/bin/env bash
# Preview, deploy or destroy the AWS stack.
#
#   infra/cvr-infra.sh preview | up | destroy | output [name] | verify-zero
#   infra/cvr-infra.sh releases              what has been deployed, and what is live
#   infra/cvr-infra.sh rollback [revision]   go back to the previous (or a named) release
#   infra/cvr-infra.sh snapshot | snapshots  take a database snapshot now | list them
#
# A release is a git commit. `up` builds images tagged with it, runs database
# migrations, and waits until the new API reports that release. It refuses a
# checkout that does not contain the live release's commit; `rollback` is the way
# back, and CVR_ALLOW_OLDER=1 replaces the live release anyway.
#
# Before a release that changes a database schema, `up` first takes a snapshot of
# the database. CVR_SNAPSHOT=always or =never overrides that choice, and
# CVR_SNAPSHOT_KEEP (default 5) is how many of these snapshots are kept.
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
  # Optional custom domain, served from an existing Route 53 hosted zone.
  if [ -n "${CVR_DOMAIN:-}" ]; then
    : "${CVR_HOSTED_ZONE:?CVR_DOMAIN is set, so CVR_HOSTED_ZONE must be too}"
    pulumi config set cvr:domain "$CVR_DOMAIN"
    pulumi config set cvr:hostedZone "$CVR_HOSTED_ZONE"
  else
    pulumi config rm cvr:domain 2>/dev/null || true
    pulumi config rm cvr:hostedZone 2>/dev/null || true
  fi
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

# The release the service runs now, or nothing if there is none or it cannot be told.
live_release() {
  local found
  found="$(revision_release "$(service_field taskDefinition)" 2>/dev/null)" || found=""
  if [ "$found" != "None" ]; then echo "$found"; fi
}

# Prints why deploying the checked-out commit would take away commits that are
# live, or nothing if it contains the live release.
replaces_newer() {  # replaces_newer <live release>
  local sha="${1%%-*}"
  if ! git cat-file -e "${sha}^{commit}" 2>/dev/null; then
    echo "the live release's commit $sha is not in this checkout (git fetch, then try again)"
  elif ! git merge-base --is-ancestor "$sha" HEAD; then
    echo "this checkout lacks commits in the live release $1 (git log --oneline HEAD..$sha)"
  fi
}

# Stops `up` from replacing the live release with a checkout that lacks it, as an
# older checkout or another unmerged branch would. `rollback` is the way back.
# With `warn`, only reports what `up` would do.
check_contains_live() {  # check_contains_live [warn]
  local live why
  live="$(live_release)"
  if [ -z "$live" ]; then
    echo "note: cannot tell which release is live, so not checking this checkout contains it"
    return 0
  fi
  if [ "$live" != "${live%%-*}" ]; then
    echo "note: the live release $live was built from uncommitted files; only its commit is checked"
  fi
  why="$(replaces_newer "$live")"
  if [ -z "$why" ]; then return 0; fi
  if [ "${1:-}" = warn ]; then
    echo "warning: \`up\` would refuse: $why"
  elif [ "${CVR_ALLOW_OLDER:-}" = 1 ]; then
    echo "warning: $why; deploying anyway, as CVR_ALLOW_OLDER=1"
  else
    die "$why. To go back a release, use rollback; to replace it anyway, set CVR_ALLOW_OLDER=1"
  fi
}

# ---- database snapshots ----------------------------------------------------------
# Files whose change means a schema change: our migrations, and SkyPilot's version,
# since SkyPilot migrates its own tables when it is upgraded.
SCHEMA_PATHS=(../api/src/cvr_api/migrations/versions ../skypilot/Dockerfile)
SNAPSHOT_PREFIX="cvr-pre-"

db_instance() {  # prints the database's identifier, or nothing if there is none yet
  aws rds describe-db-instances --output text --query \
    'DBInstances[?starts_with(DBInstanceIdentifier, `cvr`)].DBInstanceIdentifier | [0]' |
    grep -v '^None$' || true
}

# Prints why a snapshot is needed before deploying the checked-out files, or
# nothing if it is not. When in doubt it asks for one.
snapshot_reason() {
  case "${CVR_SNAPSHOT:-auto}" in
    always) echo "CVR_SNAPSHOT=always"; return ;;
    never) return ;;
    auto) ;;
    *) die "CVR_SNAPSHOT must be auto, always or never" ;;
  esac
  local live sha
  live="$(live_release)"
  sha="${live%%-*}"
  if [ -z "$live" ]; then
    echo "cannot tell which release is live"
  elif [ "$live" != "$sha" ]; then
    echo "the live release was built from uncommitted files"
  elif ! git cat-file -e "${sha}^{commit}" 2>/dev/null; then
    echo "the live release's commit $sha is not in this checkout"
  elif ! git diff --quiet "$sha" -- "${SCHEMA_PATHS[@]}" ||
    [ -n "$(git status --porcelain -- "${SCHEMA_PATHS[@]}")" ]; then
    echo "migrations or SkyPilot's version changed since the live release $sha"
  fi
}

snapshots() {
  aws rds describe-db-snapshots --snapshot-type manual --output text --query \
    "sort_by(DBSnapshots[?starts_with(DBSnapshotIdentifier, \`$SNAPSHOT_PREFIX\`)], &SnapshotCreateTime)[].[DBSnapshotIdentifier,SnapshotCreateTime,Status]"
}

take_snapshot() {  # take_snapshot <release> <reason>
  local db id keep old
  db="$(db_instance)"
  [ -n "$db" ] || { echo "no database yet; nothing to snapshot"; return 0; }
  id="${SNAPSHOT_PREFIX}${1%%-*}-$(date -u +%Y%m%d%H%M%S)"
  echo "taking database snapshot $id ($2)"
  aws rds create-db-snapshot --db-instance-identifier "$db" --db-snapshot-identifier "$id" \
    --tags Key=project,Value=cvr >/dev/null
  aws rds wait db-snapshot-available --db-snapshot-identifier "$id"
  echo "snapshot $id is ready"
  keep="${CVR_SNAPSHOT_KEEP:-5}"
  local names count
  names="$(snapshots | awk '{print $1}')"   # oldest first
  count="$(printf '%s\n' "$names" | grep -c . || true)"
  [ "$count" -gt "$keep" ] || return 0
  for old in $(printf '%s\n' "$names" | head -n "$((count - keep))"); do
    echo "deleting old snapshot $old"
    aws rds delete-db-snapshot --db-snapshot-identifier "$old" >/dev/null
  done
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
  count "ECR repositories" "$(aws ecr describe-repositories \
    --query 'length(repositories[?starts_with(repositoryName, `cvr`)])' --output text)"
  count "Cognito user pools" "$(aws cognito-idp list-user-pools --max-results 60 \
    --query 'length(UserPools[?starts_with(Name, `cvr`)])' --output text)"
  echo "kept on purpose: the artifact bucket(s), the Pulumi state bucket and its KMS key"
  aws s3api list-buckets --query 'Buckets[?starts_with(Name, `cvr-`)].Name' --output text
  echo "kept on purpose: database snapshots (billed for storage until deleted with"
  echo "  aws rds delete-db-snapshot --db-snapshot-identifier <name>)"
  snapshots
}

cmd="${1:-}"; shift || true
case "$cmd" in
  preview)
    bootstrap_state; select_stack
    check_contains_live warn
    pulumi config set cvr:release "$(release_tag)"
    reason="$(snapshot_reason)"
    echo "database snapshot before deploying: ${reason:-not needed}"
    pulumi preview "$@" ;;
  up)
    bootstrap_state; select_stack
    check_contains_live
    release="$(release_tag)"
    pulumi config set cvr:release "$release"
    reason="$(snapshot_reason)"
    if [ -n "$reason" ]; then take_snapshot "$release" "$reason"; fi
    echo "deploying release $release"
    pulumi up --yes "$@"
    confirm_live "$release" ;;
  releases) select_stack >/dev/null; releases ;;
  rollback) select_stack >/dev/null; rollback "$@" ;;
  snapshot) take_snapshot "$(release_tag)" "asked for" ;;
  snapshots) snapshots ;;
  destroy) select_stack; pulumi destroy --yes "$@"; verify_zero ;;
  output) select_stack >/dev/null; pulumi stack output "$@" ;;
  verify-zero) verify_zero ;;
  *) die "usage: $0 preview | up | destroy | output [name] | verify-zero | releases | rollback [revision] | snapshot | snapshots" ;;
esac
