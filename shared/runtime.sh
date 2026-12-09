#!/bin/bash
source shared/common.sh
source shared/constants.sh

RUNTIME_DIR="$OS_TAG/runtime"
SINGBOX_BIN="$RUNTIME_DIR/bin/sing-box"
SINGBOX_CONFIG="$RUNTIME_DIR/config.json"
SINGBOX_LOG="$RUNTIME_DIR/singbox.log"
RULE_SET_DIR="$RUNTIME_DIR/rule-sets"
GEODATA_DIR="$RUNTIME_DIR/geodata"
GENERATE_CONFIG="$OS_TAG/generate_config.sh"
export RULE_SET_DIR GEODATA_DIR SINGBOX_LOG

print_proxy_config_status() {
	local input="$SINGBOX_CONFIG"
	[[ -f "$input" ]] || input=-n
	jq -er --argjson summary true -f shared/config_status.jq "$input"
}

prepare_runtime() {
	local arch
	arch=$(uname -m)
	case "$OS_TAG/$arch" in
	macos/arm64) SINGBOX_ARCH=darwin-arm64 ;;
	macos/x86_64) SINGBOX_ARCH=darwin-amd64 ;;
	linux/aarch64) SINGBOX_ARCH=linux-arm64 ;;
	linux/x86_64) SINGBOX_ARCH=linux-amd64 ;;
	*)
		echo "Unsupported arch: $arch" >&2
		return 1
		;;
	esac
	export SINGBOX_ARCH SINGBOX_BIN RUNTIME_DIR
	mkdir -p "$RULE_SET_DIR" "$GEODATA_DIR"
	bash shared/install_singbox.sh
	PROXIES_CFG_MODE=${PROXIES_CFG_MODE:-$(resolve_proxy_mode)}
	export PROXIES_CFG_MODE
	if [[ "$PROXIES_CFG_MODE" == normal ]]; then
		bash "$OS_TAG/update_geodata.sh"
	fi
	generate_singbox_config
}

restart_proxy() {
	if [[ $EUID -ne 0 ]]; then
		elevate_and_run restart_proxy
		return $?
	fi
	generate_singbox_config || return "$?"
	"${restart_service[@]}"
}
