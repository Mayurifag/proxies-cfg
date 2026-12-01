#!/bin/bash
# Cross-platform integration test core. Caller must `cd` to repo root and
# export: SETUP, TEARDOWN. Optional: CURL_HTTP3, DNS_CHECK_CMD.
set -euo pipefail

source shared/runtime.sh

CURL_HTTP3="${CURL_HTTP3:-curl}"
DNS_CHECK_CMD="${DNS_CHECK_CMD:-dig +short checkip.amazonaws.com A | head -1}"

check_ip() { curl -4 -s --max-time 10 "$1" | tr -d '[:space:]'; }
assert_nonempty() {
	[[ -n "$2" ]] || {
		echo "FAIL: $1 empty IP" >&2
		exit 1
	}
	echo "  $1: $2"
}
assert_ne() { [[ "$2" != "$4" ]] || {
	echo "FAIL: $1 ($2) == $3 ($4)" >&2
	exit 1
}; }

original_mode=$(resolve_proxy_mode)
mode=${PROXIES_CFG_MODE:-$original_mode}
restore_needed=${PROXY_WAS_RUNNING:-0}
restore_proxy() {
	local status=$?
	trap - EXIT INT TERM
	if ((restore_needed)); then
		echo 'Restoring the previously running proxy after interrupted or failed test setup.' >&2
		if ! PROXIES_CFG_MODE=$original_mode bash "$SETUP"; then
			echo 'FAIL: proxy restoration failed; run make setup.' >&2
			((status != 0)) || status=1
		fi
	fi
	exit "$status"
}
trap restore_proxy EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
log_start=0

bash "$TEARDOWN"

echo '=== Verify: proxy down ==='
DIRECT=$(check_ip "$DIRECT_TEST_URL")
IT=$(check_ip "$PROXY_IT_TEST_URL")
RU=$(check_ip "$PROXY_RU_TEST_URL")
assert_nonempty 'direct (checkip.amazonaws.com)' "$DIRECT"
for pair in "it=$IT" "ru=$RU"; do
	label="${pair%%=*}"
	ip="${pair#*=}"
	if [[ -n "$ip" && "$ip" != "$DIRECT" ]]; then
		echo "FAIL: $label IP ($ip) != direct ($DIRECT) — proxy still routing" >&2
		exit 1
	fi
done
echo "  All checkers agree on real IP: $DIRECT"

uv run --quiet python shared/proxies_conf.py tags proxies.conf >/dev/null || {
	echo 'proxies.conf invalid' >&2
	exit 1
}

echo '=== Setup ==='
bash "$SETUP"
[[ "$(resolve_proxy_mode)" == "$mode" ]] || {
	echo "FAIL: setup did not restore $mode mode" >&2
	exit 1
}
restore_needed=0
[[ ! -f "${SINGBOX_LOG:-}" ]] || log_start=$(wc -c <"$SINGBOX_LOG")

down_ip=$DIRECT
echo "=== Verify: $mode exit addresses ==="
DIRECT=$(check_ip "$DIRECT_TEST_URL")
IT=$(check_ip "$PROXY_IT_TEST_URL")
RU=$(check_ip "$PROXY_RU_TEST_URL")
assert_nonempty 'direct (checkip.amazonaws.com)' "$DIRECT"
assert_nonempty 'proxy_it (api.ipify.org)' "$IT"
assert_nonempty 'proxy_ru (ident.me)' "$RU"
if [[ "$mode" == normal ]]; then
	assert_ne 'direct' "$DIRECT" 'proxy_it' "$IT"
	assert_ne 'direct' "$DIRECT" 'proxy_ru' "$RU"
	assert_ne 'proxy_it' "$IT" 'proxy_ru' "$RU"
else
	assert_ne 'proxy down' "$down_ip" 'travel' "$IT"
	[[ "$DIRECT" == "$IT" && "$RU" == "$IT" ]] || {
		echo 'FAIL: travel exit addresses differ' >&2
		exit 1
	}
fi

