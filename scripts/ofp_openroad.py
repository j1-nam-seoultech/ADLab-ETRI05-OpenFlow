"""OpenROAD support: a tech LEF variant the OpenROAD detailed router accepts.

The ETRI tech LEF describes its vias only as VIARULE GENERATE rules, and one of them (contact) names the
POLY1 masterslice layer.  TritonRoute rejects the POLY1 rule and needs a fixed single-cut via per cut layer.
openroad_tech_lef() drops the rules that name a non-routing layer and adds one fixed via per remaining rule,
built from the rule's own cut rectangle and enclosures (no other numbers).
"""
from __future__ import annotations

import re
from pathlib import Path


def openroad_tech_lef(src: Path, dst: Path, drc_deck: "Path | None" = None) -> dict:
    """drc_deck: the foundry DRC deck; its 'Minimum VIAn to VIAm space is X um' rules (between stacked cut layers,
    absent from the LEF; the ETRI deck also forbids stacking) are added as `SPACING X LAYER VIAm` on VIAn, once for
    different nets and once with SAMENET, so the router keeps them within a net too."""
    text = src.read_text(encoding="utf-8", errors="replace")
    routing = set(re.findall(r"^LAYER (\w+)\s*\n\s*TYPE ROUTING", text, re.M))
    cuts = set(re.findall(r"^LAYER (\w+)\s*\n\s*TYPE CUT", text, re.M))
    rules = list(re.finditer(r"\nVIARULE (\w+) GENERATE[^\n]*\n(.*?)\nEND \1\n", text, re.S))
    removed, vias = [], []
    for m in rules:
        body = m.group(2)
        layers = re.findall(r"LAYER (\w+) ;", body)
        if not all(ly in routing or ly in cuts for ly in layers):
            removed.append(m.group(1))
            continue
        metals = re.findall(r"LAYER (\w+) ;\s*\n\s*ENCLOSURE ([\d.]+) ([\d.]+) ;", body)
        cut = re.search(r"LAYER (\w+) ;\s*\n\s*RECT ([-\d.]+) ([-\d.]+) ([-\d.]+) ([-\d.]+) ;", body)
        if len(metals) != 2 or not cut:
            continue
        x1, y1, x2, y2 = (float(cut.group(i)) for i in range(2, 6))
        lines = [f"VIA {cut.group(1)}_C DEFAULT"]
        for name, ex, ey in metals[:1]:
            lines += [f"  LAYER {name} ;", f"    RECT {x1 - float(ex):g} {y1 - float(ey):g} {x2 + float(ex):g} {y2 + float(ey):g} ;"]
        lines += [f"  LAYER {cut.group(1)} ;", f"    RECT {x1:g} {y1:g} {x2:g} {y2:g} ;"]
        for name, ex, ey in metals[1:]:
            lines += [f"  LAYER {name} ;", f"    RECT {x1 - float(ex):g} {y1 - float(ey):g} {x2 + float(ex):g} {y2 + float(ey):g} ;"]
        lines.append(f"END {cut.group(1)}_C")
        vias.append("\n".join(lines))
    out = text
    inter = []
    if drc_deck is not None:
        deck = Path(drc_deck).read_text(encoding="utf-8", errors="replace")
        for a, b, sp in sorted(set(re.findall(r"Minimum (VIA\d) to (VIA\d) space is ([\d.]+) ?um", deck))):
            if a in cuts and b in cuts and a != b:
                out = re.sub(r"(\nLAYER " + a + r"\s*\n\s*TYPE CUT ;\n)", r"\1  SPACING " + sp + " LAYER " + b + " ;\n  SPACING " + sp + " SAMENET LAYER " + b + " ;\n", out, count=1)
                inter.append(f"{a}-{b} {sp}")
    for name in removed:
        out = re.sub(r"\nVIARULE " + name + r" GENERATE[^\n]*\n.*?\nEND " + name + r"\n", "\n", out, flags=re.S)
    first_rule = out.find("\nVIARULE ")
    out = out[:first_rule] + "\n" + "\n\n".join(vias) + "\n" + out[first_rule:]
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text("# OpenROAD variant of the ETRI tech LEF: VIARULEs naming non-routing layers removed ("
                   + ", ".join(removed) + "); one fixed single-cut via added per remaining rule\n" + out,
                   encoding="utf-8")
    return {"removed_rules": removed, "fixed_vias": [v.split()[1] for v in vias], "cut_to_cut_spacing": inter}


def openroad_std_lef(src: Path, dst: Path, tech: Path) -> dict:
    """Cell LEF variant for TritonRoute.  The ETRI cell LEF writes the contacts under MET1 as
    `LAYER VIA1 SPACING 0.6` obstructions: VIA1 must stay 0.6 um from a contact (ETRI rule 9.VIA1.S) and may not
    sit on one.  The OpenROAD router ignores the per-obstruction SPACING and keeps the 0.8 um VIA1-to-VIA1
    spacing instead, which leaves some input pins without a legal via; it also ignores a VIA1-to-CONT spacing
    rule between cut layers.  Each such rectangle is therefore shrunk by (VIA1 spacing - obstruction spacing) on
    every side: with the router's 0.8 um spacing to the shrunk rectangle, a via keeps exactly 0.6 um from the
    real contact."""
    text = src.read_text(encoding="utf-8", errors="replace")
    via_sp = float(re.search(r"^LAYER VIA1\s*\n(?:.*\n)*?\s*SPACING ([\d.]+) ;", tech.read_text(encoding="utf-8"),
                             re.M).group(1))
    n, shrinks = 0, set()
    out, mode = [], None
    for line in text.splitlines():
        m = re.match(r"(\s*)LAYER VIA1 SPACING ([\d.]+) ;", line)
        if m:
            mode = round(via_sp - float(m.group(2)), 6)
            shrinks.add(mode)
            out.append(f"{m.group(1)}LAYER VIA1 ;")
            continue
        if re.match(r"\s*(LAYER|END)\b", line):
            mode = None
        r = re.match(r"(\s*)RECT ([-\d.]+) ([-\d.]+) ([-\d.]+) ([-\d.]+) ;", line)
        if mode and r:
            x1, y1, x2, y2 = (float(r.group(i)) for i in range(2, 6))
            out.append(f"{r.group(1)}RECT {x1 + mode:g} {y1 + mode:g} {x2 - mode:g} {y2 - mode:g} ;")
            n += 1
            continue
        out.append(line)
    dst.write_text("# OpenROAD variant of the ETRI cell LEF: contact obstructions (VIA1 SPACING) shrunk by "
                   f"{'/'.join(f'{v:g}' for v in sorted(shrinks))} um per side for the router's VIA1 spacing {via_sp:g} um\n"
                   + "\n".join(out) + "\n", encoding="utf-8")
    return {"shrunk_rects": n, "via1_spacing": via_sp, "shrink_um": sorted(shrinks)}
