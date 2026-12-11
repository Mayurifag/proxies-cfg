def proxy_mode:
  if .route.final == "direct" then "normal"
  elif .route.final == "proxy_it" then
    [.outbounds[] | select(.tag == "proxy_it").type] |
    if . == ["vless"] then "travel-tcp"
    elif . == ["hysteria2"] then "travel-udp"
    else error("unknown travel outbound") end
  else error("unknown final route") end;

def protocol_name:
  if .type == "direct" then "direct (no proxy)"
  elif .type == "hysteria2" then "Hysteria2"
  elif .type == "vless" then
    (.transport.type // "") as $transport |
    "VLESS" +
    (if $transport == "" then "" else " + \($transport | ascii_upcase)" end) +
    (if .tls.reality.enabled == true then " + REALITY" elif .tls.enabled then " + TLS" else "" end)
  else .type end;

def protocol:
  protocol_name +
  (if .type == "hysteria2" or
      (.type == "vless" and .transport.type == "xhttp" and .tls.enabled and .tls.alpn[0] == "h3")
   then " (QUIC/UDP)"
   elif .type == "vless" then " (TCP)"
   else "" end);

def match_values($key):
  [.[] | .[$key][]?] | unique | select(length > 0);

def catch_all_versions:
  [.[] | select(.domain_suffix == null) | .ip_version | values] |
  unique | select(length > 0) | map("IPv\(.)");

def rule_summary:
  [
    (map(select(has("domain_suffix"))) | group_by(.ip_version)[] |
     .[0].ip_version as $version | match_values("domain_suffix") |
     "domain suffixes\(if $version then " (IPv\($version) only)" else "" end): \(length)"),
    (match_values("domain") | "exact domains: \(length)"),
    (match_values("protocol") | "protocols: \(join(", "))"),
    (match_values("rule_set") | "rule sets: \(join(", "))"),
    (catch_all_versions[] | "\(.) catch-all"),
    (match_values("ip_cidr") | "IP addresses/ranges: \(length)")
  ] | join("; ");

def counted($key; $noun):
  match_values($key) | "\(length) \($noun)\(if length == 1 then "" else "s" end)";

def compact_rule_summary:
  [
    (catch_all_versions | join("/")),
    counted("domain_suffix"; "domain"),
    counted("rule_set"; "rule set"),
    counted("protocol"; "protocol")
  ] | (.[:2] | join(" · ")) + (if length > 2 then "…" else "" end);

def card($heading; $rows):
  {heading: "sing-box · \($heading)", rows: $rows};

def status_card($mode):
  if $mode == "normal" then
    .route.rules as $rules |
    card("Normal"; [
      ((["Russia", "proxy_ru"], ["Italy", "proxy_it"]) as [$label, $tag] |
       [$rules[] | select(.outbound == $tag)] | select(length > 0) |
       [$label, compact_rule_summary, rule_summary]),
      ["Direct", "Everything else", "direct"]
    ])
  elif $mode == "travel-tcp" or $mode == "travel-udp" then
    (.outbounds[] | select(.tag == "proxy_it") | protocol_name) as $protocol |
    card("Travel"; [["Route", "Via Italy by default", "proxy_it"], ["Via", $protocol, $mode]])
  elif $mode == "off" then
    card("Off"; [["Status", "Service not running"]])
  else
    card("Unknown"; [["Status", "Routing mode unreadable"]])
  end;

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

if $ARGS.named.card == "config" then
  select(length == 1) | .[0] | status_card(proxy_mode)
elif $ARGS.named.card then
  status_card($ARGS.named.card)
elif $ARGS.named.summary then
  (if . == null or . == [] then "No installed proxy config."
   else "Mode: \(proxy_mode)", routing_summary end),
  "",
  "Change mode:",
  "  make normal      Selective routing (direct by default)",
  "  make travel-tcp  Full tunnel via VLESS + XHTTP + REALITY",
  "  make travel-udp  Full tunnel via Hysteria2 (QUIC/UDP)"
else proxy_mode end
