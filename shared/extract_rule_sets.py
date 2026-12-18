#!/usr/bin/env python3
"""Extract the configured sing-box rule sets from the upstream release."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import tempfile
import zlib
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from proxies_conf import all_rule_sets, load, local_rule_set, normalize_geosite

ZIP_ERRORS = (BadZipFile, EOFError, RuntimeError, zlib.error)


class InvalidRuleSetError(ValueError):
    pass


async def validate(binary: Path, paths: list[Path]) -> None:
    config = {"route": {"rule_set": [local_rule_set(path) for path in paths]}}
    process = await asyncio.create_subprocess_exec(
        binary, "check", "-c", "stdin", stdin=asyncio.subprocess.PIPE
    )
    try:
        await process.communicate(json.dumps(config).encode())
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
    if process.returncode:
        msg = "sing-box rejected the downloaded rule sets"
        raise InvalidRuleSetError(msg)


class RuleSets:
    def __init__(
        self,
        destination: Path,
        config: Path,
        binary: Path | None,
        geosite: str | None = None,
        *,
        recheck: bool = False,
    ) -> None:
        self.tags = all_rule_sets(load(config))
        if geosite is not None:
            tag = f"geosite-{normalize_geosite(geosite)}"
            if tag not in self.tags:
                self.tags.append(tag)
        destination.mkdir(parents=True, exist_ok=True)
        self.destination = destination
        self.binary = binary if binary and binary.is_file() else None
        self.recheck = recheck

    def stage(self, source: ZipFile, staging: Path) -> list[Path]:
        staged = []
        for tag in self.tags:
            name = f"{tag}.srs"
            member = f"rule-set-{tag.partition('-')[0]}/{name}"
            try:
                data = source.read(member)
            except KeyError:
                msg = f"rule set {name} not found in the archive"
                raise InvalidRuleSetError(msg) from None
            if not data:
                msg = f"empty rule set: {member}"
                raise InvalidRuleSetError(msg)
            # sing-box watches these files. Don't reload a byte-identical rule set.
            try:
                if not self.recheck and (self.destination / name).read_bytes() == data:
                    continue
            except FileNotFoundError, PermissionError:
                pass
            path = staging / name
            path.write_bytes(data)
            staged.append(path)
        return staged

    async def extract(self, archive: Path, *, check_archive: bool = False) -> None:
        with tempfile.TemporaryDirectory(dir=self.destination) as temporary:
            with ZipFile(archive) as source:
                if check_archive and (member := source.testzip()) is not None:
                    msg = f"corrupt rule-set archive member: {member}"
                    raise InvalidRuleSetError(msg)
                staged = self.stage(source, Path(temporary))
            if staged and self.binary:
                await validate(self.binary, staged)
            for path in staged:
                path.replace(self.destination / path.name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("config", type=Path)
    parser.add_argument("--check-archive", action="store_true")
    parser.add_argument("--geosite", help="also extract this geosite before adding it")
    parser.add_argument("--binary", type=Path)
    args = parser.parse_args()
    try:
        rules = RuleSets(args.destination, args.config, args.binary, args.geosite)
        asyncio.run(rules.extract(args.archive, check_archive=args.check_archive))
    except (*ZIP_ERRORS, OSError, ValueError) as exc:
        sys.exit(f"Rule-set extraction failed: {exc}")
