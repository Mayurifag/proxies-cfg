#!/usr/bin/env python3
from __future__ import annotations

import http.client
import ipaddress
import json
import sys
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from functools import cache
from typing import TYPE_CHECKING

import sub_parse
from proxies_conf import load

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

    from proxies_conf import Proxies

TRAVEL_TAG = "proxy_it"
MODES = ("normal", "travel-tcp", "travel-udp")


def read_secrets() -> dict:
    try:
        secrets = json.load(sys.stdin)
    except ValueError:
        sys.exit("secrets.json is not valid JSON")
    if not isinstance(secrets, dict):
        sys.exit("secrets.json must contain a JSON object")
    return secrets


def missing_outbounds(tags: Iterable[str], secrets: dict) -> list[str]:
    missing = []
    for tag in tags:
        if tag == "direct":
            continue
        entry = secrets.get(tag)
        if isinstance(entry, dict):
            value = entry.get("uri") or entry.get("sub_url")
            if isinstance(value, str) and value.strip():
                continue
        missing.append(tag)
    return missing


def _subscription_host(entry: dict, tag: str) -> str | None:
    if entry.get("uri"):
        return None
    try:
        url = urllib.parse.urlsplit(entry["sub_url"])
        if url.scheme in {"http", "https"} and url.hostname:
            return url.hostname.rstrip(".")
    except ValueError:
        pass
    msg = f"Invalid subscription URL for {tag}"
    raise SystemExit(msg)


def _proxy(
    entry: dict, tag: str, fetch: Callable[[str], list[str]], mode: str = "normal"
) -> dict:
    try:
        uris = [uri] if (uri := entry.get("uri")) else fetch(entry["sub_url"])
        if mode == "normal":
            protocol = "vless" if tag == TRAVEL_TAG else None
            return sub_parse.select_outbound(uris, tag, protocol)
        tcp = sub_parse.travel_tcp(uris, tag)
        if mode == "travel-tcp":
            return tcp
        return sub_parse.select_outbound(uris, tag, "hysteria2", tcp["server"])
    except (http.client.HTTPException, OSError, RuntimeError, ValueError) as exc:
        msg = f"Could not fetch or parse the outbound for {tag} ({type(exc).__name__})"
        raise SystemExit(msg) from None


def normal(proxies: Proxies, secrets: dict) -> tuple[list[dict], set[str]]:
    if missing := missing_outbounds(proxies, secrets):
        msg = f"secrets.json missing sub_url/uri for proxies.conf tag(s): {missing}"
        raise SystemExit(msg)
    tags = sorted(proxies.keys() - {"direct"})
    panels = [host for tag in tags if (host := _subscription_host(secrets[tag], tag))]
    fetch = cache(sub_parse.fetch_uris)

    def select(tag: str) -> dict:
        return _proxy(secrets[tag], tag, fetch)

    if len(panels) > 1 and len(set(panels)) == len(panels):
        with ThreadPoolExecutor(max_workers=4) as pool:
            parsed = list(pool.map(select, tags))
    else:
        parsed = [select(tag) for tag in tags]
    hosts = set(panels) | {outbound["server"].rstrip(".") for outbound in parsed}
    return [{"type": "direct", "tag": "direct"}, *parsed], hosts


def travel(proxies: Proxies, secrets: dict, mode: str) -> tuple[list[dict], set[str]]:
    if TRAVEL_TAG not in proxies or missing_outbounds([TRAVEL_TAG], secrets):
        msg = f"travel mode requires a {TRAVEL_TAG} subscription"
        raise SystemExit(msg)
    entry = secrets[TRAVEL_TAG]
    panel = _subscription_host(entry, TRAVEL_TAG)
    proxy = _proxy(entry, TRAVEL_TAG, sub_parse.fetch_uris, mode)
    hosts = {host.rstrip(".") for host in (panel, proxy["server"]) if host}
    direct = {"type": "direct", "tag": "direct"}
    for outbound in (direct, proxy):
        outbound["domain_resolver"] = {"server": "bootstrap", "strategy": "prefer_ipv4"}
    return [direct, proxy], hosts


def split_hosts(hosts: set[str]) -> tuple[list[str], list[str]]:
    domains = []
    addresses = []
    for host in sorted(hosts):
        try:
            ip = ipaddress.ip_address(host)
        except ValueError:
            domains.append(host)
        else:
            addresses.append(str(ip))
    return domains, addresses


def resolve_ipv4(host: str) -> list[str]:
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


def endpoint_ips(hosts: set[str]) -> list[str]:
    domains, addresses = split_hosts(hosts)
    if domains:
        with ThreadPoolExecutor(max_workers=4) as pool:
            for result in pool.map(resolve_ipv4, domains):
                addresses.extend(result)
    return sorted(set(addresses))


if __name__ == "__main__":
    sys.exit(bool(missing_outbounds(load(sys.argv[1]), read_secrets())))
