#!/usr/bin/env python3
"""Assemble a sing-box-extended config from proxies.conf + subscription URLs.

Usage:
    cat secrets.json | python3 build_config.py <proxies_conf> <rule_set_dir> \
        [--interface-name NAME] [--log-output PATH] [--local-dns-server IP]

Reads proxies.conf for routing source-of-truth, expands rule_set + route.rules,
fetches each non-direct `<tag>.sub_url` or parses `<tag>.uri` from the secrets
dict (read from stdin), and appends the resulting outbounds.
Sub fetch failure is fatal. The reserved tag `direct` routes via the built-in
direct outbound and needs no sub_url.

Secrets come via stdin so they do not appear in process arguments.

Static base config (log/dns/inbounds/sniff+hijack rules/final/etc.) is inlined
below — single source of truth. `--interface-name` pins the TUN adapter name
(Windows uses `singbox_tun` so teardown can find it; other OSes auto-name).
"""

from __future__ import annotations

import argparse
import http.client
import ipaddress
import json
import sys
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import sub_parse
from proxies_conf import all_of_kind, load

# auto_redirect uses nftables — Linux-only. Other platforms ignore the flag's
# routing hop and break TCP forwarding (verified on Linux: without it, kernel
# binds outbound sockets to the TUN address and packets never reach sing-box).
_AUTO_REDIRECT = sys.platform == "linux"
LOCAL_DOMAINS = ["test"]
MODES = ("normal", "travel-tcp", "travel-udp")
TRAVEL_OUTBOUND_TAG = "proxy_it"


def _base_config(
    log_output: str | None = None, local_dns_server: str | None = None
) -> dict:
    log = {"level": "warn", "timestamp": True}
    if log_output:
        log["output"] = log_output
    tun = {
        "type": "tun",
        "tag": "tun-in",
        "address": ["172.19.0.1/30", "fdfe:dcba:9876::1/126"],
        "mtu": 1500,
        "auto_route": True,
        "strict_route": True,
        "stack": "mixed",
    }
    if _AUTO_REDIRECT:
        tun["auto_redirect"] = True
    dns_servers = [
        {
            "type": "fakeip",
            "tag": "fakeip",
            "inet4_range": "198.18.0.0/15",
        },
        {"type": "https", "tag": "doh-cf", "server": "1.1.1.1"},
        {"type": "https", "tag": "doh-google", "server": "8.8.8.8"},
    ]
    if local_dns_server:
        dns_servers.insert(
            1,
            {
                "type": "udp",
                "tag": "local",
                "server": local_dns_server,
                "detour": "direct",
            },
        )
    return {
        "log": log,
        "dns": {
            "servers": dns_servers,
            "rules": [{"query_type": ["A"], "action": "route", "server": "fakeip"}],
            "final": "doh-google",
            "strategy": "prefer_ipv4",
        },
        "inbounds": [tun],
        "outbounds": [{"type": "direct", "tag": "direct"}],
        "route": {
            "rule_set": [],
            "rules": [
                {"action": "sniff"},
                {"protocol": "dns", "action": "hijack-dns"},
            ],
            "final": "direct",
            "auto_detect_interface": True,
            "default_domain_resolver": "doh-google",
        },
    }


def _secret_domains(secrets: dict, key: str) -> list[str]:
    domains = secrets.get(key, [])
    if not isinstance(domains, list) or any(
        not isinstance(domain, str) or not domain.strip() for domain in domains
    ):
        msg = f"secrets.json: {key} must be a list of non-empty strings"
        raise SystemExit(msg)
    return domains


def _missing_outbounds(proxies: dict, secrets: dict) -> list[str]:
    missing = []
    for t in proxies:
        if t == "direct":
            continue
        entry = secrets.get(t)
        if isinstance(entry, dict):
            value = entry.get("uri") or entry.get("sub_url")
            if isinstance(value, str) and value.strip():
                continue
        missing.append(t)
    return missing


