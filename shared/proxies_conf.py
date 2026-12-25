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

    For either add command, use an existing tag or its number in the `tags`
    list (starting at 1). Omit the tag to choose from a menu.

    python3 proxies_conf.py add-domain [tag] <domain> <path>
        Add domain to [tag.domains].
        Creates the section if missing. No-op if already present.

    python3 proxies_conf.py add-geosite [tag] <geosite> <path>
        Add geosite to [tag.geosites].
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

type Sections = dict[str, list[str]]
type Proxies = dict[str, Sections]

KINDS = ("domains", "protocols", "geosites", "geoips", "ip_versions")
_HEADER = re.compile(r"^\[([A-Za-z0-9_]+)\.(" + "|".join(KINDS) + r")\]$")
_DOMAIN = re.compile(r"\.?[\w-]+(?:\.[\w-]+)*")
_CATEGORY = re.compile(r"[a-z0-9!@._-]+")


def _valid_value(kind: str, value: str) -> bool:
    if kind == "domains":
        return bool(_DOMAIN.fullmatch(value))
    if kind in {"geosites", "geoips"}:
        return bool(_CATEGORY.fullmatch(value))
    if kind == "ip_versions":
        return value in {"4", "6"}
    return True


def _domain(value: str) -> str:
    value = value.strip().lower().removeprefix("domain:")
    value = value.removeprefix("http://").removeprefix("https://")
    domain = value.partition("/")[0].removesuffix(".")
    if not _valid_value("domains", domain):
        msg = "invalid domains entry"
        raise ValueError(msg)
    return domain


def normalize_geosite(value: str) -> str:
    value = value.lower().removeprefix("geosite:")
    if not _valid_value("geosites", value):
        msg = "invalid geosites entry"
        raise ValueError(msg)
    return value


def load(path: str | Path) -> Proxies:
    out: Proxies = {}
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
            if kind == "domains":
                line = line.lower().removesuffix(".")
            elif kind in {"geosites", "geoips"}:
                line = line.lower()
            if not _valid_value(kind, line):
                msg = f"{path}:{number}: invalid {kind} entry"
                raise ValueError(msg)
            cur.append(line)
    return out


def dump(data: Proxies, path: str) -> None:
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


def rule_set_tags(sections: Sections, prefix: str) -> list[str]:
    return sorted({f"{prefix}-{name}" for name in sections.get(f"{prefix}s", [])})


def all_rule_sets(proxies: Proxies) -> list[str]:
    return sorted(
        {
            tag
            for sections in proxies.values()
            for prefix in ("geoip", "geosite")
            for tag in rule_set_tags(sections, prefix)
        }
    )


def local_rule_set(path: Path) -> dict[str, str]:
    return {
        "type": "local",
        "tag": path.stem,
        "format": "binary",
        "path": path.as_posix(),
    }


def select_tag(data: Proxies, choice: str) -> str:
    tags = list(data)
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
    if not tag or (tag.isascii() and tag.isdecimal()):
        tag = select_tag(data, tag)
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
    return _add_value(path, tag, "domains", _domain(domain))


def add_geosite(path: str, tag: str, geosite: str) -> int:
    return _add_value(path, tag, "geosites", normalize_geosite(geosite))


def _remove_domain(path: str, domain: str) -> int:
    domain = _domain(domain)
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
    match argv:
        case [_, "select-tag", path, *choice] if len(choice) <= 1:
            print(select_tag(load(path), choice[0] if choice else ""))
        case [_, "tags", path]:
            for tag in load(path):
                print(tag)
        case [_, "add-domain", *choice, domain, path] if len(choice) <= 1:
            return add_domain(path, choice[0] if choice else "", domain)
        case [_, "add-geosite", *choice, geosite, path] if len(choice) <= 1:
            return add_geosite(path, choice[0] if choice else "", geosite)
        case [_, "remove-domain", domain, path]:
            return _remove_domain(path, domain)
        case _:
            print(__doc__, file=sys.stderr)
            return 2
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv))
    except EOFError:
        sys.exit("No proxy selected")
    except ValueError as exc:
        sys.exit(str(exc))
