#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
source linux/common.sh

assert_root "$@"

stop_unit() {
	local unit="$1" load_state
	if systemctl stop "$unit" 2>/dev/null; then
		return 0
	fi
	load_state=$(systemctl show "$unit" --property=LoadState --value) || return "$?"
	if [[ "$load_state" != not-found ]]; then
		echo "Error: could not stop $unit." >&2
		return 1
	fi
}

stop_unit proxies-cfg-geodata.timer
stop_unit proxies-cfg-geodata.service
stop_unit "$SERVICE_NAME"
systemctl disable proxies-cfg-geodata.timer "$SERVICE_NAME" 2>/dev/null || true
rm -f "/etc/systemd/system/$SERVICE_NAME.service" \
	/etc/systemd/system/proxies-cfg-geodata.service \
	/etc/systemd/system/proxies-cfg-geodata.timer

systemctl daemon-reload

bash linux/ufw.sh remove

if systemctl is-active --quiet systemd-resolved.service; then
	resolvectl flush-caches
fi

echo '[teardown] complete'
