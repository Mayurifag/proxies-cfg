if .route.final == "direct" then "normal"
elif .route.final == "proxy_it" then
  [.outbounds[] | select(.tag == "proxy_it").type] |
  if . == ["vless"] then "travel-tcp"
  elif . == ["hysteria2"] then "travel-udp"
  else error("unknown travel outbound") end
else error("unknown final route") end
