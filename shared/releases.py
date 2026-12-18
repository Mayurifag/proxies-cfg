#!/usr/bin/env python3
from __future__ import annotations

import argparse
import asyncio
import os
import re
import shutil
import sys
import tarfile
import tempfile
import time
from pathlib import Path
from typing import TYPE_CHECKING
from zipfile import ZipFile

from extract_rule_sets import ZIP_ERRORS, InvalidRuleSetError, RuleSets
from rotate_logs import rotate_logs

if TYPE_CHECKING:
    from typing import BinaryIO

SINGBOX = "shtorm-7/sing-box-extended"
GEODATA = "runetfreedom/russia-v2ray-rules-dat"
DAY = 24 * 60 * 60
ARCHIVE_ERRORS = (OSError, ValueError, *ZIP_ERRORS)


class GitHub:
    def __init__(self, command: list[str]) -> None:
        self.command = command
        self.env = {
            **os.environ,
            "GH_TELEMETRY": "0",
            "GH_PROMPT_DISABLED": "1",
            "GH_NO_UPDATE_NOTIFIER": "1",
        }

    async def run(self, *args: str, output: BinaryIO | None = None) -> bytes:
        if not self.command:
            msg = "GitHub account unavailable"
            raise OSError(msg)
        process = await asyncio.create_subprocess_exec(
            *self.command,
            *args,
            env=self.env,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=output or asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            async with asyncio.timeout(None if output else 5):
                data, _ = await process.communicate()
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()
        if process.returncode:
            msg = f"gh {args[0]} failed"
            raise OSError(msg)
        return data or b""

    async def latest(self, repo: str) -> str:
        raw = await self.run(
            "api",
            "--hostname",
            "github.com",
            f"repos/{repo}/releases/latest",
            "--jq",
            ".tag_name",
        )
        tag = raw.decode("ascii").strip()
        if not re.fullmatch(r"v?[0-9][0-9A-Za-z._+-]*", tag):
            msg = "invalid release tag"
            raise ValueError(msg)
        return tag

    async def download(self, repo: str, tag: str, path: Path) -> None:
        print(f"Downloading {path.name} ({tag})", file=sys.stderr)
        with path.open("wb") as output:
            await self.run(
                "release",
                "download",
                tag,
                "--repo",
                f"github.com/{repo}",
                "--pattern",
                path.name,
                "--output",
                "-",
                output=output,
            )
            if not output.tell():
                msg = "empty release asset"
                raise ValueError(msg)


def unpack_binary(archive: Path, binary: Path) -> None:
    if archive.suffix == ".zip":
        with ZipFile(archive) as source:
            member = f"{archive.stem}/{binary.name}"
            if member not in source.namelist():
                member = binary.name
            with source.open(member) as data, binary.open("wb") as output:
                shutil.copyfileobj(data, output)
    else:
        expected = f"{archive.name.removesuffix('.tar.gz')}/sing-box"
        with tarfile.open(archive, "r:gz") as source:
            for member in source:
                if member.name != expected:
                    continue
                if not member.isfile() or not member.mode & 0o111:
                    msg = "invalid sing-box executable"
                    raise ValueError(msg)
                with source.extractfile(member) as data, binary.open("wb") as output:
                    shutil.copyfileobj(data, output)
        binary.chmod(0o755)
    if not binary.stat().st_size:
        msg = "empty sing-box executable"
        raise ValueError(msg)


def publish_binary(binary: Path, release: str, destination: Path) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    version = binary.with_name(".version")
    version.write_text(release, encoding="ascii")
    binary.replace(destination / binary.name)
    version.replace(destination / version.name)


def usable_binary(path: Path) -> bool:
    return (
        path.is_file()
        and path.stat().st_size > 0
        and (path.suffix == ".exe" or os.access(path, os.X_OK))
    )


async def install(gh: GitHub, installed: Path, arch: str, destination: Path) -> None:
    runtime = installed.parent.parent
    name = installed.name
    version = installed.with_name(".version")
    usable = usable_binary(installed)
    with tempfile.TemporaryDirectory(dir=runtime) as directory:
        stage = Path(directory)
        try:
            tag = await gh.latest(SINGBOX)
            release = tag.removeprefix("v")
            if usable and version.is_file() and version.read_text().strip() == release:
                print(f"sing-box {release} is current", file=sys.stderr)
                return
            extension = "zip" if installed.suffix == ".exe" else "tar.gz"
            asset = stage / f"sing-box-{release}-{arch}.{extension}"
            await gh.download(SINGBOX, tag, asset)
            unpack_binary(asset, stage / name)
        except (*ARCHIVE_ERRORS, KeyError, tarfile.TarError) as exc:
            if not usable:
                msg = f"No usable sing-box binary: {exc}"
                raise OSError(msg) from exc
            print(f"Using installed sing-box: {exc}", file=sys.stderr)
            return
        publish_binary(stage / name, release, destination)


async def refresh(
    gh: GitHub, runtime: Path, binary: Path, *, use_cache: bool, first_install: bool
) -> None:
    rotate_logs(runtime)
    archive = runtime / "geodata/sing-box.zip"
    rules = RuleSets(
        runtime / "rule-sets", Path("proxies.conf"), binary, recheck=first_install
    )
    cached = archive.stat() if archive.is_file() else None
    if use_cache and cached and cached.st_size and time.time() - cached.st_mtime < DAY:
        try:
            await rules.extract(archive)
        except (*ZIP_ERRORS, InvalidRuleSetError) as exc:
            print(f"Replacing unusable geodata cache: {exc}", file=sys.stderr)
            cached = None
        else:
            return
    archive.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=archive.parent) as directory:
        candidate = Path(directory) / archive.name
        try:
            await gh.download(GEODATA, await gh.latest(GEODATA), candidate)
            await rules.extract(candidate, check_archive=True)
        except ARCHIVE_ERRORS as exc:
            if not cached or not cached.st_size:
                msg = f"No usable cached geodata: {exc}"
                raise OSError(msg) from exc
            print(f"Using cached geodata: {exc}", file=sys.stderr)
            await rules.extract(archive)
        else:
            candidate.replace(archive)


