#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
source linux/common.sh
LOCAL_DNS_SERVER="${LOCAL_DNS_SERVER:-$(ip route show default 2>/dev/null | awk '$1 == "default" && $2 == "via" {print $3; exit}' || true)}"
PROXIES_CFG_MODE=${PROXIES_CFG_MODE:-$(resolve_proxy_mode)}
export LOCAL_DNS_SERVER PROXIES_CFG_MODE
exec bash shared/generate_config.sh
