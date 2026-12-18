#!/usr/bin/env python3
"""Fetch a subscription URL, select a proxy URI, emit sing-box outbound JSON.

Base64-decode the body, parse a proxy URI on a line, and emit a
sing-box-extended outbound or endpoint JSON dict.

Supported schemes:
    hysteria2://password@host:port?...   (alpn=h3 mandatory for QUIC)
    vless://uuid@host:port?type=xhttp&security=reality&...   (alpn=h2 for xhttp)

Usage:
    python3 sub_parse.py <sub_url> <tag>
    → JSON outbound on stdout

Hard-aborts on fetch error, decode error, or unknown scheme.
"""

from __future__ import annotations

import base64
import http.client
import json
import re
import sys
import urllib.parse
import urllib.request


def _proxy_uris(body: str) -> list[str]:
    uris = []
    for raw in body.splitlines():
        line = raw.strip()
        if line and re.match(r"^[a-z][a-z0-9+.-]*://", line, re.IGNORECASE):
            uris.append(line)
    return uris


def fetch_uris(sub_url: str) -> list[str]:
    req = urllib.request.Request(sub_url, headers={"User-Agent": "sing-box/1.13"})  # noqa: S310
    with urllib.request.urlopen(req, timeout=15) as resp:  # noqa: S310
        body = resp.read()
    decoded = body.decode("utf-8", errors="strict")
    uris = _proxy_uris(decoded)
    if not uris:
        try:
            decoded = base64.b64decode(body).decode("utf-8", errors="strict")
        except ValueError:
            decoded = ""
        uris = _proxy_uris(decoded)
    if uris:
        return uris
    msg = "no proxy URI found in subscription body"
    raise RuntimeError(msg)


def _vless_transport(query: dict, sni: str) -> dict | None:
    host = query.get("host", sni)
    if query.get("type") == "xhttp":
        return {
            "type": "xhttp",
            "path": query.get("path", "/"),
            "host": host,
            "mode": query.get("mode", "auto"),
            "x_padding_bytes": "100-1000",
        }
    if query.get("type") == "ws":
        return {
            "type": "ws",
            "path": query.get("path", "/"),
            "headers": {"Host": host},
        }
    if query.get("type") == "grpc":
        return {"type": "grpc", "service_name": query.get("serviceName", "")}
    if query.get("type", "tcp") not in {"raw", "tcp"}:
        msg = "unsupported VLESS transport"
        raise ValueError(msg)
    return None


def _ech_to_pem(ech_param: str) -> str:
    raw = base64.b64decode(urllib.parse.unquote(ech_param))
    encoded = base64.b64encode(raw).decode("ascii")
    lines = [encoded[i : i + 64] for i in range(0, len(encoded), 64)]
    return (
        "-----BEGIN ECH CONFIGS-----\n"
        + "\n".join(lines)
        + "\n-----END ECH CONFIGS-----\n"
    )


def parse_uri(uri: str, tag: str) -> dict:
    scheme = uri.split("://", 1)[0].lower()
    if scheme not in {"hysteria2", "vless"}:
        msg = "unsupported proxy URI scheme"
        raise RuntimeError(msg)
    parsed = urllib.parse.urlparse(uri)
    query = {k: vs[0] for k, vs in urllib.parse.parse_qs(parsed.query).items()}
    host = parsed.hostname
    if not host or not parsed.username or parsed.port == 0:
        msg = "invalid proxy endpoint or credentials"
        raise ValueError(msg)
    out = {
        "type": scheme,
        "tag": tag,
        "server": host,
        "server_port": parsed.port or 443,
    }
    sni = query.get("sni", host)
    tls = {"enabled": True, "server_name": sni}
    if ech := query.get("ech"):
        tls["ech"] = {"enabled": True, "config": [_ech_to_pem(ech)]}
    if scheme == "hysteria2":
        out["password"] = urllib.parse.unquote(parsed.netloc.rsplit("@", 1)[0])
        out["tls"] = tls
        tls["alpn"] = query.get("alpn", "h3").split(",")
        if obfs := query.get("obfs"):
            out["obfs"] = {"type": obfs, "password": query.get("obfs-password", "")}
        return out
    out["uuid"] = urllib.parse.unquote(parsed.username)
    return _vless(out, query, tls)


def _vless(out: dict, query: dict, tls: dict) -> dict:
    if query.get("security", "none") not in {"none", "tls", "reality"}:
        msg = "unsupported VLESS security"
        raise ValueError(msg)
    for key in ("flow", "encryption"):
        if query.get(key):
            out[key] = query[key]
    if transport := _vless_transport(query, tls["server_name"]):
        out["transport"] = transport
    if query.get("security") in {"tls", "reality"}:
        out["tls"] = tls
        if alpn := query.get("alpn", "h2" if query.get("type") == "xhttp" else ""):
            tls["alpn"] = alpn.split(",")
        if fp := query.get("fp"):
            tls["utls"] = {"enabled": True, "fingerprint": fp}
        if query["security"] == "reality":
            tls["reality"] = {
                "enabled": True,
                "public_key": query.get("pbk", ""),
                "short_id": query.get("sid", ""),
                "support_x25519mlkem768": True,
            }
    return out


def travel_tcp(uris: list[str], tag: str) -> dict:
    for uri in uris:
        if not uri.lower().startswith("vless://"):
            continue
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(uri).query)
        if query.get("security") == ["reality"] and query.get("type") == ["xhttp"]:
            return parse_uri(uri, tag)
    msg = "travel-tcp requires VLESS Reality + XHTTP"
    raise SystemExit(msg)


def select_outbound(
    uris: list[str],
    tag: str,
    protocol: str | None = None,
    server: str | None = None,
) -> dict:
    if protocol is None:
        return parse_uri(uris[0], tag)
    expected_server = server.rstrip(".").lower() if server else None
    for uri in uris:
        if uri.split("://", 1)[0].lower() != protocol:
            continue
        if expected_server is None or (
            (urllib.parse.urlsplit(uri).hostname or "").rstrip(".").lower()
            == expected_server
        ):
            return parse_uri(uri, tag)
    if expected_server is not None:
        msg = "travel-udp endpoint does not match travel-tcp endpoint"
        raise SystemExit(msg)
    msg = "requested proxy protocol not found in subscription"
    raise RuntimeError(msg)


def main() -> int:
    try:
        _, sub_url, tag = sys.argv
    except ValueError:
        print(__doc__, file=sys.stderr)
        return 2
    try:
        outbound = select_outbound(fetch_uris(sub_url), tag)
    except (http.client.HTTPException, OSError, RuntimeError, ValueError) as exc:
        sys.exit(f"Could not fetch or parse subscription ({type(exc).__name__})")
    print(json.dumps(outbound, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
