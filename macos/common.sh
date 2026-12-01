#!/bin/bash
# macOS-specific helpers. Sourced after caller cd's to repo root.

source shared/runtime.sh

LAUNCH_DAEMON_DIR=/Library/LaunchDaemons
RESOLVER_DIR=/etc/resolver
LABELS=(com.proxies-cfg.singbox com.proxies-cfg.geodata)

restart_service=(launchctl kickstart -k system/com.proxies-cfg.singbox)

find_proxy_utun() {
	ifconfig | awk -v ip="$TUN_INET" '
		/^[^[:space:]]/ { iface = $1; sub(/:$/, "", iface) }
		!found && iface ~ /^utun[0-9]+$/ && $1 == "inet" && $2 == ip { found = iface }
		END { if (found) print found }
	'
}

is_proxy_resolver() {
	[[ ! -L "$1" && -f "$1" ]] && grep -qxF '# proxies-cfg' "$1"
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
