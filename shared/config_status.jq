def proxy_mode:
  if .route.final == "direct" then "normal"
  elif .route.final == "proxy_it" then
    [.outbounds[] | select(.tag == "proxy_it").type] |
    if . == ["vless"] then "travel-tcp"
    elif . == ["hysteria2"] then "travel-udp"
    else error("unknown travel outbound") end
  else error("unknown final route") end;

def protocol:
  if .type == "direct" then "direct (no proxy)"
  elif .type == "hysteria2" then "Hysteria2 (QUIC/UDP)"
  elif .type == "vless" then
    (.transport.type // "") as $transport |
    (.tls.reality.enabled == true) as $reality |
    "VLESS" +
    (if $transport == "" then "" else " + \($transport | ascii_upcase)" end) +
    (if $reality then " + REALITY" elif .tls.enabled then " + TLS" else "" end) +
    (if $transport == "xhttp" and .tls.enabled and .tls.alpn[0] == "h3"
     then " (QUIC/UDP)" else " (TCP)" end)
  else .type end;

def match_values($key):
  [.[] | .[$key][]?] | unique | select(length > 0);

def rule_summary:
  [
    (map(select(has("domain_suffix"))) | group_by(.ip_version)[] |
     .[0].ip_version as $version | match_values("domain_suffix") |
     "domain suffixes\(if $version then " (IPv\($version) only)" else "" end): \(length)"),
    (match_values("domain") | "exact domains: \(length)"),
    (match_values("protocol") | "protocols: \(join(", "))"),
    (match_values("rule_set") | "rule sets: \(join(", "))"),
    (map(select(has("domain_suffix") | not)) | map(.ip_version | values) | unique[] |
     "IPv\(.) catch-all"),
    (match_values("ip_cidr") | "IP addresses/ranges: \(length)")
  ] | join("; ");

def routing_summary:
  .route as $route |
  "Default route (no rule match): \($route.final)",
  "Routing summary (grouped by outbound):",
  (.outbounds[] |
   .tag as $tag |
   [$route.rules[] | select(.outbound == $tag)] as $rules |
   "  \($tag): \(protocol)",
   ($rules | rule_summary | select(length > 0) |
    if $tag == "direct" and $route.final != "direct"
    then "    Proxy/subscription endpoint bypass: \(.)"
    else "    Matches: \(.)" end));

if $ARGS.named.summary then
  (if . == null or . == [] then "No installed proxy config."
   else "Mode: \(proxy_mode)", routing_summary end),
  "",
  "Change mode:",
  "  make normal      Selective routing (direct by default)",
  "  make travel-tcp  Full tunnel via VLESS + XHTTP + REALITY",
  "  make travel-udp  Full tunnel via Hysteria2 (QUIC/UDP)"
else proxy_mode end
