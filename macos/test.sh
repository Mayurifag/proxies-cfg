#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."

source macos/common.sh

CURL_HTTP3="$(ensure_curl_http3)"
SETUP=macos/setup.sh
TEARDOWN=macos/teardown.sh
PROXY_WAS_RUNNING=0
proxy_is_running && PROXY_WAS_RUNNING=1

export CURL_HTTP3 SETUP TEARDOWN PROXY_WAS_RUNNING
exec bash shared/test_core.sh
