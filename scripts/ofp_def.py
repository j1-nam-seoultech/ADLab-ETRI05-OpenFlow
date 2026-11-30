"""DEF export of an ADLab digital P&R result (example design) and a klayout cross-check.

Placement comes from the final P&R GDS (instance transforms); instance names are
recovered by matching each placed cell's LEF pin shapes against the router's
terminal points; connectivity comes from the post-P&R Verilog; wire geometry
comes from the router trees; power ring/straps come from the ADLab layout.
"""
from __future__ import annotations

import json
import re
from collections import defaultdict
from pathlib import Path

import klayout.db as db

DBU = 1000


def _i(v: float) -> int:
    return int(round(v * DBU))


def parse_verilog_netlist(path: Path):
    """Tiny structural Verilog reader for the ADLab post-P&R netlist."""
    text = re.sub(r"//.*", "", path.read_text(encoding="utf-8"))
    top = re.search(r"module\s+(\S+)\s*\((.*?)\);", text, re.S)
    ports = {}
    for kind in ("input", "output", "inout"):
        for m in re.finditer(rf"\b{kind}\s+(?:\[(\d+):(\d+)\]\s*)?([^;]+);", text):
            names = [n.strip() for n in m.group(3).split(",") if n.strip()]
            for n in names:
                n = n.lstrip("\\").strip()
                if m.group(1):
                    hi, lo = int(m.group(1)), int(m.group(2))
                    for b in range(min(hi, lo), max(hi, lo) + 1):
                        ports[f"{n}[{b}]"] = kind
                else:
                    ports[n] = kind
    insts = {}
    for m in re.finditer(r"^\s*(\w+)\s+(\\?\S+)\s*\((.*?)\)\s*;", text, re.S | re.M):
        cell, name, body = m.group(1), m.group(2).lstrip("\\"), m.group(3)
        if cell in ("module", "input", "output", "wire", "inout", "assign"):
            continue
        conns = {}
        for c in re.finditer(r"\.(\w+)\s*\(\s*(\\?[^\s()]+(?:\s*\[\d+\])?)\s*\)", body):
            conns[c.group(1)] = c.group(2).lstrip("\\").replace(" ", "")
        insts[name] = (cell, conns)
    return top.group(1), ports, insts


def _signature(layout: db.Layout, cell: db.Cell):
    sig = {}
    for li in layout.layer_indexes():
        info = layout.get_info(li)
        r = db.Region(cell.begin_shapes_rec(li))
        if not r.is_empty():
            sig[(info.layer, info.datatype)] = r.merged()
    return sig


def _same(a: dict, b: dict) -> bool:
    keys = set(a) | set(b)
    for k in keys:
        if k[0] in (42, 235):          # text / boundary layers
            continue
        ra, rb = a.get(k, db.Region()), b.get(k, db.Region())
        if not (ra ^ rb).is_empty():
            return False
    return True