async def update(args: argparse.Namespace) -> None:
    runtime = args.runtime
    runtime.mkdir(parents=True, exist_ok=True)
    gh = GitHub(args.gh)
    try:
        await gh.run("auth", "status", "--active", "--hostname", "github.com")
    except OSError:
        gh = GitHub([])
    windows = args.install.startswith("windows-") if args.install else os.name == "nt"
    name = "sing-box.exe" if windows else "sing-box"
    binary = runtime / "bin" / name
    first_install = bool(args.install) and not usable_binary(binary)
    jobs = []
    if args.install:
        destination = args.destination or runtime / "bin"
        installer = install(gh, binary, args.install, destination)
        if first_install:
            await installer
            binary = destination / name
        else:
            jobs.append(installer)
    if not args.skip_geodata:
        jobs.append(
            refresh(
                gh,
                runtime,
                binary,
                use_cache=bool(args.install),
                first_install=first_install,
            )
        )
    await asyncio.gather(*jobs)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("runtime", type=Path)
    parser.add_argument(
        "--install",
        choices=(
            "linux-amd64",
            "linux-arm64",
            "darwin-amd64",
            "darwin-arm64",
            "windows-amd64",
        ),
    )
    parser.add_argument("--destination", type=Path)
    parser.add_argument("--skip-geodata", action="store_true")
    parser.add_argument("--gh", nargs=argparse.REMAINDER, default=["gh"])
    try:
        asyncio.run(update(parser.parse_args()))
    except ARCHIVE_ERRORS as error:
        sys.exit(f"Release update failed: {error}")
