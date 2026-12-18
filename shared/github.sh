#!/bin/bash

github_prepare() {
	local uid entry account home
	github_cli=(gh)
	[[ "$1" -eq 0 ]] || return 0
	if [[ "$2" == darwin* ]]; then
		uid=$(stat -f %u .) || return 1
		[[ "$uid" != 0 ]] || return 0
		github_cli=(/bin/launchctl asuser "$uid" /usr/bin/sudo -n -H -u "#$uid" /usr/bin/env "PATH=$PATH" GH_TELEMETRY=0 GH_PROMPT_DISABLED=1 GH_NO_UPDATE_NOTIFIER=1 gh)
		return 0
	fi
	[[ "$2" == linux* ]] || return 0
	uid=$(stat -c %u .) || return 1
	[[ "$uid" != 0 ]] || return 0
	entry=$(getent passwd "$uid") || return 1
	IFS=: read -r account _ _ _ _ home _ <<<"$entry"
	[[ -n "$account" && -n "$home" ]] || return 1
	github_cli=(runuser -u "$account" -- env "HOME=$home" "XDG_RUNTIME_DIR=/run/user/$uid" "DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/$uid/bus" gh)
}

update_releases() {
	local -a github_cli
	github_prepare "$EUID" "$OSTYPE" || github_cli=(false)
	uv run --quiet python shared/releases.py "$RUNTIME_DIR" "$@" --gh "${github_cli[@]}"
}
