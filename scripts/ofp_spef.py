"""Wire parasitics of the ADLab P&R example as SPEF (typical / best / worst), and per-layer RC
settings for OpenROAD.  Both need ADLab Sim (the routed RC trees and its ETRI electrical targets);
without it the builder skips them, like the DEF example.

SPEF: ADLab's post-route model -- per-net RC tree from the routed metal (layer sheet resistance and
via resistance of the selected corner) and the timing capacitance of the net (filtered native PEX
ground + coupling C, never below the geometric C).  The net C is spread over the tree edges by
length, half to each end node, exactly as ADLab's own Elmore STA does, so OpenSTA with this SPEF
reproduces ADLab's post-route numbers.
"""
from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path

CORNERS = ("typical", "best", "worst")


def _esc(name: str) -> str:
    return name.replace("[", "\\[").replace("]", "\\]")


def write_spef(pnr_dir: Path, top: str, out_dir: Path, adlab_root: Path) -> dict:
    """Write <top>_<corner>.spef for the three RC corners; return ADLab's own post-route slacks."""
    sys.path.insert(0, str(adlab_root))
    from adlab.digital.etri_validation import load_profile
    from adlab.digital.fill import prepare_dcaps, release_dcaps
    from adlab.digital.flow import load_cell_shapes, routes_from_json
    from adlab.digital.netlist import parse_netlist
    from adlab.digital.post_sta import _net_terminals, run_post_sta
    from adlab.digital.provider import provider_for_state
    from adlab.digital.sdc import parse_sdc

    st = json.loads((pnr_dir / f"{top}_pnr_state.json").read_text(encoding="utf-8"))
    provider = provider_for_state(st)
    lib = provider.library()
    nl = parse_netlist(st["netlist"], st["top"])
    cons = parse_sdc(st["sdc"], nl.port_bits("input") + nl.port_bits("output"))
    routes = routes_from_json(json.loads(Path(st["routes"]).read_text(encoding="utf-8")))
    profile = load_profile(provider.contract.root, provider.contract.data["id"])
    drv, sinks = _net_terminals(nl, lib)
    out_dir.mkdir(parents=True, exist_ok=True)
    result = {}
    kl = provider.layout()
    prepare_dcaps(kl, st["out_dir"])
    try:
        for corner in CORNERS:
            rc = profile["rc"][corner]
            post = run_post_sta(nl, lib, cons, load_cell_shapes(st["ocp"]), routes,
                                out_dir=out_dir / f".pex_{corner}", kl=kl,
                                fills=json.loads(Path(st["fills"]).read_text(encoding="utf-8")),
                                sheet=rc["sheet"], ict=provider.contract.root / rc["ict"]["path"])
            cov = post.pex.get("sta_coverage", {})
            if post.pex.get("coverage_status") != "SUPPORTED_SUBSET" or not cov.get("complete"):
                raise RuntimeError(f"ADLab PEX coverage incomplete for {corner}: {post.pex.get('coverage_status')}")
            path = out_dir / f"{top}_{corner}.spef"
            nets = _spef(path, top, nl, post, drv, sinks, corner, rc["sheet"])
            setup, hold = post.worst("setup"), post.worst("hold")
            r_len = defaultdict(lambda: [0.0, 0.0])          # layer -> [R kohm, length um] of wire edges
            for tree in post.trees.values():
                for _a, _b, r, length, layer in tree.edges:
                    if length > 0:
                        r_len[layer][0] += r
                        r_len[layer][1] += length
            wire_len = sum(v[1] for v in r_len.values())
            result[corner] = {
                "spef": path.name, "nets": nets, "sheet_resistance_column": rc["sheet"],
                "total_wire_c_pf": round(sum(post.net_c_timing_pf.values()), 6),
                "total_wire_length_um": round(wire_len, 2),
                "r_kohm_per_um_by_layer": {k: v[0] / v[1] for k, v in sorted(r_len.items()) if v[1]},
                "adlab_setup_slack_ns": round(setup, 3) if setup is not None else None,
                "adlab_hold_slack_ns": round(hold, 3) if hold is not None else None}
    finally:
        release_dcaps(kl)
    return result


