#!/usr/bin/env python3
"""Extract the configured sing-box rule sets from the upstream release."""

from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from proxies_conf import all_of_kind, load, normalize_geosite


def extract(
    archive: Path,
    destination: Path,
    config: Path,
    *,
    check_archive: bool = False,
    geosite: str | None = None,
) -> None:
    proxies = load(str(config))
    names = {
        f"{kind}-{category}.srs": f"rule-set-{kind}/{kind}-{category}.srs"
        for kind, section in (("geosite", "geosites"), ("geoip", "geoips"))
        for category in all_of_kind(proxies, section)
    }
    if geosite is not None:
        name = f"geosite-{normalize_geosite(geosite)}.srs"
        names[name] = f"rule-set-geosite/{name}"
    destination.mkdir(parents=True, exist_ok=True)
    with (
        tempfile.TemporaryDirectory(dir=destination) as temporary,
        ZipFile(archive) as source,
    ):
        if check_archive and (member := source.testzip()) is not None:
            msg = f"corrupt rule-set archive member: {member}"
            raise ValueError(msg)
        staging = Path(temporary)
        staged = []
        for name, member in names.items():
            try:
                data = source.read(member)
            except KeyError:
                msg = f"rule set {name} not found in the archive"
                raise ValueError(msg) from None
            if not data:
                msg = f"empty rule set: {member}"
                raise ValueError(msg)
            # sing-box watches these files. Don't reload a byte-identical rule set.
            try:
                if (destination / name).read_bytes() == data:
                    continue
            except FileNotFoundError, PermissionError:
                pass
            path = staging / name
            path.write_bytes(data)
            staged.append(path)
        # Keep unselected files: the last validated config can still use them.
        for path in staged:
            path.replace(destination / path.name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("config", type=Path)
    parser.add_argument("--check-archive", action="store_true")
    parser.add_argument("--geosite", help="also extract this geosite before adding it")
    args = parser.parse_args()
    try:
        extract(
            args.archive,
            args.destination,
            args.config,
            check_archive=args.check_archive,
            geosite=args.geosite,
        )
    except (BadZipFile, OSError, ValueError) as exc:
        sys.exit(f"Rule-set extraction failed: {exc}")
