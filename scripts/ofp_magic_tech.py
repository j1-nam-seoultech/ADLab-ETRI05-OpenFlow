"""Fill the magic technology template from the user's ETRI layer map and Calibre DRC deck.

Tokens in etri05.tech.in:
  {{L:NAME}}  -> "<gds layer> <datatype>" of NAME in the layer map
  {{R:RULE}}  -> value of RULE in nm (the rule's stated value: last "<number> um" in its @ text)
  {{W:RULE}}  -> wide-metal width threshold of RULE in nm (first "<number> um" in its @ text)
Rules whose @ text lists several sizes (cut sizes) use the first value.
"""
from __future__ import annotations

import re
from pathlib import Path

FIRST_VALUE = {"7.CONT.W", "9.VIA1.W", "11.VIA2.W"}
_UM = re.compile(r"([0-9]+(?:\.[0-9]+)?)\s*um", re.I)


def read_layermap(path: Path) -> dict:
    out = {}
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        t = line.split()
        if len(t) >= 4 and t[2].isdigit() and t[3].isdigit():
            out[t[0]] = f"{t[2]} {t[3]}"
    return out


def read_deck_rules(path: Path) -> dict:
    """{rule name: [numbers in um from its @ comment lines]}."""
    rules, name, buf = {}, None, []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        m = re.match(r"^\s*([0-9]+\.[A-Z0-9]+(?:\.[A-Z0-9]+)*)\s*\{", line)
        if m:
            name, buf = m.group(1), []
            continue
        if name and line.strip().startswith("@"):
            buf += [float(x) for x in _UM.findall(line)]
        if name and line.strip().startswith("}"):
            rules[name] = buf
            name = None
    return rules


def fill(template: Path, layermap: Path, deck: Path, out: Path) -> dict:
    lm = read_layermap(layermap)
    rules = read_deck_rules(deck)
    used, missing = {}, []

    def sub(m):
        kind, key = m.group(1), m.group(2)
        if kind == "L":
            if key not in lm:
                missing.append(f"layer {key}")
                return m.group(0)
            used[m.group(0)] = lm[key]
            return lm[key]
        vals = rules.get(key)
        if not vals:
            missing.append(f"rule {key}")
            return m.group(0)
        um = vals[0] if (kind == "W" or key in FIRST_VALUE) else vals[-1]
        nm = int(round(um * 1000))
        used[m.group(0)] = nm
        return str(nm)

    lines = []
    for line in template.read_text(encoding="utf-8").splitlines():
        lines.append(line if line.lstrip().startswith("#") else re.sub(r"\{\{([LRW]):([^}]+)\}\}", sub, line))
    text = "\n".join(lines) + "\n"
    if missing:
        raise SystemExit("magic tech: could not resolve from the ETRI PDK: " + ", ".join(sorted(set(missing))))
    out.write_text(text, encoding="utf-8")
    return {"tokens": len(used)}


def rule_nm(deck: Path, rule: str, first=False) -> int:
    v = read_deck_rules(deck)[rule]
    return int(round((v[0] if first else v[-1]) * 1000))