def _proxy(entry: dict, tag: str, mode: str = "normal") -> dict:
    try:
        uris = (
            [uri]
            if (uri := entry.get("uri"))
            else sub_parse.fetch_uris(entry["sub_url"])
        )
        if mode == "normal":
            protocol = "vless" if tag == TRAVEL_OUTBOUND_TAG else None
            return sub_parse.select_outbound(uris, tag, protocol)
        tcp = sub_parse.travel_tcp(uris, tag)
        if mode == "travel-tcp":
            return tcp
        return sub_parse.select_outbound(uris, tag, "hysteria2", tcp["server"])
    except (http.client.HTTPException, OSError, RuntimeError, ValueError) as exc:
        msg = f"Could not fetch or parse the outbound for {tag} ({type(exc).__name__})"
        raise SystemExit(msg) from None


def _subscription_host(entry: dict, tag: str) -> str | None:
    url = entry.get("sub_url")
    if not url:
        return None
    try:
        if isinstance(url, str) and (host := urllib.parse.urlsplit(url).hostname):
            return host
    except ValueError:
        pass
    msg = f"Invalid subscription URL for {tag}"
    raise SystemExit(msg)


def _resolve_ipv4(host: str) -> list[str]:
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        return [host]
    # System DNS can return this running proxy's fake IPs during regeneration.
    query = urllib.parse.urlencode({"name": host, "type": "A"})
    try:
        with urllib.request.urlopen(
            f"https://dns.google/resolve?{query}", timeout=15
        ) as response:
            answer = json.load(response)
        addresses = [
            str(ipaddress.IPv4Address(record["data"]))
            for record in answer.get("Answer", [])
            if record["type"] == 1
        ]
    except (
        AttributeError,
        http.client.HTTPException,
        KeyError,
        OSError,
        TypeError,
        ValueError,
    ) as exc:
        msg = f"Proxy endpoint DNS lookup failed ({type(exc).__name__})"
        raise SystemExit(msg) from None
    if not addresses:
        msg = "No real IPv4 address found for a proxy endpoint"
        raise SystemExit(msg)
    return addresses


def _endpoint_ips(hosts: set[str]) -> list[str]:
    # Pin proxy server + panel IPs to direct so raw-IP connections (SSH,
    # deploy scripts) bypass TUN even when the IP would otherwise match
    # a geoip rule the proxy belongs to.
    if not hosts:
        return []
    with ThreadPoolExecutor(max_workers=4) as pool:
        return sorted(
            {
                ip
                for addresses in pool.map(_resolve_ipv4, sorted(hosts))
                for ip in addresses
            }
        )


def _route_rules(proxies: dict, endpoint_ips: list[str] | None = None) -> list[dict]:
    # Prefer specific domain suffixes before broader ones, then broad routing.
    direct_ipv4_only = any(
        tag != "direct" and "6" in kinds.get("ip_versions", [])
        for tag, kinds in proxies.items()
    )
    domain_rules: list[tuple[str, str, int | None]] = []
    protocol_rules: list[dict] = []
    geosite_rules: list[dict] = []
    broad_proxy_rules: list[dict] = []

    for tag in sorted(proxies, key=lambda t: (t != "direct", t)):
        kinds = proxies[tag]

        domains = set(kinds.get("domains", []))
        ip_version = 4 if tag == "direct" and direct_ipv4_only else None
        domain_rules.extend((domain, tag, ip_version) for domain in domains)
        protocols = sorted(set(kinds.get("protocols", [])))
        if protocols:
            protocol_rules.append({"protocol": protocols, "outbound": tag})
        for ip_version in sorted(set(kinds.get("ip_versions", []))):
            if ip_version not in {"4", "6"}:
                msg = f"invalid ip_version for {tag}: {ip_version!r}"
                raise SystemExit(msg)
            broad_proxy_rules.append({"ip_version": int(ip_version), "outbound": tag})
        for prefix, rules in (("geosite", geosite_rules), ("geoip", broad_proxy_rules)):
            if categories := kinds.get(f"{prefix}s"):
                rules.append(
                    {
                        "rule_set": [f"{prefix}-{c}" for c in sorted(set(categories))],
                        "outbound": tag,
                    }
                )

    domain_rules.sort(
        key=lambda item: (
            -item[0].count("."),
            -len(item[0]),
            item[1] != "direct",
            item,
        ),
    )
    domain_route_rules = []
    for domain, tag, ip_version in domain_rules:
        rule = {"domain_suffix": [domain], "outbound": tag}
        if ip_version:
            rule["ip_version"] = ip_version
        domain_route_rules.append(rule)
    # Resolve real addresses before IP rules.
    resolve = {"action": "resolve", "server": "doh-google", "strategy": "prefer_ipv4"}
    # Bypass provider endpoints before and after FakeIP resolution.
    endpoint_rules = (
        [{"ip_cidr": endpoint_ips, "outbound": "direct"}] if endpoint_ips else []
    )
    return (
        endpoint_rules
        + domain_route_rules
        + protocol_rules
        + geosite_rules
        + [resolve]
        + endpoint_rules
        + broad_proxy_rules
    )


