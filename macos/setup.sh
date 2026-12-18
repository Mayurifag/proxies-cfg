#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."

source macos/common.sh

assert_root "$@"

phase() { echo "[$(date '+%H:%M:%S')] [setup] $*" >&2; }

render_plist() {
	local src="$1" dst="$2" root="$3"
	uv run --quiet python - "$src" "$dst" "$root" "$PATH" <<'PY'
from pathlib import Path
from sys import argv
from xml.sax.saxutils import escape

src, dst, root, path = argv[1:]
Path(dst).write_text(
    Path(src).read_text(encoding="utf-8")
    .replace("__REPO_ROOT__", escape(root))
    .replace("__PATH__", escape(path)),
    encoding="utf-8",
)
PY
}

if [[ ${1:-} == -Restart && -f "$SINGBOX_CONFIG" && -x "$SINGBOX_BIN" ]] &&
	launchctl print system/com.proxies-cfg.singbox >/dev/null 2>&1; then
	restart_proxy -Restart
	prefetch
	exit 0
fi

activate_proxy -Setup

phase 'install LaunchDaemons'
REPO_ROOT_ABS="$(pwd)"
for label in "${LABELS[@]}"; do
	src="macos/plists/$label.plist"
	dst="$LAUNCH_DAEMON_DIR/$label.plist"
	launchctl bootout "system/$label" 2>/dev/null || true
	rm -f "$dst"
	render_plist "$src" "$dst" "$REPO_ROOT_ABS"
	chown root:wheel "$dst"
	chmod 644 "$dst"
	plutil -lint "$dst" >/dev/null
	launchctl bootstrap system "$dst"
	phase "  installed $label"
done

phase 'wait for utun'
utun=$(wait_for_tun) || {
	ifconfig >&2
	launchctl print system/com.proxies-cfg.singbox 2>&1 | head -40 >&2
	echo "FAIL: TUN $TUN_INET not up in 15s" >&2
	exit 1
}
phase "TUN: $utun"

phase 'sync DNS resolver overrides'
sync_resolvers

deadline=$(($(date +%s) + 10))
while (($(date +%s) < deadline)); do
	netstat -rn -f inet | awk -v iface="$utun" '$NF == iface { found=1; exit } END { exit !found }' && break
	sleep 1
done

phase 'flush DNS'
flush_dns_cache

phase 'prefetch'
prefetch

echo "Setup complete. utun=$utun  pid=$(launchctl print system/com.proxies-cfg.singbox | awk '/pid =/ {print $3; exit}')"
