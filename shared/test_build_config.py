# ruff: noqa: INP001, S101

from __future__ import annotations

import base64
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

import build_config
import outbounds
import sub_parse

PRIVATE_DOMAINS = {
    "homelab_domains": ["home.example"],
    "real_dns_direct_domains": ["control.example"],
}


class BuildConfigTest(unittest.TestCase):
    def test_subscription_errors_do_not_expose_response(self) -> None:
        response = BytesIO(base64.b64encode(b"password=example-test-secret"))
        error = None
        with patch.object(sub_parse.urllib.request, "urlopen", return_value=response):
            try:
                sub_parse.fetch_uris("https://example.invalid/sub")
            except RuntimeError as exc:
                error = exc
        assert error is not None
        assert str(error) == "no proxy URI found in subscription body"

    def test_unsupported_uri_errors_do_not_expose_credentials(self) -> None:
        error = None
        try:
            sub_parse.parse_uri("unsupported://example-test-secret@host", "test")
        except RuntimeError as exc:
            error = exc
        assert error is not None
        assert str(error) == "unsupported proxy URI scheme"

    def test_vless_reality_enables_x25519mlkem768(self) -> None:
        outbound = sub_parse.parse_uri(
            "vless://00000000-0000-0000-0000-000000000000@proxy.example:443"
            "?security=reality&sni=example.com&fp=chrome&pbk=public-key"
            "&sid=12345678&type=xhttp&path=%2Ftest",
            "test",
        )

        assert outbound["tls"]["reality"]["support_x25519mlkem768"] is True

    def test_subscription_selects_requested_protocol_without_fallback(self) -> None:
        body = base64.b64encode(
            b"vless://id@tcp.example:443\nhysteria2://password@udp.example:443\n"
        )
        with patch.object(
            sub_parse.urllib.request,
            "urlopen",
            return_value=BytesIO(body),
        ):
            uris = sub_parse.fetch_uris("https://example.invalid/sub")
        outbound = sub_parse.select_outbound(uris, "test", "hysteria2")
        assert outbound["type"] == "hysteria2"
        assert outbound["server"] == "udp.example"

        with self.assertRaises(RuntimeError) as raised:  # noqa: PT027
            sub_parse.select_outbound(uris, "test", "trojan")

        assert str(raised.exception) == (
            "requested proxy protocol not found in subscription"
        )

    def test_subscription_selects_protocol_for_requested_endpoint(self) -> None:
        uris = [
            "hysteria2://password@other.example:443",
            "hysteria2://password@proxy.example:443",
        ]

        outbound = sub_parse.select_outbound(
            uris,
            "test",
            "hysteria2",
            "PROXY.EXAMPLE.",
        )

        assert outbound["server"] == "proxy.example"

    def test_config_builder_redacts_malformed_outbound_values(self) -> None:
        for uri in (
            "vless://unused@proxy.example:invalid-test-value",
            "vless://unused@",
            "vless://192.0.2.1",
            "hysteria2://unused@192.0.2.1:0",
            "vless://unused@192.0.2.1?security=typo",
            "vless://unused@192.0.2.1?type=typo",
        ):
            with (
                self.subTest(uri=uri),
                patch.object(build_config, "load", return_value={"proxy_ru": {}}),
            ):
                error = None
                try:
                    build_config.build("unused", {"proxy_ru": {"uri": uri}}, "/rules")
                except SystemExit as exc:
                    error = exc
                assert error is not None
                assert str(error) == (
                    "Could not fetch or parse the outbound for proxy_ru (ValueError)"
                )
                assert error.__suppress_context__

    def test_vless_preserves_vision_flow(self) -> None:
        outbound = sub_parse.parse_uri(
            "vless://id@192.0.2.1?security=tls&flow=xtls-rprx-vision", "test"
        )
        assert outbound["flow"] == "xtls-rprx-vision"

    def test_geodata_uses_binary_rule_sets(self) -> None:
        proxies = {"direct": {"geosites": ["example"], "geoips": ["xx"]}}
        with patch.object(build_config, "load", return_value=proxies):
            config = build_config.build("unused", {}, "/runtime/rule-sets")

        assert config["route"]["rule_set"] == [
            {
                "type": "local",
                "tag": "geoip-xx",
                "format": "binary",
                "path": "/runtime/rule-sets/geoip-xx.srs",
            },
            {
                "type": "local",
                "tag": "geosite-example",
                "format": "binary",
                "path": "/runtime/rule-sets/geosite-example.srs",
            },
        ]

    def test_endpoint_resolution_uses_real_dns_while_fake_ip_is_active(self) -> None:
        response = BytesIO(b'{"Status":0,"Answer":[{"type":1,"data":"192.0.2.10"}]}')
        with patch.object(outbounds.urllib.request, "urlopen", return_value=response):
            assert outbounds.resolve_ipv4("proxy.example") == ["192.0.2.10"]

    def test_fakeip_mappings_persist_in_runtime_directory(self) -> None:
        with patch.object(build_config, "load", return_value={"direct": {}}):
            config = build_config.build("unused", {}, "/runtime/rule-sets")

        assert config["experimental"]["cache_file"] == {
            "enabled": True,
            "path": str(Path("/runtime") / "cache.db"),
            "store_fakeip": True,
        }

    def test_missing_outbounds_treats_non_object_secret_as_missing(self) -> None:
        proxies = {"direct": {}, "proxy_it": {}}
        secrets = {"proxy_it": "https://example.invalid/sub"}

        assert outbounds.missing_outbounds(proxies, secrets) == ["proxy_it"]

    def test_independent_subscriptions_overlap_without_reordering_outbounds(
        self,
    ) -> None:
        proxies = {"proxy_ru": {}, "proxy_it": {}}
        secrets = {tag: {"sub_url": f"https://{tag}.example/sub"} for tag in proxies}
        requests = Barrier(2, timeout=5)

        def fetch(_url: str) -> list[str]:
            requests.wait()
            return ["vless://id@192.0.2.1"]

        with (
            patch.object(build_config, "load", return_value=proxies),
            patch.object(outbounds, "resolve_ipv4", return_value=["192.0.2.1"]),
            patch.object(sub_parse, "fetch_uris", side_effect=fetch),
        ):
            config = build_config.build("unused", secrets, "/runtime/rule-sets")

        assert [out["tag"] for out in config["outbounds"]] == [
            "direct",
            "proxy_it",
            "proxy_ru",
        ]
        assert [out["type"] for out in config["outbounds"]] == [
            "direct",
            "vless",
            "vless",
        ]

    def test_same_host_does_not_fetch_next_subscription_on_failure(self) -> None:
        proxies = {"proxy_it": {}, "proxy_ru": {}}
        secrets = {
            "proxy_it": {"sub_url": "https://panel.example/a"},
            "proxy_ru": {"sub_url": "https://PANEL.example./b"},
        }
        error = None
        with (
            patch.object(build_config, "load", return_value=proxies),
            patch.object(sub_parse, "fetch_uris", side_effect=OSError) as fetch,
        ):
            try:
                build_config.build("unused", secrets, "/runtime/rule-sets")
            except SystemExit as exc:
                error = exc
        assert error is not None
        assert "outbound for proxy_it" in str(error)
        fetch.assert_called_once_with("https://panel.example/a")

    def test_shared_subscription_is_fetched_once_per_build(self) -> None:
        proxies = {"proxy_it": {}, "proxy_ru": {}}
        url = "https://192.0.2.1/sub"
        secrets = {tag: {"sub_url": url} for tag in proxies}
        with (
            patch.object(build_config, "load", return_value=proxies),
            patch.object(sub_parse, "fetch_uris") as fetch,
        ):
            for server in ("192.0.2.2", "192.0.2.3"):
                fetch.reset_mock()
                fetch.return_value = [
                    f"hysteria2://password@{server}",
                    f"vless://id@{server}",
                ]
                config = build_config.build("unused", secrets, "/runtime/rule-sets")
                fetch.assert_called_once_with(url)
                italy, russia = config["outbounds"][1:]
                assert italy["type"] == "vless"
                assert russia["type"] == "hysteria2"
                assert italy["server"] == russia["server"] == server

    def test_travel_udp_routes_everything_except_endpoints_via_hysteria2(
        self,
    ) -> None:
        proxies = {
            "direct": {
                "domains": ["direct.example"],
                "protocols": ["bittorrent"],
                "geosites": ["example"],
            },
            "proxy_it": {"domains": ["selective.example"]},
            "proxy_ru": {"geoips": ["ru"]},
        }
        secrets = {
            **PRIVATE_DOMAINS,
            "proxy_it": {"sub_url": "https://panel.example/sub"},
        }
        body = base64.b64encode(
            b"vless://id@proxy.example:443?security=reality&type=xhttp\n"
            b"hysteria2://password@other.example:36500\n"
            b"hysteria2://password@proxy.example:36500?alpn=h3\n"
        )

        with (
            patch.object(build_config, "load", return_value=proxies),
            patch.object(
                sub_parse.urllib.request,
                "urlopen",
                return_value=BytesIO(body),
            ) as subscription,
        ):
            config = build_config.build(
                "unused",
                secrets,
                "/runtime/rule-sets",
                local_dns_server="192.0.2.1",
                mode="travel-udp",
            )

        subscription.assert_called_once()
        assert [outbound["type"] for outbound in config["outbounds"]] == [
            "direct",
            "hysteria2",
        ]
        assert config["route"]["final"] == "proxy_it"
        assert config["route"]["rule_set"] == []
        assert config["route"]["rules"] == [
            {"action": "sniff"},
            {"protocol": "dns", "action": "hijack-dns"},
            {
                "domain": ["panel.example", "proxy.example"],
                "outbound": "direct",
            },
        ]
        assert config["dns"]["rules"] == [
            {
                "domain": ["panel.example", "proxy.example"],
                "server": "bootstrap",
            },
            {"query_type": ["A"], "action": "route", "server": "fakeip"},
        ]
        servers = {server["tag"]: server for server in config["dns"]["servers"]}
        assert servers["bootstrap"]["type"] == "local"
        assert set(servers) == {"fakeip", "bootstrap", "doh-google"}
        assert servers["doh-google"]["detour"] == "proxy_it"
        assert config["outbounds"][1]["domain_resolver"] == {
            "server": "bootstrap",
            "strategy": "prefer_ipv4",
        }
        assert config["inbounds"][0]["address"] == [
            "172.19.0.1/30",
            "fdfe:dcba:9876::1/126",
        ]

    def test_travel_udp_rejects_an_endpoint_that_differs_from_travel_tcp(
        self,
    ) -> None:
        body = base64.b64encode(
            b"vless://id@tcp.example:443?security=reality&type=xhttp\n"
            b"hysteria2://password@udp.example:36500\n"
        )
        with (
            patch.object(build_config, "load", return_value={"proxy_it": {}}),
            patch.object(
                sub_parse.urllib.request,
                "urlopen",
                return_value=BytesIO(body),
            ),
            self.assertRaises(SystemExit) as raised,  # noqa: PT027
        ):
            build_config.build(
                "unused",
                {"proxy_it": {"sub_url": "https://panel.example/sub"}},
                "/runtime/rule-sets",
                mode="travel-udp",
            )

        assert str(raised.exception) == (
            "travel-udp endpoint does not match travel-tcp endpoint"
        )

    def test_travel_tcp_requires_vless(self) -> None:
        proxies = {"proxy_it": {}}
        secrets = {"proxy_it": {"sub_url": "https://panel.example/sub"}}
        with (
            patch.object(build_config, "load", return_value=proxies),
            patch.object(
                sub_parse,
                "fetch_uris",
                return_value=[
                    "vless://id@wrong.example:443?security=reality&type=httpupgrade",
                    "vless://id@proxy.example:443?security=reality&type=xhttp",
                ],
            ),
        ):
            config = build_config.build(
                "unused",
                secrets,
                "/runtime/rule-sets",
                mode="travel-tcp",
            )

        assert config["outbounds"][1]["server"] == "proxy.example"
        assert config["route"]["final"] == "proxy_it"
        assert config["outbounds"][1]["type"] == "vless"

    def test_inline_uri_does_not_bypass_unused_panel(self) -> None:
        entry = {
            "uri": "vless://id@192.0.2.1?security=reality&type=xhttp",
            "sub_url": "https://192.0.2.2/sub",
        }
        for mode in ("travel-tcp", "normal"):
            with (
                self.subTest(mode=mode),
                patch.object(build_config, "load", return_value={"proxy_it": {}}),
            ):
                config = build_config.build(
                    "unused", {"proxy_it": entry}, "/runtime/rule-sets", mode=mode
                )
                rules = config["route"]["rules"][2:]
                bypass = {"ip_cidr": ["192.0.2.1"], "outbound": "direct"}
                if mode == "travel-tcp":
                    assert rules == [bypass]
                else:
                    assert [r for r in rules if "outbound" in r] == [bypass, bypass]

    def test_invalid_mode_is_rejected_before_fetching(self) -> None:
        with self.assertRaises(SystemExit) as raised:  # noqa: PT027
            build_config.build("unused", {}, "/runtime/rule-sets", mode="automatic")

        assert str(raised.exception) == "invalid proxy mode: automatic"

    def test_normal_routing_priority_before_and_after_resolution(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "proxies.conf"
            path.write_text(
                "[direct.domains]\nexample.org\n"
                "[proxy_ru.domains]\nProxy.Example.ORG.\n"
                "[proxy_ru.geosites]\ntld-ru\n"
                "[proxy_ru.geoips]\nru\n"
                "[proxy_ru.ip_versions]\n6\n"
            )
            secrets = {"proxy_ru": {"uri": "hysteria2://unused@192.0.2.1"}}
            config = build_config.build(str(path), secrets, directory)

        bypass = {"ip_cidr": ["192.0.2.1"], "outbound": "direct"}
        assert config["route"]["rules"][2:] == [
            bypass,
            {"domain_suffix": ["proxy.example.org"], "outbound": "proxy_ru"},
            {"domain_suffix": ["example.org"], "outbound": "direct", "ip_version": 4},
            {"rule_set": ["geosite-tld-ru"], "outbound": "proxy_ru"},
            {"action": "resolve", "server": "doh-google", "strategy": "prefer_ipv4"},
            bypass,
            {"ip_version": 6, "outbound": "proxy_ru"},
            {"rule_set": ["geoip-ru"], "outbound": "proxy_ru"},
        ]

    def test_dns_uses_fake_ipv4_and_passes_public_aaaa_to_doh(self) -> None:
        with patch.object(build_config, "load", return_value={"direct": {}}):
            dns = build_config.build("unused", {}, "/runtime/rule-sets")["dns"]

        assert dns["rules"] == [
            {"query_type": ["A"], "action": "route", "server": "fakeip"},
        ]
        servers = {server["tag"]: server for server in dns["servers"]}
        assert servers[dns["final"]]["type"] == "https"

    def test_local_names_bypass_fake_ip_and_resolve_locally(self) -> None:
        with patch.object(build_config, "load", return_value={"direct": {}}):
            config = build_config.build(
                "unused",
                PRIVATE_DOMAINS,
                "/runtime/rule-sets",
                local_dns_server="192.0.2.1",
            )

        assert config["dns"]["rules"][0] == {
            "domain_suffix": ["test"],
            "server": "local",
        }
        assert config["dns"]["rules"][1:3] == [
            {
                "domain_suffix": ["home.example"],
                "action": "evaluate",
                "server": "local",
                "tag": "homelab-local",
                "timeout": "1s",
            },
            {
                "domain_suffix": ["home.example"],
                "match_response": "homelab-local",
                "response_rcode": "NOERROR",
                "action": "respond",
            },
        ]
        assert config["route"]["rules"][2:4] == [
            {
                "domain_suffix": ["test"],
                "action": "resolve",
                "server": "local",
                "strategy": "prefer_ipv4",
            },
            {"domain_suffix": ["test"], "outbound": "direct"},
        ]
        assert config["route"]["rules"][4:6] == [
            {
                "domain_suffix": ["home.example"],
                "action": "resolve",
                "strategy": "prefer_ipv4",
            },
            {"domain_suffix": ["home.example"], "outbound": "direct"},
        ]

    def test_netbird_control_uses_real_encrypted_dns_and_direct_routing(self) -> None:
        with patch.object(build_config, "load", return_value={"direct": {}}):
            config = build_config.build("unused", PRIVATE_DOMAINS, "/runtime/rule-sets")

        dns_rules = config["dns"]["rules"]
        real_dns = {"domain_suffix": ["control.example"], "server": "doh-google"}
        fake_dns = {"query_type": ["A"], "action": "route", "server": "fakeip"}
        assert dns_rules.index(real_dns) < dns_rules.index(fake_dns)
        assert config["route"]["rules"][4:6] == [
            {
                "domain_suffix": ["control.example"],
                "action": "resolve",
                "server": "doh-google",
                "strategy": "prefer_ipv4",
            },
            {"domain_suffix": ["control.example"], "outbound": "direct"},
        ]

    def test_missing_private_domains_do_not_create_catch_all_rules(self) -> None:
        with patch.object(build_config, "load", return_value={"direct": {}}):
            config = build_config.build(
                "unused", {}, "/runtime/rule-sets", local_dns_server="192.0.2.1"
            )

        assert config["dns"]["rules"] == [
            {"domain_suffix": ["test"], "server": "local"},
            {"query_type": ["A"], "action": "route", "server": "fakeip"},
        ]
        assert all(rule.get("domain_suffix") != [] for rule in config["route"]["rules"])

    def test_private_domain_lists_reject_invalid_values(self) -> None:
        for key in PRIVATE_DOMAINS:
            for value in ("home.example", [""], [123]):
                with (
                    self.subTest(key=key, value=value),
                    patch.object(build_config, "load", return_value={"direct": {}}),
                    self.assertRaises(SystemExit) as raised,  # noqa: PT027
                ):
                    build_config.build("unused", {key: value}, "/runtime/rule-sets")
                assert str(raised.exception) == (
                    f"secrets.json: {key} must be a list of non-empty strings"
                )


if __name__ == "__main__":
    unittest.main()
