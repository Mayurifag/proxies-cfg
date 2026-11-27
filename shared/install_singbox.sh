#!/bin/bash
# Resolve latest sing-box-extended release, download + extract if not current.
# Caller must `cd` to repo root, source platform common.sh, and export:
#   SINGBOX_ARCH (e.g. linux-amd64, darwin-arm64)
# Offline (GitHub unreachable): reuse existing binary if present, else fail.
# After return: $SINGBOX_BIN exists and is executable.
set -euo pipefail
source shared/constants.sh
source shared/github.sh

: "${SINGBOX_ARCH:?}" "${SINGBOX_BIN:?}" "${RUNTIME_DIR:?}"

extract_dir=$(dirname "$SINGBOX_BIN")
sentinel="$extract_dir/.version"
mkdir -p "$extract_dir" "$RUNTIME_DIR"

tag=""
if github_connect; then
	tag=$(github_latest_tag "$SINGBOX_REPO" || true)
fi
resolved=${tag#v}

current=""
[[ -f "$sentinel" ]] && current=$(<"$sentinel")

use_local() {
	if [[ -x "$SINGBOX_BIN" ]]; then
		echo "[install_singbox] $1; using local ${current:-binary}" >&2
		return 0
	fi
	echo "[install_singbox] $1 and no local binary" >&2
	return 1
}

if [[ -z "$resolved" ]]; then
	use_local 'GitHub release lookup failed'
	exit 0
fi

if [[ -x "$SINGBOX_BIN" && "$current" == "$resolved" ]]; then
	echo "[install_singbox] up to date ($resolved)" >&2
	exit 0
fi

if [[ -n "$current" ]]; then
	echo "[install_singbox] updating $current -> $resolved" >&2
else
	echo "[install_singbox] installing $resolved" >&2
fi

asset="sing-box-$resolved-$SINGBOX_ARCH.tar.gz"
staging=$(mktemp -d "$RUNTIME_DIR/.sing-box.XXXXXX")
trap 'rm -rf "$staging"' EXIT
mkdir "$staging/extracted"
echo "[install_singbox] downloading $asset" >&2
if ! github_release_download "$SINGBOX_REPO" "$tag" "$asset" "$staging/$asset" ||
	! tar -xzf "$staging/$asset" -C "$staging/extracted" --strip-components=1 ||
	[[ ! -x "$staging/extracted/sing-box" ]]; then
	use_local 'sing-box download or extraction failed'
	exit 0
fi
if [[ "$OSTYPE" == darwin* ]]; then
	xattr -d com.apple.quarantine "$staging/extracted/sing-box" 2>/dev/null || true
fi
mv -f "$staging/extracted/sing-box" "$SINGBOX_BIN"
echo "$resolved" >"$sentinel"
