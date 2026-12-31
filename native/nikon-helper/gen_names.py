# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
"""Build-time generator: readable names for the numeric settings of Nikon's Remote SDK.

Nikon's Maid3d1.h writes, before the value list of each setting, a comment with the setting's capability number:

    // kNkMAIDCapability_ExposureMode(0x8111)
    enum eNkMAIDExposureMode
    {
        kNkMAIDExposureMode_Program = 0,
        kNkMAIDExposureMode_AperturePriority,
        ...

This script reads YOUR copy of the SDK's header and writes a C table {capability, value, "Aperture Priority"} for
the helper to include. The output is generated into the build folder and never committed: it comes from Nikon's
file. Standard library only.

    python3 gen_names.py /path/to/Maid3d1.h out/nikon_names.inc
"""
from __future__ import annotations

import re
import sys

CAP_COMMENT = re.compile(r"^\s*//\s*kNkMAIDCapability_\w+\s*\(\s*(0x[0-9A-Fa-f]+)\s*\)")
ENUM_START = re.compile(r"^\s*enum\s+(\w+)")
ENTRY = re.compile(r"^\s*(kNkMAID\w+)\s*(?:=\s*([^,/]+?))?\s*,?\s*(?://.*)?$")


def pretty(constant: str, prefix: str) -> str:
    name = constant[len(prefix):] if prefix and constant.startswith(prefix) else constant.split("_", 1)[-1]
    name = name.replace("_", " ").strip()
    name = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", name)          # AperturePriority -> Aperture Priority
    name = re.sub(r"(?<=[A-Za-z])(?=\d)", " ", name) if not re.search(r"\d+x\d+", name) else name
    return re.sub(r"\s+", " ", name)


def common_prefix(names: list[str]) -> str:
    if not names:
        return ""
    first = names[0]
    cut = first.rfind("_") + 1
    prefix = first[:cut]
    while prefix and not all(n.startswith(prefix) for n in names):
        cut = prefix[:-1].rfind("_") + 1
        prefix = first[:cut]
    return prefix


def parse(text: str) -> list[tuple[int, int, str]]:
    lines = text.replace("\r", "").splitlines()
    rows, known = [], {}
    i = 0
    while i < len(lines):
        match = CAP_COMMENT.match(lines[i])
        if not match:
            i += 1
            continue
        cap = int(match.group(1), 16)
        j = i + 1
        while j < len(lines) and not ENUM_START.match(lines[j]) and j - i < 4:
            j += 1
        if j >= len(lines) or not ENUM_START.match(lines[j]):
            i += 1
            continue
        entries, value = [], -1
        k = j + 1
        while k < len(lines) and "}" not in lines[k]:
            entry = ENTRY.match(lines[k])
            if entry:
                name, expression = entry.group(1), entry.group(2)
                if expression is not None:
                    expression = expression.strip()
                    try:
                        value = int(expression, 0)
                    except ValueError:
                        if expression in known:
                            value = known[expression]
                        else:
                            k += 1
                            value = None
                            continue
                elif value is None:
                    k += 1
                    continue
                else:
                    value += 1
                known[name] = value
                entries.append((name, value))
            k += 1
        prefix = common_prefix([n for n, _ in entries])
        rows += [(cap, v, pretty(n, prefix)) for n, v in entries]
        i = k
    return rows


def main(argv) -> int:
    source, target = argv[1], argv[2]
    with open(source, encoding="latin-1") as handle:
        rows = parse(handle.read())
    with open(target, "w", encoding="utf-8") as out:
        out.write("// Generated at build time from Nikon's Maid3d1.h by gen_names.py. Do not commit.\n")
        out.write("static const NkName kNikonNames[] = {\n")
        for cap, value, name in rows:
            escaped = name.replace("\\", "\\\\").replace('"', '\\"')
            out.write(f'    {{0x{cap:04X}, {value & 0xFFFFFFFF}u, "{escaped}"}},\n')
        out.write("};\n")
    print(f"{len(rows)} value names for {len({r[0] for r in rows})} settings")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
