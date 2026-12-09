#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
source linux/common.sh
assert_root "$@"
print_proxy_config_status
exec systemctl status "$SERVICE_NAME" --no-pager
