#!/bin/bash
# Audits prerequisites + repo state. Cross-platform (Linux + macOS).
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1

ok=0
fail=0
section() { printf '\n== %s ==\n' "$1"; }

check() {
	local name="$1" fix="$2"
	shift 2
	if "$@" >/dev/null 2>&1; then
		printf '  ok    %s\n' "$name"
		ok=$((ok + 1))
	else
		printf '  FAIL  %s   → %s\n' "$name" "$fix"
		fail=$((fail + 1))
	fi
}

has_encryption_subkey() {
	gpg --list-secret-keys --with-colons |
		awk -F: '$1=="ssb" && $12 ~ /e/ {found=1} END{exit !found}'
}

check_outbounds() {
	uv run --quiet python shared/outbounds.py proxies.conf <secrets.json
}

section 'tools'
check 'jq present' 'install jq' command -v jq
check 'gpg present' 'install gnupg' command -v gpg
check 'git-crypt present' 'install git-crypt' command -v git-crypt
check 'gh present' 'install GitHub CLI' command -v gh
check 'uv present' 'curl -LsSf https://astral.sh/uv/install.sh | sh' command -v uv
check 'project Python runs' 'uv python install' uv run --quiet python --version

section 'gpg'
check 'GPG [E] subkey' 'gpg --edit-key <id> → addkey → encrypt-only' has_encryption_subkey

section 'repo state'
check 'unlocked: secrets.json' 'git-crypt unlock' jq -se 'length == 1 and map(objects) == .' secrets.json
check 'unlocked: proxies.conf' 'git-crypt unlock' uv run --quiet python shared/proxies_conf.py tags proxies.conf
check 'git-crypt status clean' 'git-crypt status -e' git-crypt status -e

section 'consistency'
check 'secrets covers proxies tags' 'add missing <tag>.sub_url or <tag>.uri to secrets.json' check_outbounds

section 'hooks'
check 'pre-commit hook installed' 'make install-hooks' test "$(git config --get core.hooksPath)" = .githooks

section 'lint'
check 'ruff check shared/' 'uv run ruff check --fix shared/' uv run ruff check shared/
check 'ruff format clean' 'uv run ruff format shared/' uv run ruff format --check shared/

printf '\ndoctor: %d ok, %d fail\n' "$ok" "$fail"
[[ $fail -eq 0 ]]
