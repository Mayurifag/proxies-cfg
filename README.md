# proxies-cfg

Personal TUN-based transparent proxy setup. Single binary
([shtorm-7/sing-box-extended](https://github.com/shtorm-7/sing-box-extended) — upstream sing-box has no `xhttp`
transport), driven entirely from subscription URLs.

- No GUI, no tray app — runs as a system service.
- Starts at boot on Linux and macOS, and at logon on Windows.
- Linux and macOS setup save the current `PATH` for scheduled geodata updates. Rerun `make setup` if an upgrade moves a
  tool such as `uv` to a new path.
- Normal mode has two proxy routes plus direct: Russian-only sites via one, blocked sites via another, and everything
  else direct. The `direct` routing tag also catches VPS panel domains so the proxy server itself is never tunneled.
- Proxy outbounds come from **subscription URLs** or inline URIs. Subscriptions are re-fetched on every `setup`.
- runetfreedom geoip + geosite binary rule sets, refreshed daily and cached locally.
- Supports Hysteria2 and VLESS, including xhttp and Reality.
- DNS-over-HTTPS to 1.1.1.1 / 8.8.8.8.
- `secrets.json` (sub URLs, sudo passwords) and `proxies.conf` are
  [git-crypt](https://github.com/AGWA/git-crypt)-encrypted in repo (GPG mode); plaintext after `git-crypt unlock`.
- Linux (systemd), macOS (LaunchDaemon), Windows (Scheduled Task) — same `proxies.conf`, same Python build pipeline.

## Subscription format

Each outbound's `sub_url` returns base64-encoded text, with one proxy URI per line. Normal mode selects VLESS for
`proxy_it`. Travel modes select the exact protocol documented below. There is no protocol fallback. Other outbounds use
their first URI. For static configs, you can set an inline `uri` instead.

Supported schemes: `hysteria2://` and `vless://`. Both `ws`/`grpc` transports are recognized; `xhttp`
requires the
`sing-box-extended` fork which is used in this repo.

### Dropped URI fields

| Field          | Scheme    | Why                                               |
| -------------- | --------- | ------------------------------------------------- |
| `fp=<browser>` | hysteria2 | uTLS can't wrap QUIC; sing-box errors if set      |
| `fm=<json>`    | hysteria2 | duplicates `obfs=` + `obfs-password=`             |
| `spx=<path>`   | vless     | sing-box-extended Reality has no `spider_x` field |

All three are anti-detection polish, not auth — connections still succeed.

## Prerequisites

All platforms need Git, GNU Make, `git-crypt`, GnuPG, `gh`, `jq`, and `uv`.

| OS      | Platform requirements                 |
| ------- | ------------------------------------- |
| Linux   | `curl` and systemd                    |
| macOS   | Homebrew `curl` for HTTP/3 tests      |
| Windows | PowerShell 7 (`pwsh.exe`), `curl.exe` |

`uv` reads `.python-version` and installs Ruff from `uv.lock`. You do not need a system Python. You also need a GPG key
that can unlock the repository. See [Encrypted secrets](#encrypted-secrets).

GitHub downloads require `gh` authenticated to github.com.

Linux root jobs use the checkout owner's login when available.

Other system accounts need their own `gh` login.

On failure, the installed binary and cached geodata are reused when available.

### macOS: disable Touch ID for sudo (one-time)

Setup/teardown/test feed the sudo password from `secrets.json` via `sudo -S -k`. macOS PAM puts Touch ID (`pam_tid.so`)
ahead of stdin auth, so `sudo` pops a dialog every run. Disable for sudo only:

```sh
sudo cp /etc/pam.d/sudo_local /etc/pam.d/sudo_local.bak.proxiescfg
sudo sed -i '' 's|^auth       sufficient     pam_tid.so|# auth       sufficient     pam_tid.so|' /etc/pam.d/sudo_local
```

Restore: `sudo cp /etc/pam.d/sudo_local.bak.proxiescfg /etc/pam.d/sudo_local`.

## Usage

| Command                | Description                                 |
| ---------------------- | ------------------------------------------- |
| `make setup`           | install + start normal mode                 |
| `make normal`          | selective routing                           |
| `make travel-tcp`      | full tunnel over VLESS Reality + XHTTP      |
| `make travel-udp`      | full tunnel over Hysteria2                  |
| `make teardown`        | stop + remove proxy                         |
| `make restart`         | teardown + setup                            |
| `make test`            | ci checks + full integration cycle          |
| `make status`          | show proxy status                           |
| `make logs`            | follow proxy log                            |
| `make flush-dns`       | flush DNS cache                             |
| `make update-geodata`  | refresh runetfreedom binary rule sets       |
| `make generate-config` | print sing-box config to stdout             |
| `make ci`              | shell + python + ruff + git-crypt status    |
| `make doctor`          | check tools and repository state            |
| `make unlock`          | git-crypt unlock (after fresh clone)        |
| `make lock`            | git-crypt lock (purge plaintext from WT)    |
| `make install-hooks`   | wire `.githooks/` (pre-commit crypto guard) |

`make generate-config` prints proxy credentials. Do not share its output.

`make teardown` stops the proxy, removes its system integration, and flushes cached DNS answers. It leaves Wi-Fi, VPN,
and custom DNS settings alone.

## Modes

`normal` preserves the selective rules from `proxies.conf`. It uses the VLESS entry from the Italy subscription for
`proxy_it`. It does not fail over to Hysteria2.

`travel-tcp` sends IPv4, IPv6, DNS, TCP, UDP, and BitTorrent through the Italy VLESS Reality + XHTTP entry.
`travel-udp` sends the same traffic through the Italy Hysteria2 entry. It selects only a Hysteria2 entry whose server
matches the `travel-tcp` server and stops if none matches. VLESS entries are not selected by this mode. Travel configs
contain one proxy outbound and keep only subscription or proxy endpoint bypasses that prevent routing loops. Rules for
direct domains, LAN names, geosites, other proxies, and direct BitTorrent do not apply.

The selected mode is stored under the platform runtime directory. `make restart` and routing edits preserve it.
`make setup` explicitly returns to `normal`.

Travel modes have no automatic failover and do not install an operating-system firewall kill switch. Complete any
captive-portal login in `normal` mode or while the proxy is down. Then run `make travel-tcp` or `make travel-udp`.

## Domains

```sh
make add-domain domain=kremlin.ru proxy=proxy_ru
make add-domain domain=cloud.ru   proxy=direct
make add-geosite geosite=booking  proxy=proxy_it
make remove-domain domain=kremlin.ru
make add-domain   # interactive prompt
```

Routing tags: `proxy_ru`, `proxy_it`, `direct` (built-in bypass). Domain entries match by suffix: `mayurifag.ru` matches
`mayurifag.ru` and `*.mayurifag.ru`. These commands edit `proxies.conf` and restart the proxy.

`make add-geosite` reads from the local rule-set archive. If the archive is missing or out of date, run
`make update-geodata`.

For public names, sing-box returns synthetic IPv4 addresses for A queries and uses DNS over HTTPS for AAAA queries. IPv6
traffic follows the normal routing rules. Direct IPv6 connections require native IPv6 on the network; there is no
separate IPv6 tunnel. Browser Secure DNS can bypass these DNS rules. Fake-IP mappings persist across restarts. `.test`
names resolve through local DNS and route directly. Homelab names try the LAN DNS override, then fall back to encrypted
public DNS when it is unavailable; the public address requires NetBird. Neither uses fake IPs. The NetBird control
hostname also bypasses fake IPs, using encrypted DNS and direct routing because NetBird's protected dialer cannot reach
synthetic addresses. The optional `homelab_domains` and `real_dns_direct_domains` lists in encrypted `secrets.json`
define these suffixes.

Config replacement is atomic: generation and `sing-box check` must both succeed before a working config is replaced.
Failed or interrupted integration-test setup restores a previously running proxy. HTTP/3 checks use `--http3-only` and
compare the proxy exit address; TCP fallback cannot pass them.

Daily geodata refresh also trims logs larger than 10 MiB. It retains three archives containing at most the newest 10 MiB
each. Copy-and-truncate keeps the proxy running, but log lines written during rotation can be lost. Write-locked logs,
such as an active Windows setup transcript, are skipped.

`[<tag>.ip_versions]` accepts `4` or `6` catch-all routing rules. These match the incoming address family, not the
resolved addresses.

When a proxy has an explicit IPv6 catch-all rule, `direct` domain suffixes apply only to IPv4.

`[<tag>.protocols]` accepts sing-box sniffed protocol names. Current config routes `bittorrent` via `direct`, while
HTTP/HTTPS tracker domains still follow normal domain/geosite/geoip rules and can go through a proxy.

## Linux Docker And UFW

Linux setup installs tagged rules in `/etc/ufw/before.rules` when UFW is installed. These IPv4 rules allow only
redirected HTTPS from `docker0` and `br-*` bridges to the bridge's local address, without opening ordinary host
listeners or accepting LAN/WAN input. The rules do not depend on sing-box's changing redirect port. Teardown removes
them. For an existing installation, `make linux-firewall` applies the rules without restarting the proxy or fetching
subscriptions.

## Suggested shell aliases

```sh
export PROXIES_CFG="$HOME/Code/proxies-cfg"
alias proxy-cd='cd "$PROXIES_CFG"'
alias proxy-setup='make -C "$PROXIES_CFG" setup'
alias proxy-normal='make -C "$PROXIES_CFG" normal'
alias proxy-travel-tcp='make -C "$PROXIES_CFG" travel-tcp'
alias proxy-travel-udp='make -C "$PROXIES_CFG" travel-udp'
alias proxy-teardown='make -C "$PROXIES_CFG" teardown'
alias proxy-restart='make -C "$PROXIES_CFG" restart'
alias proxy-test='make -C "$PROXIES_CFG" test'
alias proxy-status='make -C "$PROXIES_CFG" status'
alias proxy-logs='make -C "$PROXIES_CFG" logs'
alias proxy-flush-dns='make -C "$PROXIES_CFG" flush-dns'
alias proxy-geodata='make -C "$PROXIES_CFG" update-geodata'
proxy-add() { make -C "$PROXIES_CFG" add-domain    domain="$1" proxy="${2:-proxy_it}"; }
proxy-rm()  { make -C "$PROXIES_CFG" remove-domain domain="$1"; }
alias proxy-remove='proxy-rm'
```

PowerShell ($PROFILE):

```powershell
$ProxiesCfg = "$HOME\Code\proxies-cfg"
function proxy-cd        { Set-Location $ProxiesCfg }
function proxy-setup     { make -C $ProxiesCfg setup }
function proxy-normal    { make -C $ProxiesCfg normal }
function proxy-travel-tcp { make -C $ProxiesCfg travel-tcp }
function proxy-travel-udp { make -C $ProxiesCfg travel-udp }
function proxy-teardown  { make -C $ProxiesCfg teardown }
function proxy-restart   { make -C $ProxiesCfg restart }
function proxy-test      { make -C $ProxiesCfg test }
function proxy-status    { make -C $ProxiesCfg status }
function proxy-logs      { make -C $ProxiesCfg logs }
function proxy-flush-dns { make -C $ProxiesCfg flush-dns }
function proxy-geodata   { make -C $ProxiesCfg update-geodata }
function proxy-add($d, $p = 'proxy_it') { make -C $ProxiesCfg add-domain    domain=$d proxy=$p }
function proxy-rm($d)                   { make -C $ProxiesCfg remove-domain domain=$d }
function proxy-remove($d)               { proxy-rm $d }
```

## Encrypted secrets

`secrets.json` + `proxies.conf` are git-crypt-encrypted in repo (GPG mode). Working tree plaintext after unlock; remote
stores ciphertext.

### Fresh clone (your GPG key already imported)

```sh
# macOS (with Git and GNU Make already available)
brew install git-crypt gnupg gh jq uv

# Debian/Ubuntu
sudo apt install git make git-crypt gnupg gh jq curl
curl -LsSf https://astral.sh/uv/install.sh | sh

# Windows (with Git and GNU Make already available)
winget install AGWA.git-crypt GnuPG.GnuPG GitHub.cli jqlang.jq astral-sh.uv Microsoft.PowerShell

gh auth login --hostname github.com
git clone <url>
cd proxies-cfg
make unlock           # git-crypt unlock
make install-hooks    # arms .githooks/pre-commit
make doctor           # sanity-check everything
```

GPG key needs an encryption subkey (`[E]` flag). Verify: `gpg --list-secret-keys --with-subkey-fingerprints <email>` —
look for `ssb … [E]`. If missing: `gpg --edit-key <keyid>` → `addkey` → encrypt-only → `save`, re-publish the public
key.

### Authorize another GPG key

```sh
git-crypt add-gpg-user <keyid>
git push
```

## Notes

- In `normal`, BitTorrent peer traffic is routed direct by `[direct.protocols]`; tracker domains still follow normal
  domain rules. Travel modes route both peer and tracker traffic through the selected Italy outbound.
- `twitch.tv` needs proxy for country restriction; CDN stays direct.
- `api.ipify.org` / `ident.me` are test-only domains for verifying routing.
- Subscription panels rate-limit. One fetch per `setup` is fine; rapid successive fetches return 403 for ~30s.
