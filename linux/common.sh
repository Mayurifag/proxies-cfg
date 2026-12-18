#!/bin/bash
# Linux-specific helpers. Sourced after caller cd's to repo root.

source shared/runtime.sh

SERVICE_NAME=proxies-cfg-singbox

wait_for_tun() {
	local deadline=$((SECONDS + 15))
	while ((SECONDS < deadline)); do
		if systemctl is-active --quiet "$SERVICE_NAME" &&
			ip -o addr show | awk -v cidr="$TUN_INET/30" '$3 == "inet" && $4 == cidr { found=1 } END { exit !found }'; then
			return 0
		fi
		sleep 1
	done
	return 1
}

restart_service() {
	systemctl restart "$SERVICE_NAME" || return "$?"
	wait_for_tun || return 1
	if systemctl is-active --quiet systemd-resolved.service; then
		resolvectl flush-caches
	fi
}
