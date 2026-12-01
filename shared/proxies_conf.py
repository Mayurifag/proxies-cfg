#!/usr/bin/env python3
"""Source-of-truth parser/editor for proxies.conf.

File format (INI-ish, hand-editable):
    [<tag>.<kind>]              # kind in {domains, protocols, geosites,
                                # geoips, ip_versions}
    value                       # one bare value per line, no leading whitespace
    ...

`<tag>` names a sing-box outbound. The reserved tag `direct` routes via
the built-in direct outbound. Any other tag must have a `<tag>.sub_url` or
`<tag>.uri` entry in secrets.json.

`domains` entries are matched as **domain suffixes** (apex + all subdomains).
Empty lines and `#` comments (full-line or trailing inline) are ignored on
read. The writer sorts and deduplicates values, and drops empty sections unless
they define a tag with no values left. Comments are not preserved.

CLI:
    python3 proxies_conf.py tags <path>
        Print routing tags, one per line.

    python3 proxies_conf.py add-domain <tag> <domain> <path>
        Add domain to [tag.domains]. Tag must already exist in the file.
        Creates the section if missing. No-op if already present.

    python3 proxies_conf.py add-geosite <tag> <geosite> <path>
        Add geosite to [tag.geosites]. Tag must already exist in the file.
        Creates the section if missing. No-op if already present.

    python3 proxies_conf.py remove-domain <domain> <path>
        Remove domain from any `.domains` section. Exit 0 even if absent.
"""

from __future__ import annotations

import re
import stat
import sys
import tempfile
from pathlib import Path

KINDS = ("domains", "protocols", "geosites", "geoips", "ip_versions")
_HEADER = re.compile(r"^\[([A-Za-z0-9_]+)\.(" + "|".join(KINDS) + r")\]$")
_DOMAIN = re.compile(r"[\w.-]+")
_CATEGORY = re.compile(r"[a-z0-9!@._-]+")


def _valid_value(kind: str, value: str) -> bool:
    if kind == "domains":
        return bool(_DOMAIN.fullmatch(value)) and value.strip(".") != ""
    if kind in {"geosites", "geoips"}:
        return bool(_CATEGORY.fullmatch(value))
    return True


def normalize_geosite(value: str) -> str:
    value = value.lower().removeprefix("geosite:")
    if not _valid_value("geosites", value):
        msg = "invalid geosites entry"
        raise ValueError(msg)
    return value


def load(path: str) -> dict[str, dict[str, list[str]]]:
    out: dict[str, dict[str, list[str]]] = {}
    cur: list[str] | None = None
    kind = ""
    with Path(path).open(encoding="utf-8") as f:
        for number, raw in enumerate(f, start=1):
            line = raw.split("#", 1)[0].strip()
            if not line:
                continue
            m = _HEADER.match(line)
            if m:
                tag, kind = m.groups()
                cur = out.setdefault(tag, {}).setdefault(kind, [])
                continue
            if cur is None or line.startswith("["):
                msg = f"{path}:{number}: invalid or missing section header"
                raise ValueError(msg)
            if kind in {"geosites", "geoips"}:
                line = line.lower()
            if not _valid_value(kind, line):
                msg = f"{path}:{number}: invalid {kind} entry"
                raise ValueError(msg)
            cur.append(line)
    return out


def dump(data: dict[str, dict[str, list[str]]], path: str) -> None:
    parts: list[str] = []
    for tag, kinds in data.items():
        if not any(kinds.values()):
            parts.append(f"[{tag}.{next(iter(kinds))}]")
            continue
        for kind in KINDS:
            values = kinds.get(kind)
            if not values:
                continue
            parts.append(f"[{tag}.{kind}]\n" + "\n".join(sorted(set(values))))
    target = Path(path)
    with tempfile.NamedTemporaryFile(
        mode="w",
        dir=target.parent,
        encoding="utf-8",
        newline="\n",
        delete_on_close=False,
    ) as output:
        staged = Path(output.name)
        output.write("\n\n".join(parts) + "\n")
        output.close()
        staged.chmod(stat.S_IMODE(target.stat().st_mode))
        staged.replace(target)


def all_of_kind(data: dict, kind: str) -> list[str]:
    out: set[str] = set()
    for kinds in data.values():
        out.update(kinds.get(kind, []))
    return sorted(out)


def select_tag(path: str, choice: str) -> str:
    tags = list(load(path))
    if not tags:
        sys.exit("No proxy tags found")
    if choice in tags:
        return choice
    interactive = not choice
    if interactive:
        for number, tag in enumerate(tags, 1):
            print(f"{number}) {tag}", file=sys.stderr)
    while True:
        if interactive:
            print(f"Select proxy by number (1-{len(tags)}): ", end="", file=sys.stderr)
            choice = input()
        for number, tag in enumerate(tags, 1):
            if choice.lstrip("0") == str(number):
                return tag
        if not interactive:
            sys.exit("Invalid proxy selection")
        print("Invalid selection.", file=sys.stderr)


def _add_value(path: str, tag: str, kind: str, value: str) -> int:
    data = load(path)
    if tag not in data:
        print(f"error: tag {tag!r} not in {path}", file=sys.stderr)
        return 1
    section = data[tag].setdefault(kind, [])
    if value in section:
        print(f"no-op: {value} already in {tag}")
        return 0
    section.append(value)
    dump(data, path)
    print(f"added {value} to {tag}.{kind}")
    return 0


def add_domain(path: str, tag: str, domain: str) -> int:
    if not _valid_value("domains", domain):
        msg = "invalid domains entry"
        raise ValueError(msg)
    return _add_value(path, tag, "domains", domain)


def add_geosite(path: str, tag: str, geosite: str) -> int:
    return _add_value(path, tag, "geosites", normalize_geosite(geosite))


def _remove_domain(path: str, domain: str) -> int:
    if not _valid_value("domains", domain):
        msg = "invalid domains entry"
        raise ValueError(msg)
    data = load(path)
    found = False
    for kinds in data.values():
        domains = kinds.get("domains")
        if domains and domain in domains:
            kinds["domains"] = [d for d in domains if d != domain]
            found = True
    if not found:
        print(f"{domain} not found")
        return 0
    dump(data, path)
    print(f"removed {domain}")
    return 0


def main(argv: list[str]) -> int:
    if len(argv) in (3, 4) and argv[1] == "select-tag":
        print(select_tag(argv[2], argv[3] if len(argv) == 4 else ""))
        return 0
    if len(argv) == 3 and argv[1] == "tags":
        for t in load(argv[2]):
            print(t)
        return 0
    if len(argv) == 5 and argv[1] == "add-domain":
        return add_domain(argv[4], argv[2], argv[3])
    if len(argv) == 5 and argv[1] == "add-geosite":
        return add_geosite(argv[4], argv[2], argv[3])
    if len(argv) == 4 and argv[1] == "remove-domain":
        return _remove_domain(argv[3], argv[2])
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv))
    except EOFError:
        sys.exit("No proxy selected")
    except ValueError as exc:
        sys.exit(str(exc))