def _travel_config(
    cfg: dict,
    proxies: dict,
    secrets: dict,
    mode: str,
) -> dict:
    tag = TRAVEL_OUTBOUND_TAG
    if tag not in proxies or _missing_outbounds({tag: {}}, secrets):
        msg = f"travel mode requires a {tag} subscription"
        raise SystemExit(msg)
    entry = secrets[tag]
    outbound = _proxy(entry, tag, mode)
    subscription_host = None if entry.get("uri") else _subscription_host(entry, tag)
    endpoint_hosts = {
        host.rstrip(".") for host in (subscription_host, outbound.get("server")) if host
    }
    endpoint_ips = []
    endpoint_domains = []
    for host in sorted(endpoint_hosts):
        try:
            ip = ipaddress.ip_address(host)
        except ValueError:
            endpoint_domains.append(host)
        else:
            endpoint_ips.append(str(ip))
    bootstrap = {"server": "bootstrap", "strategy": "prefer_ipv4"}
    outbound["domain_resolver"] = bootstrap
    cfg["outbounds"][0]["domain_resolver"] = bootstrap
    cfg["outbounds"].append(outbound)
    cfg["dns"]["servers"].insert(1, {"type": "local", "tag": "bootstrap"})
    for server in cfg["dns"]["servers"]:
        if server["tag"] in {"doh-cf", "doh-google"}:
            server["detour"] = tag
    if endpoint_domains:
        cfg["dns"]["rules"].insert(
            0, {"domain": endpoint_domains, "server": "bootstrap"}
        )
        cfg["route"]["rules"].append({"domain": endpoint_domains, "outbound": "direct"})
    if endpoint_ips:
        cfg["route"]["rules"].append({"ip_cidr": endpoint_ips, "outbound": "direct"})
    cfg["route"]["final"] = tag
    return cfg


def _direct_domains(cfg: dict, secrets: dict, local_dns_server: str | None) -> None:
    homelab_domains = _secret_domains(secrets, "homelab_domains")
    real_dns_direct_domains = _secret_domains(secrets, "real_dns_direct_domains")
    dns_rules = cfg["dns"]["rules"]
    for domains in (homelab_domains, real_dns_direct_domains):
        if domains:
            dns_rules.insert(0, {"domain_suffix": domains, "server": "doh-google"})
    if local_dns_server:
        local_dns_rules = [{"domain_suffix": LOCAL_DOMAINS, "server": "local"}]
        if homelab_domains:
            local_dns_rules.extend(
                [
                    {
                        "domain_suffix": homelab_domains,
                        "action": "evaluate",
                        "server": "local",
                        "tag": "homelab-local",
                        "timeout": "1s",
                    },
                    {
                        "domain_suffix": homelab_domains,
                        "match_response": "homelab-local",
                        "response_rcode": "NOERROR",
                        "action": "respond",
                    },
                ]
            )
        dns_rules[:0] = local_dns_rules
    for domains, server in (
        (LOCAL_DOMAINS if local_dns_server else [], "local"),
        (homelab_domains, None),
        (real_dns_direct_domains, "doh-google"),
    ):
        if domains:
            resolve = {
                "domain_suffix": domains,
                "action": "resolve",
                "strategy": "prefer_ipv4",
            }
            if server:
                resolve["server"] = server
            cfg["route"]["rules"].extend(
                [resolve, {"domain_suffix": domains, "outbound": "direct"}]
            )


