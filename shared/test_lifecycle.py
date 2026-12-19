# ruff: noqa: INP001, S101, S603, S607

from __future__ import annotations

import json
import os
import shlex
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest
from pathlib import Path
from zipfile import ZipFile

REPO = Path(__file__).resolve().parent.parent
STATUS_FILTER = REPO / "shared/config_status.jq"


class StatusTest(unittest.TestCase):
    def test_status_without_config(self) -> None:
        output = subprocess.check_output(
            ["jq", "-ern", "--argjson", "summary", "true", "-f", STATUS_FILTER],
            text=True,
        )
        assert "No installed proxy config." in output

    def test_normal_status_card(self) -> None:
        rules = [
            {"outbound": "proxy_ru", "protocol": ["http", "tls"]},
            {"outbound": "proxy_it", "domain_suffix": ["example.org"]},
            {"outbound": "proxy_it", "rule_set": ["geosite-booking"]},
            {"outbound": "proxy_it", "ip_version": 6},
        ]
        output = subprocess.check_output(
            ["jq", "-es", "--arg", "card", "config", "-f", STATUS_FILTER],
            input=json.dumps({"route": {"final": "direct", "rules": rules}}),
            encoding="utf-8",
        )
        russia, italy, direct = json.loads(output)["rows"]
        assert russia == ["Russia", "2 protocols", "protocols: http, tls"]
        assert italy[:2] == ["Italy", "IPv6 · 1 domain…"]
        assert "geosite-booking" in italy[2]
        assert direct[0] == "Direct"

    def test_powershell_status_without_config(self) -> None:
        pwsh = shutil.which("pwsh")
        if not pwsh:
            self.skipTest("PowerShell is not installed")
        script = """
$ErrorActionPreference = 'Stop'
function Get-ScheduledTask {}
function Get-Process {}
function Get-NetAdapter {}
& ./windows/status.ps1
"""
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "shared").mkdir()
            shutil.copy2(STATUS_FILTER, root / "shared")
            windows = root / "windows"
            windows.mkdir()
            for name in ("common.ps1", "status.ps1"):
                shutil.copy2(REPO / "windows" / name, windows / name)
            output = subprocess.check_output(
                [pwsh, "-NoProfile", "-NonInteractive", "-Command", script],
                cwd=root,
                text=True,
                timeout=20,
            )
            assert "No installed proxy config." in output