SSH_TEST_CMD=$(jq -er '.ssh_test_command // empty' "$SECRETS_FILE" 2>/dev/null || true)
if [[ "$mode" == normal && -n "$SSH_TEST_CMD" ]]; then
	echo '=== Verify: SSH to deploy host (direct routing) ==='
	if timeout 10 $SSH_TEST_CMD -o BatchMode=yes -o ConnectTimeout=5 true; then
		echo "  $SSH_TEST_CMD ok"
	else
		echo "FAIL: $SSH_TEST_CMD failed (TUN may be eating server IP)" >&2
		exit 1
	fi
fi

echo '=== Verify: QUIC routing ==='
if "$CURL_HTTP3" --http3 -V >/dev/null 2>&1; then
	QUIC_IT=$("$CURL_HTTP3" -4 -fsS --http3-only --max-time 15 "$PROXY_IT_HTTP3_TEST_URL" | awk -F= '$1 == "ip" {print $2}')
	QUIC_RU=$("$CURL_HTTP3" -4 -fsS --http3-only --max-time 15 "$PROXY_RU_TEST_URL" | tr -d '[:space:]')
	assert_nonempty 'meduza.io HTTP/3' "$QUIC_IT"
	assert_nonempty 'ident.me QUIC' "$QUIC_RU"
	[[ "$QUIC_IT" == "$IT" ]] || {
		echo "FAIL: HTTP/3 proxy_it ($QUIC_IT) != TLS ($IT)" >&2
		exit 1
	}
	[[ "$QUIC_RU" == "$RU" ]] || {
		echo "FAIL: QUIC proxy_ru ($QUIC_RU) != TLS ($RU)" >&2
		exit 1
	}
	echo "  HTTP/3 confirmed without fallback; exits match TLS for both proxies"
else
	echo "  QUIC tests skipped ($CURL_HTTP3 lacks --http3)"
fi

if jq -e 'any(.route.rule_set[]; .tag == "geosite-ru-available-only-inside")' "$SINGBOX_CONFIG" >/dev/null; then
	echo '=== Verify: ru-available-only-inside routing ==='
	PROBE_IP=$(curl -4 -s --max-time 15 "$RU_INSIDE_PROBE_URL" |
		grep -oE '([0-9]{1,3}\.){3}[0-9]{1,3}' | head -1 || true)
	if [[ -z "$PROBE_IP" ]]; then
		echo "FAIL: showip.net unreachable" >&2
		exit 1
	fi
	[[ "$PROBE_IP" == "$RU" ]] || {
		echo "FAIL: showip.net ($PROBE_IP) != proxy_ru ($RU)" >&2
		exit 1
	}
	echo "  showip.net (non-.ru) routed via proxy_ru: $PROBE_IP"
fi

echo '=== Verify: DNS sanity ==='
RESOLVED=$(eval "$DNS_CHECK_CMD")
[[ -n "$RESOLVED" ]] || {
	echo "FAIL: DNS sanity check returned empty" >&2
	exit 1
}
echo "  checkip.amazonaws.com -> $RESOLVED"

echo '=== Verify: DNS uses fake IPv4 before address-family routing ==='
jq -e '[.dns.rules[] | select(.server == "fakeip" and (.query_type | index("A")) and (has("domain_suffix") | not) and (has("rule_set") | not))] | length > 0' "$SINGBOX_CONFIG" >/dev/null || {
	echo 'FAIL: global fake IPv4 DNS rule missing' >&2
	exit 1
}
FAKE_IPV4=$(dig "@$TUN_INET" example.com. A +short +time=2 +tries=2 |
	awk '/^198\.(18|19)\.[0-9]+\.[0-9]+$/ { if (!found++) print }')
[[ -n "$FAKE_IPV4" ]] || {
	echo 'FAIL: sing-box DNS did not return a fake IPv4 address' >&2
	exit 1
}
echo "  sing-box DNS: example.com -> $FAKE_IPV4"

if [[ -n "${SINGBOX_LOG:-}" && -f "$SINGBOX_LOG" ]]; then
	echo '=== Verify: log scan ==='
	(($(wc -c <"$SINGBOX_LOG") >= log_start)) || log_start=0
	suspicious=$(tail -c +$((log_start + 1)) "$SINGBOX_LOG" | grep -E -i 'WARN|ERROR|FATAL|panic' || true)
	[[ -z "$suspicious" ]] || {
		echo "FAIL: log issues:" >&2
		echo "$suspicious" >&2
		exit 1
	}
	echo '  log clean'
fi

echo '=== PASS ==='
