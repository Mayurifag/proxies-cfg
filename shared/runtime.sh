#!/bin/bash
source shared/common.sh
source shared/constants.sh
source shared/github.sh

RUNTIME_DIR="$OS_TAG/runtime"
SINGBOX_BIN="$RUNTIME_DIR/bin/sing-box"
SINGBOX_CONFIG="$RUNTIME_DIR/config.json"
SINGBOX_LOG="$RUNTIME_DIR/singbox.log"
RULE_SET_DIR="$RUNTIME_DIR/rule-sets"
GEODATA_DIR="$RUNTIME_DIR/geodata"
export RULE_SET_DIR GEODATA_DIR SINGBOX_LOG

print_proxy_config_status() {
	local input="$SINGBOX_CONFIG"
	[[ -f "$input" ]] || input=-n
	jq -er --argjson summary true -f shared/config_status.jq "$input"
}

prefetch() {
	curl -fsS --parallel --max-time 10 --write-out '%{stderr}  prefetch %{response_code}: %{url_effective}\n' \
		"${ALL_TEST_URLS[@]}" >/dev/null || echo 'Warning: prefetch failed' >&2
}

install_runtime() {
	local arch target destination=$1
	local -a args
	arch=$(uname -m)
	case "$OS_TAG/$arch" in
	macos/arm64) target=darwin-arm64 ;;
	macos/x86_64) target=darwin-amd64 ;;
	linux/aarch64) target=linux-arm64 ;;
	linux/x86_64) target=linux-amd64 ;;
	*)
		echo "Unsupported arch: $arch" >&2
		return 1
		;;
	esac
	PROXIES_CFG_MODE=${PROXIES_CFG_MODE:-$(resolve_proxy_mode)}
	export PROXIES_CFG_MODE
	args=(--install "$target" --destination "$destination")
	[[ "$PROXIES_CFG_MODE" == normal ]] || args+=(--skip-geodata)
	update_releases "${args[@]}"
}

restart_proxy() {
	if [[ $EUID -ne 0 ]]; then
		elevate_and_run activate_proxy "$@"
	else
		activate_proxy "$@"
	fi
}

activate_proxy() (
	set -euo pipefail
	operation=${1:-}
	mkdir -p "${SINGBOX_BIN%/*}"
	stage=$(mktemp -d "$RUNTIME_DIR/.restart.XXXXXX")
	activating=0
	finish_restart() {
		local status=$?
		trap - EXIT INT TERM
		if ((activating)); then
			echo 'Activation failed; restoring the previous proxy.' >&2
			for file in "${files[@]}"; do
				if [[ "$stage/old-${file##*/}" -ef "$file" ]]; then
					continue
				elif [[ -f "$stage/old-${file##*/}" ]]; then
					mv -f "$stage/old-${file##*/}" "$file"
				else
					rm -f "$file"
				fi
			done
			if [[ "$operation" != -Setup ]]; then
				restart_service || echo 'Error: the previous service could not be restarted.' >&2
			fi
		fi
		rm -rf "$stage"
		exit "$status"
	}
	trap finish_restart EXIT
	trap 'exit 130' INT
	trap 'exit 143' TERM
	files=("$SINGBOX_CONFIG")
	binary=$SINGBOX_BIN
	if [[ "$operation" == -Restart || "$operation" == -Setup ]]; then
		install_runtime "$stage"
		if [[ -x "$stage/sing-box" ]]; then
			binary="$stage/sing-box"
			files+=("$SINGBOX_BIN" "${SINGBOX_BIN%/*}/.version")
		fi
	fi
	candidate="$stage/config.json"
	bash "$OS_TAG/generate_config.sh" >"$candidate"
	chmod 600 "$candidate"
	"$binary" check -c "$candidate"
	if [[ -n "${SUDO_UID:-}" ]]; then
		chown "$SUDO_UID:${SUDO_GID:?}" "$candidate"
	fi
	for file in "${files[@]}"; do
		[[ ! -f "$file" ]] || ln "$file" "$stage/old-${file##*/}"
	done
	activating=1
	for file in "${files[@]}"; do
		mv -f "$stage/${file##*/}" "$file"
	done
	if [[ "$operation" != -Setup ]]; then
		restart_service
	fi
	activating=0
)
