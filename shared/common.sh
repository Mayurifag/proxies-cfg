#!/bin/bash
# Sourced by every bash script. Caller must `cd` to the repo root first.

PROXIES_CONF=proxies.conf
SECRETS_FILE=secrets.json
export PROXIES_CONF SECRETS_FILE

resolve_proxy_mode() {
	if [[ -f "$SINGBOX_CONFIG" ]]; then
		jq -er -f shared/config_status.jq "$SINGBOX_CONFIG"
	else
		echo normal
	fi
}

ensure_unlocked() {
	local f
	for f in "$SECRETS_FILE" "$PROXIES_CONF"; do
		[[ -f "$f" ]] || continue
		# \0GITCRYPT\0 magic = 10 bytes. Bash strips embedded nulls,
		# so match the printable middle via grep -aF.
		head -c10 "$f" 2>/dev/null | grep -aqF GITCRYPT || continue
		command -v git-crypt >/dev/null || {
			echo "Error: $f is git-crypt-locked and git-crypt is not installed." >&2
			exit 1
		}
		echo "[common] git-crypt locked → running 'git-crypt unlock'" >&2
		git-crypt unlock || {
			echo "Error: 'git-crypt unlock' failed (working tree dirty? gpg agent?)." >&2
			exit 1
		}
		return 0
	done
}

# Skip under sudo re-exec: user side already unlocked, and the gpg-agent
# socket is not reliably available to root.
[[ $EUID -eq 0 ]] || ensure_unlocked

run_as_root() (
	set -o pipefail
	if ! command -v kpxc-cli >/dev/null; then
		sudo env "PATH=$PATH" "$@"
		exit $?
	fi
	set +ax
	unset sudo_password
	sudo_password=$(
		kpxc-cli show https://sudo.invalid/ -j -p |
			jq -ser 'if length == 1 and (.[0].password | type == "string" and length > 0)
			         then .[0].password else error("Expected one KeePassXC sudo entry") end'
	) || exit "$?"
	printf '%s\n' "$sudo_password" |
		sudo -S -k -p '' /bin/bash -c 'exec /usr/bin/env "$@" </dev/null' bash "PATH=$PATH" "$@"
)

assert_root() {
	if [[ $EUID -ne 0 ]]; then
		run_as_root "PROXIES_CFG_MODE=${PROXIES_CFG_MODE:-}" bash "$PWD/${OS_TAG:?}/${0##*/}" "$@"
		exit $?
	fi
}

elevate_and_run() {
	local fn="$1"
	shift
	[[ "$fn" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]] || {
		echo "Error: invalid function name: $fn" >&2
		exit 1
	}
	run_as_root "REPO_ROOT=$PWD" "OS_COMMON=${OS_COMMON:?}" "FUNC=$fn" bash -c 'cd "$REPO_ROOT" && source "$OS_COMMON" && "$FUNC" "$@"' bash "$@"
}

generate_singbox_config() (
	mkdir -p "$RUNTIME_DIR" || exit "$?"
	temporary=$(mktemp "$SINGBOX_CONFIG.XXXXXX") || exit "$?"
	trap 'rm -f "$temporary"' EXIT
	trap 'exit 130' INT
	trap 'exit 143' TERM
	bash "$GENERATE_CONFIG" >"$temporary" || exit "$?"
	"$SINGBOX_BIN" check -c "$temporary" || exit "$?"
	if [[ -n "${SUDO_UID:-}" ]]; then
		chown "$SUDO_UID:${SUDO_GID:?}" "$temporary" || exit "$?"
	fi
	mv -f "$temporary" "$SINGBOX_CONFIG"
)

refresh_rule_sets() {
	: "${GEODATA_DIR:?}" "${RULE_SET_DIR:?}"
	uv run --quiet python shared/extract_rule_sets.py "$GEODATA_DIR/sing-box.zip" "$RULE_SET_DIR" "$PROXIES_CONF" --binary "$SINGBOX_BIN" "$@"
}

git_pull_if_clean() {
	[[ -n "${NO_GIT:-}" ]] && return 0
	if ! git diff --quiet -- "$PROXIES_CONF" || ! git diff --cached --quiet -- "$PROXIES_CONF"; then
		echo "Error: cannot auto-commit $PROXIES_CONF with existing changes or an unreadable Git state." >&2
		return 1
	fi
	local branch default unpushed
	branch=$(git rev-parse --abbrev-ref HEAD 2>/dev/null) || return 0
	default=$(git symbolic-ref --short refs/remotes/origin/HEAD 2>/dev/null) || return 0
	if [[ "origin/$branch" == "$default" ]]; then
		git diff --quiet || return 0
		git diff --cached --quiet || return 0
		unpushed=$(git rev-list -1 "origin/$branch..HEAD" 2>/dev/null) || return 0
		if [[ -z "$unpushed" ]]; then
			git pull --ff-only
		fi
	fi
}

git_commit_and_push() {
	[[ -n "${NO_GIT:-}" ]] && return 0
	local status
	if git diff --quiet HEAD -- "$PROXIES_CONF"; then
		return 0
	else
		status=$?
		[[ "$status" -eq 1 ]] || return "$status"
	fi
	git add "$PROXIES_CONF" &&
		git commit -m "$1" -- "$PROXIES_CONF" &&
		git push
}
