#!/bin/bash
set -euo pipefail

operation=$1
shift
git_pull_if_clean
if [[ "$operation" == add-geosite ]]; then
	value=${1:-${PROXIES_CFG_GEOSITE:-}}
	[[ -n "$value" ]] || read -rp 'Enter geosite (e.g. booking): ' value
else
	value=${1:-${PROXIES_CFG_DOMAIN:-}}
	[[ -n "$value" ]] || read -rp 'Enter domain (e.g. example.com): ' value
	value=$(format_domain "$value")
fi

editor=(uv run --quiet python shared/proxies_conf.py)
args=("$value")
if [[ "$operation" != remove-domain ]]; then
	proxy=${2:-${PROXIES_CFG_PROXY:-}}
	if [[ -z "$proxy" || "$proxy" =~ ^[0-9]+$ ]]; then
		proxy=$("${editor[@]}" select-tag "$PROXIES_CONF" "$proxy")
	fi
	args=("$proxy" "$value")
	if [[ "$operation" == add-geosite ]]; then
		if [[ $EUID -ne 0 && (! -d "$RULE_SET_DIR" || ! -w "$RULE_SET_DIR") ]]; then
			elevate_and_run refresh_rule_sets "--geosite=$value"
		else
			refresh_rule_sets "--geosite=$value"
		fi
	fi
fi
"${editor[@]}" "$operation" "${args[@]}" "$PROXIES_CONF"
git_commit_and_push "chore(routing): $operation"
restart_proxy
