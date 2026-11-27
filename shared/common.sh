#!/bin/bash
# Sourced by every bash script. Caller must `cd` to the repo root first.

PROXIES_CONF=proxies.conf
SECRETS_FILE=secrets.json
export PROXIES_CONF SECRETS_FILE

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

format_domain() {
	local d="$1"
	d="${d#domain:}"
	d="${d#http://}"
	d="${d#https://}"
	echo "${d%%/*}"
}

select_proxy() {
	local input="$1" output tag i number interactive=
	# The editor validates exact tag names in the same pass that applies the edit.
	if [[ -n "$input" && ! "$input" =~ ^[0-9]+$ ]]; then
		printf '%s\n' "$input"
		return 0
	fi
	local -a tags=()
	output=$(uv run --quiet python shared/proxies_conf.py tags "$PROXIES_CONF") || return "$?"
	if [[ -z "$output" ]]; then
		echo "Error: no proxy tags in $PROXIES_CONF." >&2
		return 1
	fi
	while IFS= read -r tag; do tags+=("$tag"); done <<<"$output"

	if [[ -z "$input" ]]; then
		interactive=1
		echo 'Available proxy tags:' >&2
		for i in "${!tags[@]}"; do printf '%s) %s\n' "$((i + 1))" "${tags[i]}" >&2; done
	fi
	while true; do
		if [[ -n "$interactive" ]]; then
			read -rp "Select proxy by number (1-${#tags[@]}): " input || return 1
		fi
		for i in "${!tags[@]}"; do
			number=$((i + 1))
			if [[ "$input" =~ ^0*$number$ || (-z "$interactive" && "$input" == "${tags[i]}") ]]; then
				printf '%s\n' "${tags[i]}"
				return 0
			fi
		done
		if [[ -z "$interactive" ]]; then
			echo "Error: invalid proxy: $input" >&2
			return 1
		fi
		echo 'Invalid selection.' >&2
	done
}

read_secret() {
	local key="$1"
	[[ -f "$SECRETS_FILE" ]] || {
		echo "Error: $SECRETS_FILE missing — run 'git-crypt unlock'." >&2
		exit 1
	}
	command -v jq >/dev/null || {
		echo 'Error: jq required.' >&2
		exit 1
	}
	jq -er --arg k "$key" '.[$k]' "$SECRETS_FILE"
}

assert_root() {
	if [[ $EUID -ne 0 ]]; then
		: "${OS_TAG:?}" "${SUDO_KEY:?}"
		echo "[$OS_TAG] re-exec under sudo (using $SUDO_KEY from $SECRETS_FILE)" >&2
		local pw script="$PWD/$OS_TAG/${0##*/}"
		pw=$(read_secret "$SUDO_KEY") || exit "$?"
		printf '%s\n' "$pw" | sudo -S -k -p '' env "PATH=$PATH" bash "$script" "$@"
		exit $?
	fi
}

elevate_and_run() {
	: "${SUDO_KEY:?}" "${OS_COMMON:?}"
	local pw fn
	fn="$1"
	shift
	[[ "$fn" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]] || {
		echo "Error: invalid function name: $fn" >&2
		exit 1
	}
	pw=$(read_secret "$SUDO_KEY") || return "$?"
	printf '%s\n' "$pw" | sudo -S -k -p '' env "PATH=$PATH" "REPO_ROOT=$PWD" "OS_COMMON=$OS_COMMON" "FUNC=$fn" bash -c 'cd "$REPO_ROOT" && source "$OS_COMMON" && "$FUNC" "$@"' bash "$@"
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
	uv run --quiet python shared/extract_rule_sets.py "$GEODATA_DIR/sing-box.zip" "$RULE_SET_DIR" "$PROXIES_CONF" "$@"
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
