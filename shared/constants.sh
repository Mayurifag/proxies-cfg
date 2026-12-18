#!/bin/bash
# Cross-platform constants. Sourced (not executed).

case "$(uname -s)" in
Linux) OS_TAG=linux ;;
Darwin) OS_TAG=macos ;;
*) OS_TAG=unknown ;;
esac
OS_COMMON="$OS_TAG/common.sh"

DIRECT_TEST_URL="https://checkip.amazonaws.com"
PROXY_IT_TEST_URL="https://api.ipify.org"
PROXY_IT_HTTP3_TEST_URL="https://meduza.io/cdn-cgi/trace"
PROXY_RU_TEST_URL="https://ident.me"
ALL_TEST_URLS=("$DIRECT_TEST_URL" "$PROXY_IT_TEST_URL" "$PROXY_RU_TEST_URL")

# Non-.ru domain inside geosite-ru-available-only-inside; echoes caller IP.
# Used to verify the rule-set actually drives traffic through proxy_ru.
RU_INSIDE_PROBE_URL="https://showip.net/"

# IPv4 inside the TUN's /30. Must match address in shared/build_config.py base.
TUN_INET=172.19.0.1
