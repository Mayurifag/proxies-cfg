# ruff: noqa: INP001, S101, S603, S607

from __future__ import annotations

import os
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from zipfile import ZipFile

REPO = Path(__file__).resolve().parent.parent


@unittest.skipUnless(os.name == "posix", "Bash lifecycle runs on Unix")
class LifecycleTest(unittest.TestCase):
    def use_real_python(self, directory: Path) -> None:
        uv = directory / "uv"
        uv.unlink()
        uv.write_text(f'#!/bin/sh\nshift 3\nexec {shlex.quote(sys.executable)} "$@"\n')
        uv.chmod(0o700)

    def test_status_without_config_on_all_platforms(self) -> None:
        jq = shutil.which("jq")
        if not jq:
            self.skipTest("jq is not installed")
        pwsh = shutil.which("pwsh")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            shared = root / "shared"
            windows = root / "windows"
            runtime = windows / "runtime"
            shared.mkdir()
            windows.mkdir()
            runtime.mkdir()
            shutil.copy2(REPO / "shared/config_status.jq", shared)
            for name in ("common.ps1", "status.ps1"):
                shutil.copy2(REPO / "windows" / name, windows / name)
            (windows / "common.ps1").write_text(
                "$Script:RepoRoot = "
                "(Resolve-Path (Join-Path $PSScriptRoot '..')).Path\n"
                "$Script:RuntimeDir = Join-Path $PSScriptRoot 'runtime'\n"
                "$Script:SingboxConfig = Join-Path $RuntimeDir 'config.json'\n"
                "$Script:TaskNameSingbox = 'proxies-cfg-singbox'\n"
                "$Script:TaskNameGeodata = 'proxies-cfg-geodata'\n"
                "$Script:TunAdapterName = 'singbox_tun'\n"
            )
            (windows / "status.ps1").write_text(
                (windows / "status.ps1")
                .read_text()
                .replace(
                    '. "$PSScriptRoot\\common.ps1"',
                    '. "$PSScriptRoot\\common.ps1"\n'
                    "function Get-ScheduledTask { return $null }\n"
                    "function Get-Process { return $null }\n"
                    "function Get-NetAdapter { return $null }",
                )
            )
            result = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    "import subprocess, sys; "
                    "subprocess.run([sys.argv[1], '-er', '--argjson', 'summary', "
                    "'true', '-f', sys.argv[2], '-n'], check=True)",
                    jq,
                    str(shared / "config_status.jq"),
                ],
                cwd=root,
                check=False,
                capture_output=True,
                text=True,
            )
            assert result.returncode == 0, result.stderr
            assert "No installed proxy config." in result.stdout
            if not pwsh:
                self.skipTest("PowerShell is not installed; jq no-config path passed")
            env = {
                **os.environ,
                "PATH": os.pathsep.join([str(Path(jq).parent), os.defpath]),
            }
            result = subprocess.run(
                [
                    pwsh,
                    "-NoProfile",
                    "-NonInteractive",
                    "-File",
                    str(windows / "status.ps1"),
                ],
                cwd=root,
                env=env,
                check=False,
                capture_output=True,
                text=True,
                timeout=20,
            )
            assert result.returncode == 0, result.stderr
            assert "No installed proxy config." in result.stdout

    def test_add_geosite_does_not_edit_routing_when_extraction_fails(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            env = self.github_commands(root, "missing")
            self.use_real_python(Path(env["PATH"]))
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
                'source "$2" add-geosite "GEOSITE:Booking" direct'
            )
            env.update(
                PATH=env["PATH"] + os.pathsep + os.defpath,
                NO_GIT="1",
                GEODATA_DIR=str(geodata),
                RULE_SET_DIR=str(rules),
            )
            with ZipFile(geodata / "sing-box.zip", "w") as archive:
                archive.writestr("rule-set-geosite/geosite-booking.srs", b"booking")

            def add() -> subprocess.CompletedProcess:
                return subprocess.run(
                    [
                        "/bin/bash",
                        "-c",
                        script,
                        "check",
                        str(REPO / "shared/common.sh"),
                        str(REPO / "shared/edit_route.sh"),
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
            valid = add()
            assert valid.returncode == 0, valid.stderr
            assert routing.read_text() == "[direct.geosites]\nbooking\nexisting\n"
            assert (root / "restarted").exists()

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
        while [ "$#" -gt 1 ] && [ "$1" != --output ]; do shift; done
        [ "$1" = --output ] || exit 90
        if [ "$2" != - ]; then exec > "$2"; fi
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
        uv = shutil.which("uv")
        assert uv, "uv is required"
        (directory / "uv").symlink_to(uv)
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
        script = (
            'source "$1"; github_connect && tag=$(github_latest_tag owner/repo) && '
            'github_release_download owner/repo "$tag" asset.tar.gz "$2"'
        )
        for mode, calls in self.github_cases():
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                env = self.github_commands(root, mode)
                destination = root / "download"
                result = subprocess.run(
                    [
                        "/bin/bash",
                        "-c",
                        script,
                        "check",
                        str(REPO / "shared/github.sh"),
                        str(destination),
                    ],
                    env=env,
                    check=False,
                    capture_output=True,
                    text=True,
                    timeout=15,
                )
                assert (result.returncode == 0) == (mode == "success"), result.stderr
                self.check_github_calls(root, mode, calls, destination)

    def github_cases(self) -> list[tuple[str, list[str]]]:
        return [
            ("success", ["auth", "api", "release"]),
            ("asset-fail", ["auth", "api", "release"]),
            ("asset-empty", ["auth", "api", "release"]),
            ("fail", ["auth", "api"]),
            ("empty", ["auth", "api"]),
            ("stall", ["auth", "api"]),
            ("unauth", ["auth"]),
            ("missing", []),
        ]

    def check_github_calls(
        self, root: Path, mode: str, expected: list[str], destination: Path
    ) -> None:
        assert (root / "calls").read_text().splitlines() == expected
        if mode == "success":
            assert destination.read_bytes() == b"\x00\xffgh"
        if mode == "stall":
            pid = (root / "calls.pid").read_text()
            assert (
                subprocess.run(
                    ["/bin/kill", "-0", pid], check=False, capture_output=True
                ).returncode
                != 0
            )

    def test_failed_geodata_download_keeps_cached_archive(self) -> None:
        for mode in ("success", "asset-fail", "fail", "missing", "unauth"):
            with (
                self.subTest(mode=mode),
                tempfile.TemporaryDirectory() as temporary,
            ):
                root = Path(temporary)
                env = self.github_commands(root, mode)
                directory = Path(env["PATH"])
                self.use_real_python(directory)
                geodata = root / "geodata"
                geodata.mkdir()
                old = geodata / "sing-box.zip"
                with ZipFile(old, "w") as archive:
                    archive.writestr("rule-set-geosite/geosite-example.srs", b"rule")
                original = old.read_bytes()
                os.utime(old, (0, 0))
                config = root / "proxies.conf"
                config.write_text("[direct.geosites]\nexample\n")
                env.update(
                    PATH=str(directory) + os.pathsep + os.defpath,
                    GEODATA_DIR=str(geodata),
                    RULE_SET_DIR=str(root / "rules"),
                    SINGBOX_LOG=str(root / "singbox.log"),
                    PROXIES_CONF=str(config),
                )
                result = subprocess.run(
                    ["/bin/bash", "shared/update_geodata_core.sh"],
                    cwd=REPO,
                    env=env,
                    check=False,
                    capture_output=True,
                    text=True,
                )
                assert result.returncode == 0, result.stderr
                assert old.read_bytes() == original
                assert (root / "rules/geosite-example.srs").read_bytes() == b"rule"
                assert "curl" not in (root / "calls").read_text().splitlines()

    def test_failed_singbox_update_keeps_installed_binary(self) -> None:
        for mode in ("fail", "success"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                env = self.github_commands(root, mode)
                directory = Path(env["PATH"])
                runtime = root / "runtime"
                binary = runtime / "bin/sing-box"
                binary.parent.mkdir(parents=True)
                binary.write_text("#!/bin/sh\nexit 0\n")
                binary.chmod(0o700)
                sentinel = binary.parent / ".version"
                sentinel.write_text("1.0.0")
                env.update(
                    PATH=str(directory) + os.pathsep + os.defpath,
                    RUNTIME_DIR=str(runtime),
                    SINGBOX_BIN=str(binary),
                    SINGBOX_ARCH="linux-amd64",
                )
                result = subprocess.run(
                    ["/bin/bash", "shared/install_singbox.sh"],
                    cwd=REPO,
                    env=env,
                    check=False,
                    capture_output=True,
                    text=True,
                )
                assert result.returncode == 0, result.stderr
                assert binary.read_text() == "#!/bin/sh\nexit 0\n"
                assert sentinel.read_text() == "1.0.0"
                assert list(runtime.iterdir()) == [binary.parent]
                assert "curl" not in (root / "calls").read_text().splitlines()

    def test_powershell_github_downloads_preserve_binary_output(self) -> None:
        pwsh = shutil.which("pwsh")
        if not pwsh:
            self.skipTest("PowerShell is not installed")
        script = r"""
$ErrorActionPreference = 'Stop'
. (Join-Path $env:PROXY_TEST_ROOT 'windows/common.ps1')
$env:GH_TELEMETRY = 'previous'
$env:GH_PROMPT_DISABLED = 'previous'
$env:GH_NO_UPDATE_NOTIFIER = 'previous'
$destination = Join-Path $env:PROXY_TEST_ROOT 'output data.bin'
try {
    $tag = Get-GithubLatestTag -Repo 'owner/repo'
    if (-not $tag) { throw 'lookup failed' }
    Invoke-GithubReleaseDownload -Repo 'owner/repo' -Tag $tag `
            -Asset 'asset.zip' -Destination $destination
} finally {
    if ($env:GH_TELEMETRY -ne 'previous' -or $env:GH_PROMPT_DISABLED -ne 'previous' -or
        $env:GH_NO_UPDATE_NOTIFIER -ne 'previous') {
        throw 'GitHub CLI environment not restored'
    }
}
"""
        for mode, calls in self.github_cases():
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                env = self.github_commands(root, mode)
                windows = root / "windows"
                windows.mkdir()
                shutil.copy2(REPO / "windows/common.ps1", windows / "common.ps1")
                env.update(PROXY_TEST_ROOT=str(root))
                result = subprocess.run(
                    [pwsh, "-NoProfile", "-NonInteractive", "-Command", script],
                    env=env,
                    check=False,
                    capture_output=True,
                    text=True,
                    timeout=20,
                )
                assert (result.returncode == 0) == (mode == "success"), result.stderr
                assert "GitHub CLI environment not restored" not in result.stderr
                self.check_github_calls(root, mode, calls, root / "output data.bin")

    def test_powershell_failed_geodata_keeps_cached_archive(self) -> None:
        pwsh = shutil.which("pwsh")
        if not pwsh:
            self.skipTest("PowerShell is not installed")
        for mode in ("success", "asset-fail", "fail", "missing", "unauth"):
            with (
                self.subTest(mode=mode),
                tempfile.TemporaryDirectory() as temporary,
            ):
                root = Path(temporary)
                env = self.github_commands(root, mode)
                self.use_real_python(Path(env["PATH"]))
                windows = root / "windows"
                shared = root / "shared"
                windows.mkdir()
                shared.mkdir()
                for name in ("common.ps1", "update_geodata.ps1"):
                    shutil.copy2(REPO / "windows" / name, windows / name)
                for name in (
                    "constants.ps1",
                    "extract_rule_sets.py",
                    "proxies_conf.py",
                    "rotate_logs.py",
                ):
                    shutil.copy2(REPO / "shared" / name, shared / name)
                (root / "proxies.conf").write_text("[direct.geosites]\nexample\n")
                geodata = windows / "runtime/geodata"
                geodata.mkdir(parents=True)
                old = geodata / "sing-box.zip"
                with ZipFile(old, "w") as archive:
                    archive.writestr("rule-set-geosite/geosite-example.srs", b"rule")
                original = old.read_bytes()
                os.utime(old, (0, 0))
                result = subprocess.run(
                    [
                        pwsh,
                        "-NoProfile",
                        "-NonInteractive",
                        "-File",
                        str(windows / "update_geodata.ps1"),
                    ],
                    env=env,
                    check=False,
                    capture_output=True,
                    text=True,
                    timeout=20,
                )
                assert result.returncode == 0, result.stderr
                assert old.read_bytes() == original
                assert (
                    windows / "runtime/rule-sets/geosite-example.srs"
                ).read_bytes() == b"rule"
                assert "curl" not in (root / "calls").read_text().splitlines()

    def test_failed_generation_or_validation_preserves_working_config(self) -> None:
        for generator_exit, validator_exit in [(42, 0), (0, 43), (0, 0)]:
            with (
                self.subTest(generator=generator_exit, validator=validator_exit),
                tempfile.TemporaryDirectory() as temporary,
            ):
                root = Path(temporary)
                config = root / "config.json"
                config.write_text("working config")
                generator = root / "generate.sh"
                generator.write_text(f"printf 'new config'\nexit {generator_exit}\n")
                validator = root / "sing-box"
                validator.write_text(f"#!/bin/sh\nexit {validator_exit}\n")
                validator.chmod(0o700)
                result = subprocess.run(
                    [
                        "bash",
                        "-c",
                        f'source "{REPO}/shared/common.sh"; '
                        'RUNTIME_DIR="$1"; GENERATE_CONFIG="$2"; '
                        'SINGBOX_CONFIG="$3"; SINGBOX_BIN="$4"; '
                        "generate_singbox_config",
                        "check",
                        str(root),
                        str(generator),
                        str(config),
                        str(validator),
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
                assert not list(root.glob("config.json.*"))

    def test_initial_network_failure_restores_previously_running_proxy(self) -> None:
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
                curl.write_text("#!/bin/sh\nexit 7\n")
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
                assert result.returncode == 7, result.stderr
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
            curl.write_text(f'#!/bin/sh\ntouch "{ready}"\nsleep 30\n')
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
                    assert process.returncode == 143
                    assert not down.exists()
                finally:
                    if process.poll() is None:
                        os.killpg(process.pid, signal.SIGKILL)
                        process.communicate()
