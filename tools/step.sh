#!/usr/bin/env bash
# step.sh: run one command and keep a transcript of it.
#
# Usage: tools/step.sh <log_dir> <step_name> -- <cmd> [args...]
#
# Writes <log_dir>/NN-<step_name>.log, numbered so that a retry never
# overwrites an earlier attempt. The log has a header (step, UTC start, cwd,
# command), the command's combined stdout and stderr (also shown live), and a
# footer (UTC end, duration, exit code), also when interrupted by SIGTERM,
# SIGINT or SIGHUP. Exits with the command's exit code.
#
# The command line is written to the log verbatim, so never put a secret on it.
# Works with macOS's bash 3.2.

set -o pipefail

if [ $# -lt 4 ] || [ "$3" != "--" ]; then
  echo "usage: $0 <log_dir> <step_name> -- <cmd> [args...]" >&2
  exit 64
fi
log_dir=$1
name=$2
shift 3

mkdir -p "$log_dir" || exit 1
shopt -s nullglob
existing=("$log_dir"/*.log)
log=$(printf '%s/%02d-%s.log' "$log_dir" $(( ${#existing[@]} + 1 )) "$name")

start=$(date +%s)
{
  echo "# step: $name"
  echo "# start_utc: $(date -u +%Y-%m-%dT%H:%M:%SZ)"
  echo "# cwd: $PWD"
  echo "# cmd: $(printf '%q ' "$@")"
} > "$log"

# finish <exit_code> [note]: write the footer and a one-line summary.
finish() {
  {
    echo "# end_utc: $(date -u +%Y-%m-%dT%H:%M:%SZ)"
    echo "# duration_s: $(( $(date +%s) - start ))"
    [ -n "${2:-}" ] && echo "# note: $2"
    echo "# exit: $1"
  } >> "$log"
  echo "[step.sh] $name: exit $1${2:+ ($2)}, $(( $(date +%s) - start )) s, log $log" >&2
}
# A tool timeout or Ctrl-C must not leave a log without its footer.
trap 'finish 143 "interrupted by SIGTERM"; exit 143' TERM
trap 'finish 130 "interrupted by SIGINT"; exit 130' INT
trap 'finish 129 "interrupted by SIGHUP"; exit 129' HUP

"$@" 2>&1 | tee -a "$log"
rc=${PIPESTATUS[0]}
trap - TERM INT HUP
finish "$rc"
exit "$rc"
