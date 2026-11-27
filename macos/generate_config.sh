#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
source macos/common.sh
LOCAL_DNS_SERVER="${LOCAL_DNS_SERVER:-$(route -n get default 2>/dev/null | awk '/gateway:/{print $2; exit}' || true)}"
export LOCAL_DNS_SERVER
exec bash shared/generate_config.sh
