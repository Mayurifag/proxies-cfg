#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
source linux/common.sh
assert_root "$@"
printf 'mode: '
resolve_proxy_mode
exec systemctl status "$SERVICE_NAME" --no-pager
