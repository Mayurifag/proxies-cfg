#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."

source macos/common.sh
assert_root "$@"

for label in "${LABELS[@]}"; do
	if launchctl bootout "system/$label" 2>/dev/null; then
		echo "[teardown] booted out $label"
	elif launchctl print "system/$label" >/dev/null 2>&1; then
		echo "Error: could not unload $label." >&2
		exit 1
	fi
	rm -f "$LAUNCH_DAEMON_DIR/$label.plist"
done

for resolver in "$RESOLVER_DIR"/*; do
	if is_proxy_resolver "$resolver"; then
		rm -f "$resolver"
	fi
done

deadline=$(($(date +%s) + 5))
while (($(date +%s) < deadline)); do
	utun=$(find_proxy_utun)
	[[ -n "$utun" ]] || break
	sleep 1
done

dirty=()
utun=$(find_proxy_utun)
[[ -n "$utun" ]] && dirty+=("$utun with $TUN_INET still present")
for label in "${LABELS[@]}"; do
	[[ -f "$LAUNCH_DAEMON_DIR/$label.plist" ]] && dirty+=("plist $label")
	launchctl print "system/$label" >/dev/null 2>&1 && dirty+=("job $label still loaded")
done

if ! flush_dns_cache; then
	dirty+=('could not flush the macOS DNS cache')
fi

if ((${#dirty[@]} == 0)); then
	echo 'Teardown complete.'
	exit 0
fi
printf 'Teardown incomplete:\n'
printf '  - %s\n' "${dirty[@]}"
exit 1
