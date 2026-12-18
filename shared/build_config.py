#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import TYPE_CHECKING, TypedDict, Unpack

import outbounds
from proxies_conf import all_rule_sets, load, local_rule_set, rule_set_tags

if TYPE_CHECKING:
    from proxies_conf import Proxies

DOH = "doh-google"
LOCAL_DOMAINS = ["test"]


class RuntimeOptions(TypedDict, total=False):
    interface_name: str | None
    log_output: str | None
    local_dns_server: str | None


def _tun(interface_name: str | None) -> dict:
    tun = {
        "type": "tun",
        "tag": "tun-in",
        "address": ["172.19.0.1/30", "fdfe:dcba:9876::1/126"],
        "mtu": 1500,
        "auto_route": True,
        "strict_route": True,
        "stack": "mixed",
    }
    if sys.platform == "linux":
        tun["auto_redirect"] = True
    if interface_name:
        tun["interface_name"] = interface_name
    return tun


def _secret_domains(secrets: dict, key: str) -> list[str]:
    domains = secrets.get(key, [])
    if not isinstance(domains, list) or any(
        not isinstance(domain, str) or not domain.strip() for domain in domains
    ):
        msg = f"secrets.json: {key} must be a list of non-empty strings"
        raise SystemExit(msg)
    return domains


def _direct_rules(secrets: dict, gateway: str | None) -> tuple[list[dict], list[dict]]:
    home = _secret_domains(secrets, "homelab_domains")
    public = _secret_domains(secrets, "real_dns_direct_domains")
    dns = []
    routes = []
    if gateway:
        dns.append({"domain_suffix": LOCAL_DOMAINS, "server": "local"})
    if gateway and home:
        dns.extend(
            [
                {
                    "domain_suffix": home,
                    "action": "evaluate",
                    "server": "local",
                    "tag": "homelab-local",
                    "timeout": "1s",
                },
                {
                    "domain_suffix": home,
                    "match_response": "homelab-local",
                    "response_rcode": "NOERROR",
                    "action": "respond",
                },
            ]
        )
    dns.extend(
        {"domain_suffix": domains, "server": DOH}
        for domains in (public, home)
        if domains
    )
    for domains, server in (
        (LOCAL_DOMAINS if gateway else [], "local"),
        (home, None),
        (public, DOH),
    ):
        if not domains:
            continue
        resolve = {
            "domain_suffix": domains,
            "action": "resolve",
            "strategy": "prefer_ipv4",
        }
        if server:
            resolve["server"] = server
        routes.extend([resolve, {"domain_suffix": domains, "outbound": "direct"}])
    return dns, routes


def _domain_rules(proxies: Proxies) -> list[dict]:
    proxy_ipv6 = any(
        tag != "direct" and "6" in sections.get("ip_versions", [])
        for tag, sections in proxies.items()
    )
    domains = {
        (domain, tag)
        for tag, sections in proxies.items()
        for domain in sections.get("domains", [])
    }

    def priority(item: tuple[str, str]) -> tuple:
        domain, tag = item
        return -domain.count("."), -len(domain), tag != "direct", domain, tag

    rules = []
    for domain, tag in sorted(domains, key=priority):
        rule = {"domain_suffix": [domain], "outbound": tag}
        if tag == "direct" and proxy_ipv6:
            rule["ip_version"] = 4
        rules.append(rule)
    return rules


def _route_rules(proxies: Proxies, endpoint_ips: list[str]) -> list[dict]:
    bypass = [{"ip_cidr": endpoint_ips, "outbound": "direct"}] if endpoint_ips else []
    protocols = []
    sites = []
    addresses = []
    for tag in sorted(proxies, key=lambda tag: (tag != "direct", tag)):
        sections = proxies[tag]
        if names := sorted(set(sections.get("protocols", []))):
            protocols.append({"protocol": names, "outbound": tag})
        if geosites := rule_set_tags(sections, "geosite"):
            sites.append({"rule_set": geosites, "outbound": tag})
        addresses.extend(
            {"ip_version": int(version), "outbound": tag}
            for version in sorted(set(sections.get("ip_versions", [])))
        )
        if geoips := rule_set_tags(sections, "geoip"):
            addresses.append({"rule_set": geoips, "outbound": tag})
    return [
        *bypass,
        *_domain_rules(proxies),
        *protocols,
        *sites,
        {"action": "resolve", "server": DOH, "strategy": "prefer_ipv4"},
        *bypass,
        *addresses,
    ]