def write_def(pnr_dir: Path, top: str, lef, std_gds: Path, ocp: Path, out_def: Path, tech_lef_layers) -> dict:
    gds = pnr_dir / f"{top}_pnr.gds"
    routes = json.loads((pnr_dir / f"{top}_pnr_routes.json").read_text(encoding="utf-8"))
    _top, ports, insts = parse_verilog_netlist(pnr_dir / f"{top}_pnr.v")

    # --- identify placed masters by geometry
    std = db.Layout()
    std.read(str(std_gds))
    std_sigs = {c.name: _signature(std, c) for c in std.each_cell() if c.name in lef.macros}
    ly = db.Layout()
    ly.read(str(gds))
    topc = ly.top_cell()
    master_of = {}
    for ci in {i.cell_index for i in topc.each_inst()}:
        c = ly.cell(ci)
        sig = _signature(ly, c)
        hit = [n for n, s in std_sigs.items() if _same(sig, s)]
        master_of[ci] = hit[0] if hit else None

    # --- terminals -> instance names
    term_pts = []                      # (inst, pin, x, y)
    for _net, terms in routes.get("terminals", {}).items():
        for t in terms:
            if "/" in t[0]:
                inst, pin = t[0].split("/", 1)
                term_pts.append((inst, pin, t[1], t[2]))

    comps, skipped = [], defaultdict(int)
    used_names = set()
    fill_k = 0
    for inst in topc.each_inst():
        m = master_of[inst.cell_index]
        tr = inst.dcplx_trans
        if m is None:
            skipped[ly.cell(inst.cell_index).name] += 1
            continue
        mac = lef.macros[m]
        box = db.DBox(0, 0, mac.width, mac.height).transformed(tr)
        code = str(tr).split()[0]
        orient = {"r0": "N", "m0": "FS", "r180": "S", "m90": "FN"}.get(code)
        if orient is None:
            raise ValueError(f"unsupported orientation {code}")
        name = None
        for pin in mac.pins.values():
            for (_layer, rect) in pin.shapes:
                pb = db.DBox(*rect).transformed(tr)
                for (iname, pname, x, y) in term_pts:
                    if pname == pin.name and pb.enlarged(0.05, 0.05).contains(db.DPoint(x, y)):
                        if insts.get(iname, (None,))[0] == m:
                            name = iname
                if name:
                    break
            if name:
                break
        if name is None:
            fill_k += 1
            name = f"FILLER_{fill_k}"
        if name in used_names:
            raise ValueError(f"instance {name} matched twice")
        used_names.add(name)
        comps.append((name, m, box.left, box.bottom, orient))
    missing = sorted(n for n, (c, _) in insts.items() if c in lef.macros and n not in used_names
                     and not lef.macros[c].cls in ("CORE SPACER",))

    # --- geometry of die / rows
    die = topc.dbbox()
    for s in json.loads(ocp.read_text(encoding="utf-8"))["layout"]["shapes"]:
        if s["type"] == "Rectangle" and s.get("layer") == "prBoundary":
            die = db.DBox(s["x1"] / 5, -s["y2"] / 5, s["x2"] / 5, -s["y1"] / 5)
    site = next(iter(lef.sites.values()))
    rows = defaultdict(list)
    for (_n, m, x, y, o) in comps:
        rows[(round(y, 3), o)].append((x, lef.macros[m].width))
    row_lines = []
    xs = [x for (_n, _m, x, _y, _o) in comps]
    core_x0 = min(xs)
    core_x1 = max(x + lef.macros[m].width for (_n, m, x, _y, _o) in comps)
    nsite = int(round((core_x1 - core_x0) / site.width))
    for k, ((y, o), _items) in enumerate(sorted(rows.items())):
        row_lines.append(f"ROW ROW_{k} {site.name} {_i(core_x0)} {_i(y)} {o} DO {nsite} BY 1 STEP {_i(site.width)} 0 ;")

    # --- vias: measured from router shapes
    sh = routes["shapes_um"]
    via_defs = {}
    for cut, lo, hi in (("VIA1", "MET1", "MET2"), ("VIA2", "MET2", "MET3")):
        cuts = [s for s in sh if s[0] == cut]
        if not cuts:
            continue
        c = cuts[0][1]
        cx, cy = (c[0] + c[2]) / 2, (c[1] + c[3]) / 2
        pads = {}
        for layer in (lo, hi):
            best = None
            for s in sh:
                if s[0] != layer:
                    continue
                r = s[1]
                if abs((r[0] + r[2]) / 2 - cx) < 1e-3 and abs((r[1] + r[3]) / 2 - cy) < 1e-3:
                    best = (r[2] - r[0], r[3] - r[1])
            pads[layer] = best or (2.0, 2.0)
        via_defs[cut] = (lo, hi, (c[2] - c[0], c[3] - c[1]), pads)
    via_names = {"VIA1": "VIA12_PNR", "VIA2": "VIA23_PNR"}

    lines = ["VERSION 5.8 ;", 'DIVIDERCHAR "/" ;', 'BUSBITCHARS "[]" ;', f"DESIGN {top} ;",
             f"UNITS DISTANCE MICRONS {DBU} ;", "",
             f"DIEAREA ( {_i(die.left)} {_i(die.bottom)} ) ( {_i(die.right)} {_i(die.top)} ) ;", ""]
    lines += row_lines + [""]
    for (lname, direction, pitch, offset) in tech_lef_layers:
        axis = "Y" if direction == "HORIZONTAL" else "X"
        span = die.height() if axis == "Y" else die.width()
        start = offset
        count = int((span - start) // pitch) + 1
        lines.append(f"TRACKS {axis} {_i(start)} DO {count} STEP {_i(pitch)} LAYER {lname} ;")
    lines += ["", f"VIAS {len(via_defs)} ;"]
    for cut, (lo, hi, (cw, ch), pads) in via_defs.items():
        lines.append(f"- {via_names[cut]}")
        for layer, (w, h) in ((lo, pads[lo]), (cut, (cw, ch)), (hi, pads[hi])):
            lines.append(f"  + RECT {layer} ( {_i(-w / 2)} {_i(-h / 2)} ) ( {_i(w / 2)} {_i(h / 2)} )")
        lines[-1] += " ;"
    lines += ["END VIAS", "", f"COMPONENTS {len(comps)} ;"]
    for (n, m, x, y, o) in comps:
        lines.append(f"- {n} {m} + PLACED ( {_i(x)} {_i(y)} ) {o} ;")
    lines += ["END COMPONENTS", ""]

    # --- pins (signal from OCP pin metal, power from OCP pins)
    oshapes = json.loads(ocp.read_text(encoding="utf-8"))["layout"]["shapes"]
    pin_rects = {}
    for s in oshapes:
        if s["type"] == "Rectangle" and s.get("ai_role") == "pin":
            pin_rects[s["ai_net"]] = (s["layer"], db.DBox(s["x1"] / 5, -s["y2"] / 5, s["x2"] / 5, -s["y1"] / 5))
    for s in oshapes:
        if s["type"] == "Pin" and s["name"] in ("VDD", "VSS") and s["name"] not in pin_rects:
            b = s["bbox"]
            pin_rects[s["name"]] = (s["layer"], db.DBox(b[0] / 5, -b[3] / 5, b[2] / 5, -b[1] / 5))
    plist = [p for p in ports] + [p for p in ("VDD", "VSS") if p not in ports]
    lines.append(f"PINS {len(plist)} ;")
    for p in plist:
        direction = {"input": "INPUT", "output": "OUTPUT"}.get(ports.get(p, "inout"), "INOUT")
        use = "POWER" if p == "VDD" else "GROUND" if p == "VSS" else "SIGNAL"
        net = p
        txt = f"- {p} + NET {net} + DIRECTION {direction} + USE {use}"
        if p in pin_rects:
            layer, b = pin_rects[p]
            c = b.center()
            txt += (f"\n  + LAYER {layer} ( {_i(b.left - c.x)} {_i(b.bottom - c.y)} ) "
                    f"( {_i(b.right - c.x)} {_i(b.top - c.y)} ) + PLACED ( {_i(c.x)} {_i(c.y)} ) N")
        lines.append(txt + " ;")
    lines += ["END PINS", ""]

    # --- special nets (VDD/VSS ring + straps + cell rails)
    power = defaultdict(list)
    for s in oshapes:
        if s["type"] == "Rectangle" and s.get("ai_role") == "power":
            power[s["ai_net"]].append((s["layer"], db.DBox(s["x1"] / 5, -s["y2"] / 5, s["x2"] / 5, -s["y1"] / 5)))
    pg_conn = {"VDD": [], "VSS": []}
    for (n, m, *_r) in comps:
        for pg in ("VDD", "VSS"):
            if pg in lef.macros[m].pins:
                pg_conn[pg].append(n)
    pg_vias = {}
    vias_at = len(lines)
    lines.append(f"SPECIALNETS {len(power)} ;")
    for net, rects in sorted(power.items()):
        conn = " ".join(f"( {n} {net} )" for n in pg_conn.get(net, [])) + f" ( PIN {net} )"
        lines.append(f"- {net} {conn}")
        first = True
        for layer, b in rects:
            kw = "+ ROUTED" if first else "  NEW"
            first = False
            if layer.startswith("VIA"):
                vname = _pg_via_name(layer, b)
                pg_vias[vname] = (layer, b.width(), b.height())
                lines.append(f"  {kw} {_pg_via_layer(layer)} 0 ( {_i(b.center().x)} {_i(b.center().y)} ) {vname}")
                continue
            if b.width() >= b.height():
                w = b.height()
                lines.append(f"  {kw} {layer} {_i(w)} + SHAPE STRIPE ( {_i(b.left)} {_i(b.center().y)} ) "
                             f"( {_i(b.right)} * )")
            else:
                w = b.width()
                lines.append(f"  {kw} {layer} {_i(w)} + SHAPE STRIPE ( {_i(b.center().x)} {_i(b.bottom)} ) "
                             f"( * {_i(b.top)} )")
        lines[-1] += f"\n  + USE {'POWER' if net == 'VDD' else 'GROUND'} ;"
    lines += ["END SPECIALNETS", ""]
    # add the power via definitions to the VIAS section
    vi = lines.index(f"VIAS {len(via_defs)} ;")
    extra = []
    for vname, (cut, w, h) in sorted(pg_vias.items()):
        lo, hi = {"VIA1": ("MET1", "MET2"), "VIA2": ("MET2", "MET3")}[cut]
        e = _via_enclosure(lef, cut)
        extra.append(f"- {vname}")
        extra.append(f"  + RECT {lo} ( {_i(-w / 2 - e)} {_i(-h / 2 - e)} ) ( {_i(w / 2 + e)} {_i(h / 2 + e)} )")
        extra.append(f"  + RECT {cut} ( {_i(-w / 2)} {_i(-h / 2)} ) ( {_i(w / 2)} {_i(h / 2)} )")
        extra.append(f"  + RECT {hi} ( {_i(-w / 2 - e)} {_i(-h / 2 - e)} ) ( {_i(w / 2 + e)} {_i(h / 2 + e)} ) ;")
    lines[vi] = f"VIAS {len(via_defs) + len(pg_vias)} ;"
    end = lines.index("END VIAS")
    lines[end:end] = extra

    # --- signal nets
    nets = defaultdict(list)
    for iname, (cell, conns) in insts.items():
        if iname not in used_names:
            continue
        for pin, net in conns.items():
            nets[net].append((iname, pin))
    for p, kind in ports.items():
        nets[p].append(("PIN", p))
    trees = routes.get("trees", {})
    lines.append(f"NETS {len(nets)} ;")
    for net in sorted(nets):
        conn = " ".join(f"( {a} {b} )" for a, b in nets[net])
        txt = f"- {net} {conn}"
        segs = trees.get(net, [])
        first = True
        for (layer, x1, y1, x2, y2, _w) in segs:
            kw = "+ ROUTED" if first else "  NEW"
            if layer in via_names:
                txt += f"\n  {kw} {via_defs[layer][0]} ( {_i(x1)} {_i(y1)} ) {via_names[layer]}"
            else:
                if (x1, y1) == (x2, y2):
                    continue
                edge = lambda x, y: x <= die.left or x >= die.right or y <= die.bottom or y >= die.top
                e1 = " 0" if edge(x1, y1) else ""
                e2 = " 0" if edge(x2, y2) else ""
                p2 = f"( * {_i(y2)}{e2} )" if x1 == x2 else f"( {_i(x2)} *{e2} )"
                txt += f"\n  {kw} {layer} ( {_i(x1)} {_i(y1)}{e1} ) {p2}"
            first = False
        if net in ("clk",):
            txt += "\n  + USE CLOCK"
        lines.append(txt + " ;")
    lines += ["END NETS", "", "END DESIGN", ""]
    out_def.write_text("\n".join(lines), encoding="utf-8")
    return {"components": len(comps), "skipped_non_library": dict(skipped), "unmatched_netlist_instances": missing,
            "nets": len(nets), "routed_nets": sum(1 for n in nets if trees.get(n)), "die_um": [die.width(), die.height()]}


def _via_enclosure(lef, cut: str) -> float:
    """Metal enclosure of a cut from the tech LEF VIARULE GENERATE (largest value)."""
    best = 0.0
    for vr in lef.via_rules.values():
        names = [l[0] for l in vr.layers]
        if cut in names:
            best = max([best] + [max(l[1]) for l in vr.layers if l[1]])
    return best


def _pg_via_name(layer: str, b) -> str:
    return f"PG_{layer}_{_i(b.width())}x{_i(b.height())}"


def _pg_via_layer(layer: str) -> str:
    return {"VIA1": "MET1", "VIA2": "MET2"}.get(layer, layer)


def klayout_xor(def_path: Path, lef_paths, std_gds: Path, pnr_gds: Path, layermap: dict, out_json: Path,
                exclude_cells=()) -> dict:
    """Read DEF+LEF in klayout (macro GDS from the library) and XOR against the P&R GDS
    on the routing layers. Returns per-layer XOR area (um^2) and instance counts."""
    opt = db.LoadLayoutOptions()
    lo = opt.lefdef_config
    lo.lef_files = [str(p) for p in lef_paths]
    lo.macro_layout_files = [str(std_gds)]
    lo.macro_resolution_mode = 2          # use GDS macro layouts
    lo.read_lef_with_def = False
    lo.produce_routing = True
    lo.produce_special_routing = True
    lo.produce_via_geometry = True
    lo.produce_pins = True
    lo.routing_suffix = ""
    lo.special_routing_suffix = ""
    lo.pins_suffix = ""
    lo.via_geometry_suffix = ""
    lo.produce_cell_outlines = False
    lo.produce_placement_blockages = False
    lo.produce_regions = False
    lo.produce_obstructions = False
    lo.produce_blockages = False
    lo.produce_labels = False
    lo.produce_lef_pins = False
    lo.produce_net_names = False
    lo.produce_inst_names = False
    lo.separate_groups = False
    lo.map_file = ""
    lmap = db.LayerMap()
    for i, (name, (l, d)) in enumerate(layermap.items()):
        lmap.map(db.LayerInfo(name), i, db.LayerInfo(l, d))
    lo.layer_map = lmap
    lo.create_other_layers = False
    a = db.Layout()
    a.read(str(def_path), opt)
    b = db.Layout()
    b.read(str(pnr_gds))
    res = {}
    mask = db.Region()
    for inst in b.top_cell().each_inst():
        if b.cell(inst.cell_index).name in exclude_cells:
            mask.insert(inst.bbox())
    mask.merge()
    res["_excluded_instances"] = sum(1 for i in b.top_cell().each_inst() if b.cell(i.cell_index).name in exclude_cells)
    for name, (l, d) in layermap.items():
        la = a.find_layer(l, d)
        lb = b.find_layer(l, d)
        ra = db.Region(a.top_cell().begin_shapes_rec(la)) if la is not None else db.Region()
        rb = db.Region(b.top_cell().begin_shapes_rec(lb)) if lb is not None else db.Region()
        ra = (ra - mask).merged()
        rb = (rb - mask).merged()
        x = ra ^ rb
        res[name] = {"def_area": ra.area() * a.dbu ** 2, "gds_area": rb.area() * b.dbu ** 2,
                     "xor_area": x.area() * a.dbu ** 2,
                     "only_in_gds": (rb - ra).area() * b.dbu ** 2, "only_in_def": (ra - rb).area() * a.dbu ** 2}
    res["_gds_instances"] = sum(1 for _ in b.top_cell().each_inst())
    out_json.write_text(json.dumps(res, indent=2), encoding="utf-8")
    return res