def _spef(path: Path, top: str, nl, post, drv, sinks, corner: str, sheet: str) -> int:
    lines = ['*SPEF "IEEE 1481-1998"', f'*DESIGN "{top}"', '*DATE "ADLab ETRI05 OpenFlow"',
             '*VENDOR "ADLab"', f'*PROGRAM "ADLab route RC ({corner}, sheet R {sheet}, typical C)"',
             '*VERSION "1"', '*DESIGN_FLOW "PIN_CAP NONE"', '*DIVIDER /', '*DELIMITER :',
             '*BUS_DELIMITER [ ]', '*T_UNIT 1 NS', '*C_UNIT 1 PF', '*R_UNIT 1 OHM', '*L_UNIT 1 HENRY',
             '', '*PORTS']
    for side in ("input", "output"):
        for name in nl.port_bits(side):
            lines.append(f"{_esc(name)} {side[0].upper()}")
    n = 0
    for net, tree in sorted(post.trees.items()):
        if net not in drv or not sinks.get(net):
            continue
        n += 1
        driver = drv[net]
        pairs = [(tuple(driver.split("/", 1)) if "/" in driver else ("", driver), "O" if "/" in driver else "I")]
        pairs += [(s, "I" if s[0] else "O") for s in sinks[net]]
        cnet = post.net_c_timing_pf[net]
        name = _esc(net)
        lines += ["", f"*D_NET {name} {cnet:.9g}", "*CONN"]
        labels, joins = {}, []
        for (inst, pin), direction in pairs:
            node = tree.terminals[inst, pin]
            term = f"{_esc(inst)}:{_esc(pin)}" if inst else _esc(pin)
            lines.append(f"{'*I' if inst else '*P'} {term} {direction}")
            if node in labels:
                joins.append((labels[node], term))
            else:
                labels[node] = term

        def label(node):
            return labels.get(node, f"{name}:{node + 1}")

        caps = defaultdict(float)
        total = sum(e[3] for e in tree.edges)
        for a, b, _r, length, _layer in tree.edges:
            if total:
                caps[a] += cnet * length / total / 2
                caps[b] += cnet * length / total / 2
        if not total:
            caps[tree.root] = cnet
        lines.append("*CAP")
        for i, (node, c) in enumerate(caps.items(), 1):
            lines.append(f"{i} {label(node)} {c:.9g}")
        lines.append("*RES")
        res = [(label(a), label(b), r * 1000.0) for a, b, r, _l, _ly in tree.edges] + [(a, b, 0.0) for a, b in joins]
        for i, (a, b, r) in enumerate(res, 1):
            lines.append(f"{i} {a} {b} {r:.9g}")
        lines.append("*END")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return n


# ------------------------------------------------------------------ OpenROAD layer RC
def write_openroad_rc(out_dir: Path, lef, adlab_root: Path, lib_units: dict) -> dict:
    """etri05_rc_<corner>.tcl: set_layer_rc for MET1-3 / VIA1-2 from ETRI Design Rule electrical targets.

    R per um = sheet R (min/typ/max) / default routing width (tech LEF); C per um = area C x width +
    fringe C x 2 edges (typical table: the document gives no corner spread for C).  Units follow
    the Liberty (resistance kohm, capacitance pF)."""
    sys.path.insert(0, str(adlab_root))
    from adlab.verification.pex import etri_electrical_targets as et
    t = et.load()
    rsh, cut_r = t["sheet_resistance_ohm_sq"], t["contact_resistance_ohm"]
    cap_rows = {r["from"]: r for r in t["interconnect_capacitance"]["rows"] if r["to"] == "FIELD"}
    r_scale = {"kohm": 1e-3, "ohm": 1.0}[lib_units["resistance"]]
    c_scale = {"pf": 1e-3, "ff": 1.0}[lib_units["capacitance"]]       # from fF
    widths = {name: layer.width for name, layer in lef.layers.items()
              if (layer.kind or "").upper() == "ROUTING" and layer.width}
    out_dir.mkdir(parents=True, exist_ok=True)
    col = {"best": 0, "typical": 1, "worst": 2}
    table = {}
    for corner, k in col.items():
        lines = [f"# OpenROAD wire RC for the ETRI 0.5 um 2P3M kit, {corner} corner (generated by ADLab ETRI05 OpenFlow)",
                 f"# Source: {t['source']['document']}, page {rsh['page']} (sheet / via resistance, "
                 f"{rsh['columns'][k]} column) and page {t['interconnect_capacitance']['page']} (capacitance, typical only).",
                 "# R/um = sheet R / default width; C/um = area C x width + fringe C x 2 edges, to field (no coupling).",
                 f"# Units: resistance {lib_units['resistance']}, capacitance {lib_units['capacitance']} (as the Liberty)."]
        rows = {}
        for layer in ("MET1", "MET2", "MET3"):
            w = widths[layer]
            r_um = rsh[layer][k] / w * r_scale
            c_um = (cap_rows[layer]["area"] * w + 2 * cap_rows[layer]["fringe"]) * c_scale
            rows[layer] = {"width_um": w, "r_per_um": r_um, "c_per_um": c_um}
            lines.append(f"set_layer_rc -layer {layer} -resistance {r_um:.6g} -capacitance {c_um:.6g}")
        for via in ("VIA1", "VIA2"):
            r = cut_r[via][k] * r_scale
            rows[via] = {"r": r}
            lines.append(f"set_layer_rc -via {via} -resistance {r:.6g}")
        lines += ["set_wire_rc -signal -layer MET2", "set_wire_rc -clock -layer MET2"]
        (out_dir / f"etri05_rc_{corner}.tcl").write_text("\n".join(lines) + "\n", encoding="utf-8")
        table[corner] = rows
    return table