def _travel_rules(hosts: set[str]) -> tuple[list[dict], list[dict]]:
    domains, addresses = outbounds.split_hosts(hosts)
    dns = []
    routes = []
    if domains:
        dns.append({"domain": domains, "server": "bootstrap"})
        routes.append({"domain": domains, "outbound": "direct"})
    if addresses:
        routes.append({"ip_cidr": addresses, "outbound": "direct"})
    return dns, routes


def _dns_servers(mode: str, gateway: str | None) -> list[dict]:
    servers = [{"type": "fakeip", "tag": "fakeip", "inet4_range": "198.18.0.0/15"}]
    doh = {"type": "https", "tag": DOH, "server": "8.8.8.8"}
    if mode != "normal":
        servers.append({"type": "local", "tag": "bootstrap"})
        doh["detour"] = outbounds.TRAVEL_TAG
    elif gateway:
        servers.append(
            {"type": "udp", "tag": "local", "server": gateway, "detour": "direct"}
        )
    return [*servers, doh]


def build(
    proxies_path: str,
    secrets: dict,
    rule_set_dir: str,
    *,
    mode: str = "normal",
    **runtime: Unpack[RuntimeOptions],
) -> dict:
    if mode not in outbounds.MODES:
        msg = f"invalid proxy mode: {mode}"
        raise SystemExit(msg)
    try:
        proxies = load(proxies_path)
    except (OSError, ValueError) as exc:
        raise SystemExit(str(exc)) from None
    log = {"level": "warn", "timestamp": True}
    if log_output := runtime.get("log_output"):
        log["output"] = log_output
    gateway = runtime.get("local_dns_server")
    if mode == "normal":
        dns, routes = _direct_rules(secrets, gateway)
        selected, hosts = outbounds.normal(proxies, secrets)
        routes.extend(_route_rules(proxies, outbounds.endpoint_ips(hosts)))
        rule_sets = [
            local_rule_set(Path(rule_set_dir) / f"{tag}.srs")
            for tag in all_rule_sets(proxies)
        ]
        final = "direct"
    else:
        selected, hosts = outbounds.travel(proxies, secrets, mode)
        dns, routes = _travel_rules(hosts)
        rule_sets = []
        final = outbounds.TRAVEL_TAG
    return {
        "log": log,
        "dns": {
            "servers": _dns_servers(mode, gateway),
            "rules": [
                *dns,
                {"query_type": ["A"], "action": "route", "server": "fakeip"},
            ],
            "final": DOH,
            "strategy": "prefer_ipv4",
        },
        "inbounds": [_tun(runtime.get("interface_name"))],
        "outbounds": selected,
        "route": {
            "rule_set": rule_sets,
            "rules": [
                {"action": "sniff"},
                {"protocol": "dns", "action": "hijack-dns"},
                *routes,
            ],
            "final": final,
            "auto_detect_interface": True,
            "default_domain_resolver": DOH,
        },
        "experimental": {
            "cache_file": {
                "enabled": True,
                "path": str(Path(rule_set_dir).parent / "cache.db"),
                "store_fakeip": True,
            },
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Reads secrets JSON from stdin.")
    parser.add_argument("proxies_path")
    parser.add_argument("rule_set_dir")
    parser.add_argument("--interface-name")
    parser.add_argument("--log-output")
    parser.add_argument("--local-dns-server")
    parser.add_argument("--mode", choices=outbounds.MODES, default="normal")
    args = parser.parse_args()
    config = build(**vars(args), secrets=outbounds.read_secrets())
    json.dump(config, sys.stdout, indent=2)


if __name__ == "__main__":
    main()
