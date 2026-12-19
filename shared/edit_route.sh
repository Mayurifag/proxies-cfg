#!/bin/bash
set -euo pipefail

operation=$1
shift
git_pull_if_clean
stage=$(mktemp -d .route.XXXXXX)
restore_route() {
	local status=$?
	trap - EXIT INT TERM
	if [[ ! -e "$stage/candidate" && -f "$stage/edited" ]] && cmp -s "$stage/edited" "$PROXIES_CONF"; then
		mv -f "$stage/proxies.conf" "$PROXIES_CONF"
	fi
	rm -rf "$stage"
	exit "$status"
}
trap restore_route EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
cp -p "$PROXIES_CONF" "$stage/proxies.conf"
ln "$stage/proxies.conf" "$stage/candidate"

if [[ "$operation" == add-geosite ]]; then
	value=${1:-${PROXIES_CFG_GEOSITE:-}}
	[[ -n "$value" ]] || read -rp 'Enter geosite (e.g. booking): ' value
else
	value=${1:-${PROXIES_CFG_DOMAIN:-}}
	[[ -n "$value" ]] || read -rp 'Enter domain (e.g. example.com): ' value
fi

editor=(uv run --quiet python shared/proxies_conf.py)
args=("$value")
if [[ "$operation" != remove-domain ]]; then
	proxy=${2:-${PROXIES_CFG_PROXY:-}}
	if [[ -z "$proxy" || "$proxy" =~ ^[0-9]+$ ]]; then
		proxy=$("${editor[@]}" select-tag "$stage/candidate" "$proxy")
	fi
	args=("$proxy" "$value")
fi

result=$("${editor[@]}" "$operation" "${args[@]}" "$stage/candidate")
if [[ "$stage/proxies.conf" -ef "$stage/candidate" ]]; then
	printf '%s\n' "$result"
	exit 0
fi
if [[ "$operation" == add-geosite ]]; then
	if [[ $EUID -ne 0 && ! -w "$RULE_SET_DIR" ]]; then
		elevate_and_run refresh_rule_sets "$stage/candidate"
	else
		refresh_rule_sets "$stage/candidate"
	fi
fi
cp "$stage/candidate" "$stage/edited"
cmp -s "$stage/proxies.conf" "$PROXIES_CONF" || {
	echo 'Error: routing changed during the edit.' >&2
	exit 1
}
mv -f "$stage/candidate" "$PROXIES_CONF"
restart_proxy
cmp -s "$stage/edited" "$PROXIES_CONF" || {
	echo 'Error: routing changed during restart; skipping auto-commit.' >&2
	exit 1
}
trap - EXIT INT TERM
rm -rf "$stage"
printf '%s\n' "$result"
git_commit_and_push "chore(routing): $operation"
