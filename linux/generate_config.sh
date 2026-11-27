#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
source linux/common.sh
LOCAL_DNS_SERVER="${LOCAL_DNS_SERVER:-$(ip route show default 2>/dev/null | awk '$1 == "default" && $2 == "via" {print $3; exit}' || true)}"
export LOCAL_DNS_SERVER
exec bash shared/generate_config.sh
