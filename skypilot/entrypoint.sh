#!/bin/sh
# Starts the SkyPilot API server inside the deployment.
# Provider keys arrive as environment variables (from the secret store) and are
# written where SkyPilot's provider plugins read them. "unset" means not provided.
set -eu

if [ -n "${RUNPOD_API_KEY:-}" ] && [ "$RUNPOD_API_KEY" != "unset" ]; then
  mkdir -p "$HOME/.runpod"
  umask 077
  printf '[default]\napi_key = "%s"\n' "$RUNPOD_API_KEY" > "$HOME/.runpod/config.toml"
fi
if [ -n "${VAST_API_KEY:-}" ] && [ "$VAST_API_KEY" != "unset" ]; then
  mkdir -p "$HOME/.config/vastai"
  umask 077
  printf '%s' "$VAST_API_KEY" > "$HOME/.config/vastai/vast_api_key"
fi
unset RUNPOD_API_KEY VAST_API_KEY

# ~/.sky is a shared network filesystem in the deployment. SkyPilot's request
# database is SQLite in write-ahead-log mode, which is not safe on a network
# filesystem, so that one directory stays on this container's own disk. Its
# contents (requests in flight and their logs) do not outlive the server anyway.
mkdir -p "$HOME/.sky" /var/lib/cvr-skypilot/api_server
if [ ! -L "$HOME/.sky/api_server" ]; then
  rm -rf "$HOME/.sky/api_server"
  ln -s /var/lib/cvr-skypilot/api_server "$HOME/.sky/api_server"
fi

exec sky api start --deploy --foreground
