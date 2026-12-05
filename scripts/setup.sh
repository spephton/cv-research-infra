#!/usr/bin/env bash
# Set up, or check, a working copy of cv-research-infra.
#
#   notebook/        clone of this repo's `notebook` branch (the team's Obsidian vault)
#   GPU-monitoring   symlink to your clone of Robi's repo
#
# Usage: scripts/setup.sh [path-to-your-GPU-monitoring-clone]
#
# Safe to re-run at the start of every session: it never deletes, moves or
# overwrites anything. See AGENTS.md, "How this setup works".
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$root"
remote_url="$(git remote get-url origin)"
fork_url="https://github.com/SNFowler/GPU-monitoring.git"
status=0

# 1. The notebook: a single-branch clone of `notebook`, so it holds notes only.
if [ -d notebook/.git ]; then
  if git -C notebook pull --rebase --quiet; then
    echo "notebook/        up to date with origin/notebook"
  else
    echo "notebook/        pull failed. Check 'git -C notebook status' (uncommitted changes or a conflict)." >&2
    status=1
  fi
elif [ -e notebook ]; then
  echo "notebook/        exists but is not a git checkout; leaving it alone." >&2
  status=1
else
  git clone --quiet --branch notebook --single-branch "$remote_url" notebook
  echo "notebook/        cloned. In Obsidian, use 'Open folder as vault' on $root/notebook"
fi

# 2. Robi's repo: linked rather than nested, so its history stays separate.
if [ -L GPU-monitoring ]; then
  if [ -d GPU-monitoring/ ]; then
    echo "GPU-monitoring   -> $(readlink GPU-monitoring)"
  else
    echo "GPU-monitoring   is a broken link to $(readlink GPU-monitoring)." >&2
    echo "                 Remove the link (rm GPU-monitoring) and re-run with the right path." >&2
    status=1
  fi
elif [ -e GPU-monitoring ]; then
  echo "GPU-monitoring   exists and is not a symlink; leaving it alone."
elif [ $# -ge 1 ]; then
  target="$(cd "$1" && pwd)"
  if ! git -C "$target" rev-parse --git-dir >/dev/null 2>&1; then
    echo "$target is not a git checkout." >&2
    exit 1
  fi
  ln -s "$target" GPU-monitoring
  echo "GPU-monitoring   -> $target"
else
  cat >&2 <<EOF
GPU-monitoring   not linked yet. Re-run with the path to your clone:
                   scripts/setup.sh /path/to/GPU-monitoring
                 No clone yet? This skips the 22.9 GB of LFS data:
                   GIT_LFS_SKIP_SMUDGE=1 git clone $fork_url ../GPU-monitoring
EOF
  status=1
fi

exit "$status"
