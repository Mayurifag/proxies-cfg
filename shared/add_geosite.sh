#!/bin/bash
# Cross-platform add-geosite core. Caller must cd to repo root, source platform
# common.sh (defines restart_proxy), and export RESTART_HOOK=restart_proxy.
set -euo pipefail

: "${RESTART_HOOK:?RESTART_HOOK must be set by caller}"

git_pull_if_clean

GEOSITE=${1:-${PROXIES_CFG_GEOSITE:-}}

[[ -n "$GEOSITE" ]] || read -rp 'Enter geosite (e.g. booking): ' GEOSITE

PROXY=$(select_proxy "${2:-${PROXIES_CFG_PROXY:-}}")

if [[ $EUID -ne 0 && (! -d "$RULE_SET_DIR" || ! -w "$RULE_SET_DIR") ]]; then
	elevate_and_run refresh_rule_sets "--geosite=$GEOSITE"
else
	refresh_rule_sets "--geosite=$GEOSITE"
fi
uv run --quiet python shared/proxies_conf.py add-geosite "$PROXY" "$GEOSITE" "$PROXIES_CONF"

git_commit_and_push "chore(routing): add geosite $GEOSITE to $PROXY"

"$RESTART_HOOK"