def build(  # noqa: PLR0913
    proxies_path: str,
    secrets: dict,
    rule_set_dir: str,
    interface_name: str | None = None,
    log_output: str | None = None,
    local_dns_server: str | None = None,
    mode: str = "normal",
) -> dict:
    if mode not in MODES:
        msg = f"invalid proxy mode: {mode}"
        raise SystemExit(msg)
    cfg = _base_config(log_output, local_dns_server if mode == "normal" else None)
    cfg["experimental"] = {
        "cache_file": {
            "enabled": True,
            "path": str(Path(rule_set_dir).parent / "cache.db"),
            "store_fakeip": True,
        }
    }
    if interface_name:
        cfg["inbounds"][0]["interface_name"] = interface_name
    proxies = load(proxies_path)
    if mode != "normal":
        return _travel_config(cfg, proxies, secrets, mode)

    _direct_domains(cfg, secrets, local_dns_server)
    missing = _missing_outbounds(proxies, secrets)
    if missing:
        msg = f"secrets.json missing sub_url/uri for proxies.conf tag(s): {missing}"
        raise SystemExit(msg)

    cfg["route"]["rule_set"] = [
        {
            "type": "local",
            "tag": f"{prefix}-{category}",
            "format": "binary",
            "path": f"{rule_set_dir}/{prefix}-{category}.srs",
        }
        for prefix in ("geoip", "geosite")
        for category in all_of_kind(proxies, f"{prefix}s")
    ]

    entries = {tag: secrets[tag] for tag in sorted(proxies) if tag != "direct"}
    hosts = {tag: _subscription_host(entry, tag) for tag, entry in entries.items()}
    active_hosts = [
        host.rstrip(".")
        for tag, host in hosts.items()
        if host and not entries[tag].get("uri")
    ]
    # Independent panels can overlap; do not send concurrent requests to one host.
    if len(active_hosts) > 1 and len(set(active_hosts)) == len(active_hosts):
        with ThreadPoolExecutor(max_workers=4) as pool:
            parsed = list(pool.map(_proxy, entries.values(), entries))
    else:
        parsed = [_proxy(entry, tag) for tag, entry in entries.items()]
    endpoints = set(hosts.values()) | {outbound["server"] for outbound in parsed}
    endpoint_ips = _endpoint_ips({host.rstrip(".") for host in endpoints if host})
    cfg["route"]["rules"].extend(_route_rules(proxies, endpoint_ips))
    cfg["outbounds"].extend(parsed)

    return cfg


def main() -> int:
    p = argparse.ArgumentParser(description="Reads secrets JSON from stdin.")
    p.add_argument("proxies_conf")
    p.add_argument("rule_set_dir")
    p.add_argument("--interface-name", default=None)
    p.add_argument("--log-output", default=None)
    p.add_argument("--local-dns-server", default=None)
    p.add_argument("--mode", choices=MODES, default="normal")
    args = p.parse_args()
    try:
        secrets = json.load(sys.stdin)
    except ValueError:
        sys.exit("secrets.json is not valid JSON")
    if not isinstance(secrets, dict):
        sys.exit("secrets.json must contain a JSON object")
    cfg = build(
        args.proxies_conf,
        secrets,
        args.rule_set_dir,
        args.interface_name,
        args.log_output,
        args.local_dns_server,
        args.mode,
    )
    json.dump(cfg, sys.stdout, indent=2)
    return 0


if __name__ == "__main__":
    sys.exit(main())
