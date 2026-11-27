#!/bin/bash
# Cross-platform add-domain core. Caller must cd to repo root, source platform
# common.sh (defines restart_proxy), and export RESTART_HOOK=restart_proxy.
set -euo pipefail

: "${RESTART_HOOK:?RESTART_HOOK must be set by caller}"

git_pull_if_clean

DOMAIN=${1:-${PROXIES_CFG_DOMAIN:-}}

[[ -n "$DOMAIN" ]] || read -rp 'Enter domain (e.g. example.com): ' DOMAIN
DOMAIN=$(format_domain "$DOMAIN")

PROXY=$(select_proxy "${2:-${PROXIES_CFG_PROXY:-}}")

uv run --quiet python shared/proxies_conf.py add-domain "$PROXY" "$DOMAIN" "$PROXIES_CONF"
git_commit_and_push "chore(routing): add $DOMAIN to $PROXY"

"$RESTART_HOOK"
