#!/bin/bash
# macOS-specific helpers. Sourced after caller cd's to repo root.

source shared/runtime.sh

LAUNCH_DAEMON_DIR=/Library/LaunchDaemons
RESOLVER_DIR=/etc/resolver
LABELS=(com.proxies-cfg.singbox com.proxies-cfg.geodata)

restart_service() {
	launchctl kickstart -k system/com.proxies-cfg.singbox &&
		wait_for_tun >/dev/null &&
		sync_resolvers && flush_dns_cache
}

proxy_is_running() {
	launchctl print system/com.proxies-cfg.singbox 2>/dev/null |
		awk '$1 == "state" && $2 == "=" && !seen++ {running = ($3 == "running")} END {exit !running}'
}

wait_for_tun() {
	local deadline=$((SECONDS + 15)) utun
	while ((SECONDS < deadline)); do
		utun=$(find_proxy_utun)
		if [[ -n "$utun" ]] && proxy_is_running; then
			echo "$utun"
			return 0
		fi
		sleep 1
	done
	return 1
}

find_proxy_utun() {
	ifconfig | awk -v ip="$TUN_INET" '
		/^[^[:space:]]/ { iface = $1; sub(/:$/, "", iface) }
		!found && iface ~ /^utun[0-9]+$/ && $1 == "inet" && $2 == ip { found = iface }
		END { if (found) print found }
	'
}

is_proxy_resolver() {
	local line
	[[ ! -L "$1" && -f "$1" ]] || return 1
	while IFS= read -r line || [[ -n "$line" ]]; do
		[[ "$line" == '# proxies-cfg' ]] && return 0
	done <"$1"
	return 1
}

remove_stale_resolvers() (
	local resolver keep=$'\n'"${1:-}"$'\n'
	local -a stale=()
	shopt -s dotglob
	for resolver in "$RESOLVER_DIR"/*; do
		[[ "$keep" == *$'\n'"${resolver##*/}"$'\n'* ]] && continue
		is_proxy_resolver "$resolver" && stale+=("$resolver")
	done
	((${#stale[@]} == 0)) || rm -f -- "${stale[@]}"
)

sync_resolvers() {
	local domains domain resolver expected current
	domains=$(jq -r '[.route.rules[] | select(.outbound and .outbound != "direct") | .domain_suffix[]?] | unique[]' "$SINGBOX_CONFIG") || return "$?"
	printf -v expected '# proxies-cfg\nnameserver %s\n' "$TUN_INET"
	mkdir -p "$RESOLVER_DIR" || return "$?"
	remove_stale_resolvers "$domains" || return "$?"
	while IFS= read -r domain; do
		[[ -n "$domain" && "$domain" != */* ]] || continue
		resolver="$RESOLVER_DIR/$domain"
		if [[ ! -L "$resolver" && -f "$resolver" ]] &&
			! IFS= read -r -d '' current <"$resolver" && [[ "$current" == "$expected" ]]; then
			continue
		fi
		if [[ -e "$resolver" || -L "$resolver" ]] && ! is_proxy_resolver "$resolver"; then
			echo "Warning: $resolver exists; leaving unchanged" >&2
			continue
		fi
		printf '%s' "$expected" >"$resolver" || return "$?"
	done <<<"$domains"
}

flush_dns_cache() {
	dscacheutil -flushcache && killall -HUP mDNSResponder
}

ensure_curl_http3() {
	local candidates=(/opt/homebrew/opt/curl/bin/curl /usr/local/opt/curl/bin/curl curl)
	for c in "${candidates[@]}"; do
		if command -v "$c" >/dev/null 2>&1 && "$c" --http3 -V >/dev/null 2>&1; then
			echo "$c"
			return 0
		fi
	done
	if command -v brew >/dev/null 2>&1; then
		brew install curl >&2
		local brewed=/opt/homebrew/opt/curl/bin/curl
		[[ -x "$brewed" ]] || brewed=/usr/local/opt/curl/bin/curl
		[[ -x "$brewed" ]] && echo "$brewed" && return 0
	fi
	echo "Error: no curl with HTTP/3 support found." >&2
	return 1
}
