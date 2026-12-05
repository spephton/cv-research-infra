#!/usr/bin/env bash
# Create a sign-in for a person:  infra/add-user.sh <username>
# There is no self sign-up. The one-time password is put in the macOS Keychain,
# not printed; the person is made to choose a new one at first sign-in.
set -euo pipefail
cd "$(dirname "$0")"
user="${1:?usage: add-user.sh <username>}"
pool="$(./cvr-infra.sh output user_pool_id)"
set -a; . ./.env; set +a
export AWS_PROFILE AWS_REGION AWS_DEFAULT_REGION="$AWS_REGION"
password="$(LC_ALL=C tr -dc 'A-Za-z0-9' </dev/urandom | head -c 20)aA1!"
aws cognito-idp admin-create-user --user-pool-id "$pool" --username "$user" \
  --temporary-password "$password" --message-action SUPPRESS >/dev/null
security add-generic-password -U -s cvr-signin -a "$user" -w "$password"
echo "created '$user'. One-time password (valid 7 days) is in the Keychain:"
echo "  security find-generic-password -s cvr-signin -a $user -w"
