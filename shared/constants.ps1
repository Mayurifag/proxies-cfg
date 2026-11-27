# Cross-platform constants. Dot-sourced.

$SingboxRepo    = 'shtorm-7/sing-box-extended'

$GeodataRepo = 'runetfreedom/russia-v2ray-rules-dat'

$DirectTestUrl  = 'https://checkip.amazonaws.com'
$ProxyItTestUrl = 'https://api.ipify.org'
$ProxyItHttp3TestUrl = 'https://meduza.io/cdn-cgi/trace'
$ProxyRuTestUrl = 'https://ident.me'
$AllTestUrls    = @($DirectTestUrl, $ProxyItTestUrl, $ProxyRuTestUrl)

# Non-.ru domain inside geosite-ru-available-only-inside; echoes caller IP.
$RuInsideProbeUrl = 'https://showip.net/'

# IPv4 inside the TUN's /30. Must match the address in shared/build_config.py.
$TunInet = '172.19.0.1'
