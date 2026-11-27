#!/bin/bash
# Sourced/exec'd by linux/macos update_geodata.sh. Caller must cd to repo root
# and export GEODATA_DIR + RULE_SET_DIR.
set -euo pipefail
source shared/constants.sh
source shared/github.sh

uv run --quiet python shared/rotate_logs.py "$(dirname "$SINGBOX_LOG")"

mkdir -p "$GEODATA_DIR" "$RULE_SET_DIR"

ARCHIVE="$GEODATA_DIR/sing-box.zip"
PROXIES_CONF=${PROXIES_CONF:-proxies.conf}

# `find -mtime -1` works on both BSD and GNU find.
fresh() { [[ -s "$1" && -n "$(find "$1" -mtime -1 2>/dev/null)" ]]; }

if ! fresh "$ARCHIVE"; then
	TEMPORARY=$(mktemp "$ARCHIVE.XXXXXX")
	trap 'rm -f "$TEMPORARY"' EXIT
	echo 'Downloading sing-box rule sets...' >&2
	if github_connect &&
		tag=$(github_latest_tag "$GEODATA_REPO") &&
		github_release_download "$GEODATA_REPO" "$tag" sing-box.zip "$TEMPORARY" &&
		uv run --quiet python shared/extract_rule_sets.py "$TEMPORARY" "$RULE_SET_DIR" "$PROXIES_CONF" --check-archive; then
		chmod 644 "$TEMPORARY"
		mv "$TEMPORARY" "$ARCHIVE"
		exit 0
	elif [[ -s "$ARCHIVE" ]]; then
		echo 'Geodata update failed; using the cached archive.' >&2
	else
		echo 'Error: geodata download failed and no cached archive exists.' >&2
		exit 1
	fi
fi

uv run --quiet python shared/extract_rule_sets.py "$ARCHIVE" "$RULE_SET_DIR" "$PROXIES_CONF"
