#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."

source linux/common.sh

assert_root "$@"

command -v uv >/dev/null || {
	echo 'Error: uv required (https://astral.sh/uv).' >&2
	exit 1
}

systemd_quote() {
	local s="$1"
	s=${s//%/%%}
	s=${s//\\/\\\\}
	s=${s//\"/\\\"}
	printf '"%s"' "$s"
}

if [[ ${1:-} == -Restart && -f "$SINGBOX_CONFIG" && -x "$SINGBOX_BIN" ]] && systemctl is-active --quiet "$SERVICE_NAME"; then
	restart_proxy -Restart
	prefetch
	exit 0
fi

activate_proxy -Setup
bash linux/ufw.sh install

echo "[setup] install systemd unit ($SERVICE_NAME)"
SINGBOX_BIN_ABS=$(systemd_quote "$(pwd)/$SINGBOX_BIN")
SINGBOX_CONFIG_ABS=$(systemd_quote "$(pwd)/$SINGBOX_CONFIG")
# WorkingDirectory does not unquote its value; only escape systemd specifiers.
REPO_ROOT_SYSTEMD=${PWD//%/%%}
# shortcut: versioned tool paths are captured; regenerate the unit after tool upgrades.
GEODATA_PATH_SYSTEMD=$(systemd_quote "PATH=$PATH")
tee "/etc/systemd/system/$SERVICE_NAME.service" >/dev/null <<EOF
[Unit]
Description=proxies-cfg sing-box-extended TUN proxy
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
ExecStart=$SINGBOX_BIN_ABS run -c $SINGBOX_CONFIG_ABS
Restart=on-failure
RestartSec=5
AmbientCapabilities=CAP_NET_ADMIN CAP_NET_BIND_SERVICE CAP_DAC_READ_SEARCH
CapabilityBoundingSet=CAP_NET_ADMIN CAP_NET_BIND_SERVICE CAP_DAC_READ_SEARCH
NoNewPrivileges=true
LimitNOFILE=1048576

[Install]
WantedBy=multi-user.target
EOF

tee /etc/systemd/system/proxies-cfg-geodata.service >/dev/null <<EOF
[Unit]
Description=proxies-cfg daily geodata refresh
After=network-online.target

[Service]
Type=oneshot
WorkingDirectory=$REPO_ROOT_SYSTEMD
Environment=$GEODATA_PATH_SYSTEMD
ExecStart=/bin/bash linux/update_geodata.sh
EOF

tee /etc/systemd/system/proxies-cfg-geodata.timer >/dev/null <<'EOF'
[Unit]
Description=proxies-cfg daily geodata refresh

[Timer]
OnCalendar=daily
Persistent=true

[Install]
WantedBy=timers.target
EOF

systemctl daemon-reload
systemctl enable "$SERVICE_NAME"
systemctl restart "$SERVICE_NAME"
systemctl enable --now proxies-cfg-geodata.timer

wait_for_tun || {
	systemctl status "$SERVICE_NAME" --no-pager >&2
	journalctl -u "$SERVICE_NAME" --no-pager -n 50 >&2
	echo "FAIL: TUN $TUN_INET not up in 15s" >&2
	exit 1
}

resolvectl flush-caches 2>/dev/null || true

prefetch

echo "[setup] complete. service=$SERVICE_NAME"
