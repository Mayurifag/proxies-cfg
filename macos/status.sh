#!/bin/bash
set -euo pipefail
if [[ $0 == */* ]]; then
	cd "${0%/*}/.."
else
	cd ..
fi

if [[ ${1:-} == --json ]]; then
	export PATH="$PATH:/opt/homebrew/bin:/usr/local/bin"
	if ! launchctl print system/com.proxies-cfg.singbox 2>/dev/null |
		awk '$1 == "state" && $2 == "=" && !seen++ { state = $3 } END { exit (state != "running") }'; then
		exec jq -cn --arg card off -f shared/config_status.jq
	fi
	jq -ces --arg card config -f shared/config_status.jq macos/runtime/config.json 2>/dev/null ||
		exec jq -cn --arg card unknown -f shared/config_status.jq
	exit
fi

source macos/common.sh
assert_root "$@"

print_proxy_config_status
echo

for label in "${LABELS[@]}"; do
	echo "=== $label ==="
	launchctl print "system/$label" 2>/dev/null | grep -E '^\s+(state|pid|last exit code)' || echo '  not loaded'
	echo
done

echo "=== processes ==="
pgrep -lx sing-box || echo '  sing-box not running'

echo "=== utun ==="
ifconfig | awk -v ip="$TUN_INET" '
    /^utun[0-9]+: / { iface=$1; sub(/:/,"",iface); next }
    $1 == "inet" && $2 == ip { print iface }
'