@unittest.skipUnless(os.name == "posix", "Bash lifecycle runs on Unix")
class LifecycleTest(unittest.TestCase):
    def test_sudo_waits_for_one_valid_entry_and_keeps_stdin_private(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for mode in ("failed", "duplicate", "passwordless", "password"):
                with self.subTest(mode=mode):
                    result = subprocess.run(
                        [
                            "/bin/bash",
                            "-c",
                            """
source "$1"
mode=$2
kpxc-cli() {
    echo '{"password":"example"}'
    if [[ $mode == duplicate ]]; then echo '{"password":"other"}'; fi
    [[ $mode != failed ]]
}
sudo() {
    echo started
    if [[ $mode == password ]]; then
        IFS= read -r input && [[ $input == example ]] || return 1
    fi
    shift 4
    "$@"
}
export sudo_password=previous
run_as_root bash -c '[[ -z ${sudo_password:-} ]] && ! IFS= read -r input'
""",
                            "check",
                            REPO / "shared/common.sh",
                            mode,
                        ],
                        cwd=root,
                        check=False,
                        capture_output=True,
                    )
                    valid = mode in {"passwordless", "password"}
                    assert (result.returncode == 0) == valid
                    assert result.stdout == (b"started\n" if valid else b"")

    def test_route_edit_retries_after_failed_restart_and_skips_no_op(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            env = self.github_commands(root, "missing")
            env.update(PATH=env["PATH"] + os.pathsep + os.defpath, NO_GIT="1")
            (root / "shared").symlink_to(REPO / "shared")
            routing = root / "proxies.conf"
            original = "[direct.domains]\nexample.org\n"
            routing.write_text(original)
            attempts = root / "attempts"

            def edit() -> subprocess.CompletedProcess:
                return subprocess.run(
                    [
                        "/bin/bash",
                        "-c",
                        """
source shared/common.sh
uv() {
    command uv "$@" || return "$?"
    test ! -f interrupted
}
restart_proxy() {
    cat proxies.conf >> attempts
    test -f ready
}
source shared/edit_route.sh add-domain new.example.org direct
""",
                    ],
                    cwd=root,
                    env=env,
                    check=False,
                    capture_output=True,
                )

            interrupted = root / "interrupted"
            interrupted.touch()
            assert edit().returncode != 0
            assert routing.read_text() == original
            assert not attempts.exists()
            interrupted.unlink()
            assert edit().returncode != 0
            assert routing.read_text() == original
            (root / "ready").touch()
            assert edit().returncode == 0
            updated = original + "new.example.org\n"
            assert routing.read_text() == updated
            assert edit().returncode == 0
            assert attempts.read_text() == updated * 2
            assert not list(root.glob(".route.*"))

    def test_route_edit_preserves_concurrent_changes_without_committing(self) -> None:
        for phase in ("edit", "restart"):
            with self.subTest(phase=phase), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                env = self.github_commands(root, "missing")
                env.update(PATH=env["PATH"] + os.pathsep + os.defpath, NO_GIT="1")
                (root / "shared").symlink_to(REPO / "shared")
                routing = root / "proxies.conf"
                original = "[direct.domains]\nexample.org\n"
                routing.write_text(original)
                result = subprocess.run(
                    [
                        "/bin/bash",
                        "-c",
                        """
source shared/common.sh
phase=$1
uv() {
    command uv "$@" || return "$?"
    if [[ $phase == edit ]]; then echo other.example >> proxies.conf; fi
}
restart_proxy() { echo other.example >> proxies.conf; }
git_commit_and_push() { touch committed; }
source shared/edit_route.sh add-domain new.example direct
""",
                        "check",
                        phase,
                    ],
                    cwd=root,
                    env=env,
                    check=False,
                    capture_output=True,
                )
                assert result.returncode != 0
                assert b"routing changed" in result.stderr
                added = "new.example\n" if phase == "restart" else ""
                assert routing.read_text() == original + added + "other.example\n"
                assert not (root / "committed").exists()
                assert not list(root.glob(".route.*"))

    def test_add_geosite_does_not_edit_routing_when_extraction_fails(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            env = self.github_commands(root, "missing")
            shared = root / "shared"
            shared.mkdir()
            for name in ("proxies_conf.py", "extract_rule_sets.py"):
                shutil.copy2(REPO / "shared" / name, shared / name)
            geodata = root / "geodata"
            geodata.mkdir()
            rules = root / "rules"
            rules.mkdir()
            routing = root / "proxies.conf"
            original = "[direct.geosites]\nexisting\n"
            routing.write_text(original)
            script = (
                'source "$1"; restart_proxy() { touch restarted; }; '
                'source "$2" add-geosite "GEOSITE:Booking" "$3"'
            )
            env.update(
                PATH=env["PATH"] + os.pathsep + os.defpath,
                NO_GIT="1",
                GEODATA_DIR=str(geodata),
                RULE_SET_DIR=str(rules),
                SINGBOX_BIN=str(root / "sing-box"),
            )
            with ZipFile(geodata / "sing-box.zip", "w") as archive:
                archive.writestr("rule-set-geosite/geosite-booking.srs", b"booking")

            def add(tag: str = "direct") -> subprocess.CompletedProcess:
                return subprocess.run(
                    [
                        "/bin/bash",
                        "-c",
                        script,
                        "check",
                        str(REPO / "shared/common.sh"),
                        str(REPO / "shared/edit_route.sh"),
                        tag,
                    ],
                    cwd=root,
                    env=env,
                    check=False,
                    capture_output=True,
                    text=True,
                )

            failed = add()
            assert failed.returncode != 0
            assert "geosite-existing.srs not found" in failed.stderr
            assert routing.read_text() == original
            assert not list(rules.iterdir())
            assert not (root / "restarted").exists()
            with ZipFile(geodata / "sing-box.zip", "a") as archive:
                archive.writestr("rule-set-geosite/geosite-existing.srs", b"existing")
            assert add("unknown").returncode != 0
            assert not list(rules.iterdir())
            valid = add()
            assert valid.returncode == 0, valid.stderr
            assert routing.read_text() == "[direct.geosites]\nbooking\nexisting\n"
            assert (rules / "geosite-booking.srs").read_bytes() == b"booking"
            (root / "restarted").unlink()
            (geodata / "sing-box.zip").unlink()
            assert add().returncode == 0
            assert not (root / "restarted").exists()

    def test_rule_set_extraction_preserves_working_files_on_missing_category(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            config = root / "proxies.conf"
            config.write_text("[direct.geosites]\nexample\n[direct.geoips]\nxx\n")
            archive = root / "sing-box.zip"
            rules = root / "rules"
            rules.mkdir()
            old = rules / "geosite-example.srs"
            old.write_bytes(b"old")
            stale = rules / "geoip-stale.srs"
            stale.write_bytes(b"stale")
            legacy = rules / "geosite-example.json"
            legacy.write_bytes(b"legacy")

            def run_extraction(*flags: str) -> subprocess.CompletedProcess:
                return subprocess.run(
                    [
                        sys.executable,
                        str(REPO / "shared/extract_rule_sets.py"),
                        str(archive),
                        str(rules),
                        str(config),
                        *flags,
                    ],
                    check=False,
                    capture_output=True,
                )

            with ZipFile(archive, "w") as data:
                data.writestr("rule-set-geosite/geosite-example.srs", b"new")
            assert run_extraction().returncode != 0
            assert old.read_bytes() == b"old"
            assert stale.read_bytes() == b"stale"

            with ZipFile(archive, "a") as data:
                data.writestr("unused", b"test-unused-member")
                data.writestr("rule-set-geoip/geoip-xx.srs", b"ip")
            valid_archive = archive.read_bytes()
            archive.write_bytes(
                valid_archive.replace(b"test-unused-member", b"bad--unused-member")
            )
            assert run_extraction("--check-archive").returncode != 0
            assert old.read_bytes() == b"old"
            assert stale.read_bytes() == b"stale"

            archive.write_bytes(valid_archive)
            assert run_extraction("--check-archive").returncode == 0
            assert old.read_bytes() == b"new"
            assert (rules / "geoip-xx.srs").read_bytes() == b"ip"
            assert stale.read_bytes() == b"stale"
            assert legacy.read_bytes() == b"legacy"
            inode = old.stat().st_ino
            assert run_extraction().returncode == 0
            assert old.stat().st_ino == inode

    def github_commands(self, root: Path, mode: str) -> dict[str, str]:
        directory = root / "bin"
        directory.mkdir()
        log = root / "calls"
        log.touch()
        if mode != "missing":
            gh = directory / "gh"
            gh.write_text(
                """#!/bin/sh
printf '%s\\n' "$1" >> "$CALL_LOG"
[ "$GH_TELEMETRY" = 0 ] && [ "$GH_PROMPT_DISABLED" = 1 ] || exit 90
[ "$GH_NO_UPDATE_NOTIFIER" = 1 ] || exit 90
if [ "$1" = auth ]; then
    [ "$2" = status ] && [ "$3" = --active ] &&
        [ "$4" = --hostname ] && [ "$5" = github.com ] || exit 90
    [ "$GH_MODE" != unauth ]
    exit $?
fi
case "$1:$GH_MODE" in
    api:fail|release:asset-fail) printf partial; exit 1 ;;
    api:empty|release:asset-empty) exit 0 ;;
    api:stall) printf '%s' "$$" > "$CALL_LOG.pid"; exec "$SLEEP_BIN" 30 ;;
esac
case "$1" in
    release)
        [ "$2" = download ] && [ "$3" = v1.2.3 ] || exit 90
        case "$*" in *sing-box.zip*) TEST_ASSET=${TEST_RULES:-$TEST_ASSET} ;; esac
        while [ "$#" -gt 1 ] && [ "$1" != --output ]; do shift; done
        [ "$1" = --output ] || exit 90
        if [ "$2" != - ]; then exec > "$2"; fi
        if [ -n "$TEST_ASSET" ]; then exec /bin/cat "$TEST_ASSET"; fi
        printf '\\000\\377gh' ;;
    api) printf 'v1.2.3\\n' ;;
    *) exit 90 ;;
esac
""",
            )
            gh.chmod(0o700)
        curl = directory / "curl"
        curl.write_text("#!/bin/sh\nprintf 'curl\\n' >> \"$CALL_LOG\"\nexit 1\n")
        curl.chmod(0o700)
        (directory / "curl.exe").symlink_to(curl)
        uv = directory / "uv"
        uv.write_text(f'#!/bin/sh\nshift 3\nexec {shlex.quote(sys.executable)} "$@"\n')
        uv.chmod(0o700)
        return {
            **os.environ,
            "PATH": str(directory),
            "CALL_LOG": str(log),
            "GH_MODE": mode,
            "SLEEP_BIN": shutil.which("sleep") or "/bin/sleep",
            "POWERSHELL_TELEMETRY_OPTOUT": "1",
        }

    def test_linux_root_uses_checkout_owner_for_github(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            env = self.github_commands(root, "success")
            directory = Path(env["PATH"])
            for name, output in (
                ("stat", "1234"),
                ("getent", "tester:x:1234:1234::/home/tester:/bin/sh"),
            ):
                command = directory / name
                command.write_text(f"#!/bin/sh\nprintf '%s\\n' '{output}'\n")
                command.chmod(0o700)
            result = subprocess.run(
                [
                    "/bin/bash",
                    "-c",
                    'source "$1"; github_prepare 0 linux-gnu; '
                    'printf "%s\\n" "${github_cli[@]}"',
                    "check",
                    str(REPO / "shared/github.sh"),
                ],
                cwd=root,
                env=env,
                check=False,
                capture_output=True,
                text=True,
            )
            assert result.returncode == 0, result.stderr
            assert result.stdout.splitlines() == [
                "runuser",
                "-u",
                "tester",
                "--",
                "env",
                "HOME=/home/tester",
                "XDG_RUNTIME_DIR=/run/user/1234",
                "DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1234/bus",
                "gh",
            ]
            (directory / "getent").write_text("#!/bin/sh\nexit 1\n")
            failed = subprocess.run(
                [
                    "/bin/bash",
                    "-c",
                    'source "$1"; github_prepare 0 linux-gnu',
                    "check",
                    str(REPO / "shared/github.sh"),
                ],
                cwd=root,
                env=env,
                check=False,
                capture_output=True,
            )
            assert failed.returncode != 0

    def test_github_downloads_require_authenticated_gh(self) -> None:
        self.check_downloads("unix")

    def test_powershell_github_downloads_preserve_binary_output(self) -> None:
        self.check_downloads("windows")

    def check_downloads(self, platform: str) -> None:
        for mode, calls in [
            ("success", ["auth", "api", "release"]),
            ("asset-fail", ["auth", "api", "release"]),
            ("asset-empty", ["auth", "api", "release"]),
            ("fail", ["auth", "api"]),
            ("empty", ["auth", "api"]),
            ("stall", ["auth", "api"]),
            ("unauth", ["auth"]),
            ("missing", []),
        ]:
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                env = self.github_commands(root, mode)
                asset = root / "test release.zip"
                with ZipFile(asset, "w") as archive:
                    archive.writestr(
                        "rule-set-geosite/geosite-example.srs", b"\x00\xffgh"
                    )
                env["TEST_ASSET"] = str(asset)
                result = self.run_refresh(root, platform, env)
                assert (result.returncode == 0) == (mode == "success"), result.stderr
                assert "GitHub CLI environment not restored" not in result.stderr
                assert (root / "calls").read_text().splitlines() == calls
                runtime = root / platform / "runtime"
                cached = runtime / "geodata/sing-box.zip"
                if mode == "success":
                    assert cached.read_bytes() == asset.read_bytes()
                    rule = runtime / "rule-sets/geosite-example.srs"
                    assert rule.read_bytes() == b"\x00\xffgh"
                else:
                    assert not cached.exists()
                if mode == "stall":
                    pid = (root / "calls.pid").read_text()
                    assert (
                        subprocess.run(
                            ["/bin/kill", "-0", pid], check=False, capture_output=True
                        ).returncode
                        != 0
                    )

    def run_refresh(
        self, root: Path, platform: str, env: dict[str, str]
    ) -> subprocess.CompletedProcess:
        (root / "shared").symlink_to(REPO / "shared")
        (root / "proxies.conf").write_text("[direct.geosites]\nexample\n")
        if platform == "windows":
            pwsh = shutil.which("pwsh")
            if not pwsh:
                self.skipTest("PowerShell is not installed")
            windows = root / "windows"
            windows.mkdir(exist_ok=True)
            for name in ("common.ps1", "update_geodata.ps1"):
                shutil.copy2(REPO / "windows" / name, windows / name)
            script = """
$ErrorActionPreference = 'Stop'
$env:GH_TELEMETRY = 'previous'
$env:GH_PROMPT_DISABLED = 'previous'
$env:GH_NO_UPDATE_NOTIFIER = 'previous'
try {
    & ./windows/update_geodata.ps1
} finally {
    if ($env:GH_TELEMETRY -ne 'previous' -or $env:GH_PROMPT_DISABLED -ne 'previous' -or
        $env:GH_NO_UPDATE_NOTIFIER -ne 'previous') {
        throw 'GitHub CLI environment not restored'
    }
}
"""
            command = [pwsh, "-NoProfile", "-NonInteractive", "-Command", script]
        else:
            command = [
                "/bin/bash",
                "-euc",
                "source shared/github.sh; RUNTIME_DIR=unix/runtime; update_releases",
            ]
        return subprocess.run(
            command,
            cwd=root,
            env=env,
            check=False,
            capture_output=True,
            text=True,
            timeout=20,
        )

    def test_failed_geodata_download_keeps_cached_archive(self) -> None:
        self.check_cached_archive("unix")

    def test_powershell_failed_geodata_keeps_cached_archive(self) -> None:
        self.check_cached_archive("windows")

    def check_cached_archive(self, platform: str) -> None:
        for mode in ("success", "asset-fail", "fail", "missing", "unauth"):
            with (
                self.subTest(mode=mode),
                tempfile.TemporaryDirectory() as temporary,
            ):
                root = Path(temporary)
                env = self.github_commands(root, mode)
                runtime = root / platform / "runtime"
                geodata = runtime / "geodata"
                geodata.mkdir(parents=True)
                old = geodata / "sing-box.zip"
                with ZipFile(old, "w") as archive:
                    archive.writestr("rule-set-geosite/geosite-example.srs", b"rule")
                original = old.read_bytes()
                if mode != "asset-fail":
                    os.utime(old, (0, 0))
                result = self.run_refresh(root, platform, env)
                assert result.returncode == 0, result.stderr
                assert old.read_bytes() == original
                assert (
                    runtime / "rule-sets/geosite-example.srs"
                ).read_bytes() == b"rule"
                calls = (root / "calls").read_text().splitlines()
                assert "curl" not in calls
                if mode == "asset-fail":
                    assert "release" in calls

    def run_install(
        self, root: Path, env: dict[str, str], arch: str, *args: str
    ) -> None:
        subprocess.run(
            [
                sys.executable,
                REPO / "shared/releases.py",
                root / "runtime",
                "--install",
                arch,
                *args,
            ],
            cwd=root,
            env=env,
            capture_output=True,
            check=True,
        )

    def test_failed_singbox_update_keeps_installed_binary(self) -> None:
        for mode in ("fail", "success"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                env = self.github_commands(root, mode)
                runtime = root / "runtime"
                binary = runtime / "bin/sing-box"
                binary.parent.mkdir(parents=True)
                binary.write_text("#!/bin/sh\nexit 0\n")
                binary.chmod(0o700)
                sentinel = binary.parent / ".version"
                sentinel.write_text("1.0.0")
                self.run_install(root, env, "linux-amd64", "--skip-geodata")
                assert binary.read_text() == "#!/bin/sh\nexit 0\n"
                assert sentinel.read_text() == "1.0.0"
                assert list(runtime.iterdir()) == [binary.parent]
                assert "curl" not in (root / "calls").read_text().splitlines()

    def test_refresh_rejects_unreadable_rules_before_replacing_live_files(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            env = self.github_commands(root, "success")
            runtime = root / "unix/runtime"
            binary = runtime / "bin/sing-box"
            binary.parent.mkdir(parents=True)
            binary.write_text('#!/bin/sh\n[ "$1" = check ] && exit 1\n')
            binary.chmod(0o700)
            rule = runtime / "rule-sets/geosite-example.srs"
            rule.parent.mkdir()
            rule.write_bytes(b"working")
            cached = runtime / "geodata/sing-box.zip"
            cached.parent.mkdir()
            asset = root / "fresh.zip"
            for path, data in [(cached, b"working"), (asset, b"SRS\x01truncated")]:
                with ZipFile(path, "w") as archive:
                    archive.writestr("rule-set-geosite/geosite-example.srs", data)
            env["TEST_ASSET"] = str(asset)
            original = cached.read_bytes()
            result = self.run_refresh(root, "unix", env)
            assert result.returncode == 0, result.stderr
            assert "Using cached geodata" in result.stderr
            assert cached.read_bytes() == original
            assert rule.read_bytes() == b"working"
            assert list(rule.parent.iterdir()) == [rule]

    def test_setup_repairs_a_recent_broken_geodata_cache(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            env = self.github_commands(root, "success")
            runtime = root / "runtime"
            binary = runtime / "bin/sing-box"
            binary.parent.mkdir(parents=True)
            binary.write_text("#!/bin/sh\nexit 0\n")
            binary.chmod(0o700)
            binary.with_name(".version").write_text("1.2.3")
            cached = runtime / "geodata/sing-box.zip"
            cached.parent.mkdir()
            (root / "proxies.conf").write_text("[direct.geosites]\nexample\n")
            asset = root / "fresh.zip"
            with ZipFile(asset, "w") as archive:
                archive.writestr("rule-set-geosite/geosite-example.srs", b"rule")
            env["TEST_ASSET"] = str(asset)
            for kind in ("truncated", "missing", "empty"):
                with self.subTest(kind=kind):
                    if kind == "truncated":
                        cached.write_bytes(b"truncated")
                    else:
                        with ZipFile(cached, "w") as archive:
                            if kind == "empty":
                                archive.writestr(
                                    "rule-set-geosite/geosite-example.srs", b""
                                )
                    self.run_install(root, env, "linux-amd64")
                    assert cached.read_bytes() == asset.read_bytes()
                    assert (
                        runtime / "rule-sets/geosite-example.srs"
                    ).read_bytes() == b"rule"

    def test_first_install_rechecks_rules_with_the_staged_binary(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            env = self.github_commands(root, "success")
            runtime = root / "runtime"
            cached = runtime / "geodata/sing-box.zip"
            rule = runtime / "rule-sets/geosite-example.srs"
            cached.parent.mkdir(parents=True)
            rule.parent.mkdir()
            rule.write_bytes(b"truncated")
            (root / "proxies.conf").write_text("[direct.geosites]\nexample\n")
            rules = root / "fresh.zip"
            for path, data in [(cached, b"truncated"), (rules, b"working")]:
                with ZipFile(path, "w") as archive:
                    archive.writestr("rule-set-geosite/geosite-example.srs", data)
            asset = root / "binary.tar.gz"
            env.update(TEST_ASSET=str(asset), TEST_RULES=str(rules))
            binary = root / "sing-box"
            binary.write_text(
                f"#!/bin/sh\nexec {shlex.quote(sys.executable)} -c '"
                "import json, sys; from pathlib import Path; "
                'rule = json.load(sys.stdin)["route"]["rule_set"][0]; '
                'sys.exit(Path(rule["path"]).read_bytes() != b"working")\'\n'
            )
            binary.chmod(0o700)
            with tarfile.open(asset, "w:gz") as archive:
                archive.add(binary, "sing-box-1.2.3-darwin-arm64/sing-box")
            self.run_install(
                root, env, "darwin-arm64", "--destination", str(root / "stage")
            )
            assert rule.read_bytes() == b"working"
            assert cached.read_bytes() == rules.read_bytes()

    def test_restart_stages_only_the_executable_and_version(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            env = self.github_commands(root, "success")
            asset = root / "binary.tar.gz"
            env["TEST_ASSET"] = str(asset)
            binary = root / "sing-box"
            binary.write_bytes(b"candidate")
            binary.chmod(0o700)
            with tarfile.open(asset, "w:gz") as archive:
                archive.add(binary, "sing-box-1.2.3-darwin-arm64/sing-box")
                archive.add(binary, "sing-box-1.2.3-darwin-arm64/other")
            stage = root / "stage"
            self.run_install(
                root, env, "darwin-arm64", "--destination", str(stage), "--skip-geodata"
            )
            assert {p.name for p in stage.iterdir()} == {"sing-box", ".version"}
            assert (stage / ".version").read_text() == "1.2.3"
            assert (stage / "sing-box").read_bytes() == b"candidate"
            assert os.access(stage / "sing-box", os.X_OK)

    def test_failed_generation_or_validation_preserves_working_config(self) -> None:
        for generator_exit, validator_exit in [(42, 0), (0, 43), (0, 0)]:
            with (
                self.subTest(generator=generator_exit, validator=validator_exit),
                tempfile.TemporaryDirectory() as temporary,
            ):
                root = Path(temporary)
                (root / "shared").symlink_to(REPO / "shared")
                platform = "macos" if sys.platform == "darwin" else "linux"
                runtime = root / platform / "runtime"
                validator = runtime / "bin/sing-box"
                validator.parent.mkdir(parents=True)
                config = runtime / "config.json"
                config.write_text("working config")
                generator = runtime.parent / "generate_config.sh"
                generator.write_text(f"printf 'new config'\nexit {generator_exit}\n")
                validator.write_text(f"#!/bin/sh\nexit {validator_exit}\n")
                validator.chmod(0o700)
                result = subprocess.run(
                    [
                        "/bin/bash",
                        "-c",
                        "source shared/runtime.sh; "
                        "restart_service() { touch restarted; }; "
                        "activate_proxy",
                    ],
                    cwd=root,
                    check=False,
                    capture_output=True,
                    text=True,
                )
                assert result.returncode == (generator_exit or validator_exit)
                assert config.read_text() == (
                    "working config" if result.returncode else "new config"
                )
                assert (root / "restarted").exists() == (result.returncode == 0)
                if not result.returncode:
                    assert config.stat().st_mode & 0o077 == 0
                assert not list(runtime.glob(".restart.*"))

    def test_failed_activation_restores_config_before_retry(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "shared").symlink_to(REPO / "shared")
            platform = "macos" if sys.platform == "darwin" else "linux"
            runtime = root / platform / "runtime"
            binary = runtime / "bin/sing-box"
            binary.parent.mkdir(parents=True)
            binary.write_text("#!/bin/sh\nexit 0\n")
            binary.chmod(0o700)
            config = runtime / "config.json"
            config.write_text("original\n")
            (runtime.parent / "generate_config.sh").write_text("echo candidate\n")
            result = subprocess.run(
                [
                    "/bin/bash",
                    "-c",
                    """
source shared/runtime.sh
restart_service() {
    cat "$SINGBOX_CONFIG" >> attempts
    grep -qx original "$SINGBOX_CONFIG"
}
activate_proxy
""",
                ],
                cwd=root,
                check=False,
                capture_output=True,
                text=True,
            )
            assert result.returncode != 0
            assert (root / "attempts").read_text() == "candidate\noriginal\n"
            assert config.read_text() == "original\n"
            assert not list(runtime.glob(".restart.*"))

    def test_setup_rejects_bad_candidate_before_updating_installed_version(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            env = self.github_commands(root, "success")
            platform = "macos" if sys.platform == "darwin" else "linux"
            runtime = root / platform / "runtime"
            (root / "shared").symlink_to(REPO / "shared")
            installed = runtime / "bin/sing-box"
            installed.parent.mkdir(parents=True)
            installed.write_text("#!/bin/sh\nexit 0\n")
            installed.chmod(0o700)
            version = installed.with_name(".version")
            version.write_text("1.0.0")
            config = runtime / "config.json"
            config.write_text("original")
            (runtime.parent / "generate_config.sh").write_text("echo candidate\n")
            candidate = root / "candidate"
            candidate.write_text("#!/bin/sh\nprintf '%s' \"$1\" > attempted\nexit 1\n")
            candidate.chmod(0o700)
            asset = root / "binary.tar.gz"
            with tarfile.open(asset, "w:gz", dereference=True) as archive:
                for arch in (
                    "darwin-arm64",
                    "darwin-amd64",
                    "linux-amd64",
                    "linux-arm64",
                ):
                    archive.add(candidate, f"sing-box-1.2.3-{arch}/sing-box")
            env.update(
                PATH=env["PATH"] + os.pathsep + os.defpath,
                PROXIES_CFG_MODE="travel-tcp",
                TEST_ASSET=str(asset),
            )
            result = subprocess.run(
                [
                    "/bin/bash",
                    "-euc",
                    "source shared/runtime.sh; activate_proxy -Setup",
                ],
                cwd=root,
                env=env,
                check=False,
                capture_output=True,
            )
            assert result.returncode != 0
            assert (root / "attempted").read_text() == "check"
            assert version.read_text() == "1.0.0"
            assert installed.read_text() == "#!/bin/sh\nexit 0\n"
            assert config.read_text() == "original"
            assert not list(runtime.glob(".restart.*"))

    def test_initial_network_failure_restores_previously_running_proxy(self) -> None:
        connection_failed = 7
        for was_running in ["0", "1"]:
            with (
                self.subTest(was_running=was_running),
                tempfile.TemporaryDirectory() as temporary,
            ):
                root = Path(temporary)
                (root / "shared").symlink_to(REPO / "shared")
                marker = root / "proxy-down"
                teardown = root / "teardown.sh"
                teardown.write_text(f'touch "{marker}"\n')
                setup = root / "setup.sh"
                setup.write_text(f'rm -f "{marker}"\n')
                curl = root / "curl"
                curl.write_text(f"#!/bin/sh\nexit {connection_failed}\n")
                curl.chmod(0o700)
                result = subprocess.run(
                    ["bash", "shared/test_core.sh"],
                    cwd=root,
                    check=False,
                    capture_output=True,
                    text=True,
                    env={
                        **os.environ,
                        "PATH": str(root) + os.pathsep + os.environ["PATH"],
                        "SETUP": str(setup),
                        "TEARDOWN": str(teardown),
                        "PROXY_WAS_RUNNING": was_running,
                    },
                )
                assert result.returncode == connection_failed, result.stderr
                assert marker.exists() == (was_running == "0")

    def test_termination_restores_proxy_and_preserves_signal_exit_status(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "shared").symlink_to(REPO / "shared")
            down = root / "proxy-down"
            ready = root / "probe-started"
            teardown = root / "teardown.sh"
            teardown.write_text(f'touch "{down}"\n')
            setup = root / "setup.sh"
            setup.write_text(f'rm -f "{down}"\n')
            curl = root / "curl"
            curl.write_text(
                f"#!/bin/sh\nexec {shlex.quote(sys.executable)} -c "
                '\'import signal, pathlib; pathlib.Path("probe-started").touch(); '
                "signal.pause()'\n"
            )
            curl.chmod(0o700)
            with subprocess.Popen(
                ["bash", "shared/test_core.sh"],
                cwd=root,
                env={
                    **os.environ,
                    "PATH": str(root) + os.pathsep + os.environ["PATH"],
                    "SETUP": str(setup),
                    "TEARDOWN": str(teardown),
                    "PROXY_WAS_RUNNING": "1",
                },
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                start_new_session=True,
            ) as process:
                try:
                    deadline = time.monotonic() + 5
                    while not ready.exists() and time.monotonic() < deadline:
                        time.sleep(0.01)
                    assert ready.exists(), "Probe did not start"
                    os.killpg(process.pid, signal.SIGTERM)
                    process.communicate(timeout=5)
                    assert process.returncode == 128 + signal.SIGTERM
                    assert not down.exists()
                finally:
                    if process.poll() is None:
                        os.killpg(process.pid, signal.SIGKILL)
                        process.communicate()
