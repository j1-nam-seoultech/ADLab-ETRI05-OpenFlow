"""Wire parasitics of the ADLab P&R example as SPEF (typical / best / worst), and per-layer RC
settings for OpenROAD.  Both need ADLab Sim (the routed RC trees and its ETRI electrical targets);
without it the builder skips them, like the DEF example.

SPEF: ADLab's post-route model -- per-net RC tree from the routed metal (layer sheet resistance and
via resistance of the selected corner) and the timing capacitance of the net (filtered native PEX
ground + coupling C, never below the geometric C).  The net C is spread over the tree edges by
length, half to each end node, exactly as ADLab's own Elmore STA does, so OpenSTA with this SPEF
reproduces ADLab's post-route numbers.

Capacitance corners: ADLab's native extraction uses the calibrated NSPL Design Rule p.42 table only for
the typical ICT; for best/worst it falls back to an uncalibrated ICT parallel-plate estimate that is far
lower.  Best/worst C are therefore written as  calibrated typical C x estimate(corner) / estimate(typical),
where estimate(typical) is the same parallel-plate estimate run on a copy of the typical ICT.
"""
from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path

import shutil

CORNERS = ("typical", "best", "worst")


def estimate_copy(ict: Path, work: Path) -> Path:
    """Copy of an ETRI ICT corner folder under a non-corner name, so ADLab's extraction uses its plain
    ICT estimate (no Design Rule table) -- the common basis for the corner C ratios."""
    dst = work / "ict_estimate" / f"{ict.parent.name}_estimate"
    dst.mkdir(parents=True, exist_ok=True)
    for f in ict.parent.iterdir():
        if f.is_file():
            shutil.copy2(f, dst / f.name)
    return dst / ict.name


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
    fills = json.loads(Path(st["fills"]).read_text(encoding="utf-8"))

    def post_for(ict, sheet, tag):
        post = run_post_sta(nl, lib, cons, load_cell_shapes(st["ocp"]), routes, out_dir=out_dir / f".pex_{tag}",
                            kl=kl, fills=fills, sheet=sheet, ict=ict)
        cov = post.pex.get("sta_coverage", {})
        if post.pex.get("coverage_status") != "SUPPORTED_SUBSET" or not cov.get("complete"):
            raise RuntimeError(f"ADLab PEX coverage incomplete for {tag}: {post.pex.get('coverage_status')}")
        return post

    try:
        typ_ict = provider.contract.root / profile["rc"]["typical"]["ict"]["path"]
        est_typ = post_for(estimate_copy(typ_ict, out_dir), "typ", "typical_estimate")
        est_typ_c = sum(est_typ.net_c_pf.values())
        typ_post = None
        for corner in CORNERS:
            rc = profile["rc"][corner]
            post = post_for(provider.contract.root / rc["ict"]["path"], rc["sheet"], corner)
            if corner == "typical":
                typ_post, ratio, cnet = post, 1.0, dict(post.net_c_timing_pf)
            else:
                ratio = sum(post.net_c_pf.values()) / est_typ_c if est_typ_c else 1.0
                cnet = {n: c * ratio for n, c in typ_post.net_c_timing_pf.items()}
            path = out_dir / f"{top}_{corner}.spef"
            nets = _spef(path, top, nl, post, drv, sinks, corner, rc["sheet"], cnet)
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
                "c_ratio_to_typical": round(ratio, 4),
                "total_wire_c_pf": round(sum(cnet.values()), 6),
                "adlab_native_total_c_pf": round(sum(post.net_c_timing_pf.values()), 6),
                "total_wire_length_um": round(wire_len, 2),
                "r_kohm_per_um_by_layer": {k: v[0] / v[1] for k, v in sorted(r_len.items()) if v[1]},
                "adlab_setup_slack_ns": round(setup, 3) if setup is not None else None,
                "adlab_hold_slack_ns": round(hold, 3) if hold is not None else None}
        result["typical_estimate_total_c_pf"] = round(est_typ_c, 6)
    finally:
        release_dcaps(kl)
    return result


def _spef(path: Path, top: str, nl, post, drv, sinks, corner: str, sheet: str, cnet_map=None) -> int:
    lines = ['*SPEF "IEEE 1481-1998"', f'*DESIGN "{top}"', '*DATE "ADLab ETRI05 OpenFlow"',
             '*VENDOR "ADLab"', f'*PROGRAM "ADLab route RC ({corner}, sheet R {sheet})"',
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
        cnet = (cnet_map or post.net_c_timing_pf)[net]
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
FIXTURE_UM = 1000.0     # straight test wire length


def _wire_values(lines):
    """R (ohm), ground C per wire (fF), coupling C (fF) from an ADLab straight-wire extraction."""
    r = {}
    gnd = {}
    cc = 0.0
    for ln in lines:
        t = ln.split()
        if not t or t[0].startswith("*") or t[0].startswith("."):
            continue
        if t[0].startswith("R"):
            r[t[1]] = float(t[3])
        elif t[0].startswith("CC"):
            cc += float(t[3]) * 1e15
        elif t[0].startswith("C"):
            node = t[2] if t[1] == "0" else t[1]
            gnd[node] = gnd.get(node, 0.0) + float(t[3]) * 1e15
    return r.get("A"), gnd.get("A", 0.0) + gnd.get("B", 0.0), cc


def write_openroad_rc(out_dir: Path, lef, adlab_root: Path, lib_units: dict, ict_dir: Path, work: Path) -> dict:
    """etri05_rc_<corner>.tcl: set_layer_rc for MET1-3 / VIA1-2 per ETRI Assura ICT corner.

    Each metal is extracted by ADLab's verified straight-wire PEX (adlab/pdk/metal_pex.etri_wire) with the
    ICT of the corner, at the tech-LEF default width: alone (isolated) and next to a parallel wire at the
    routing-pitch spacing (pitch - width).  C per um written for OpenROAD = ground C of the wire with a
    neighbour + coupling to TWO neighbours (a routed track between two others, neighbours quiet);
    the isolated value is reported too.  Ground C at best/worst = calibrated typical x estimate(corner) /
    estimate(typical) (see the module note); coupling C from the corner's 2D table (caps2d).  Via R = ETRI Design Rule p.41 per cut (min/typ/max), as in the
    example SPEF.  Units follow the Liberty (resistance kohm, capacitance pF)."""
    sys.path.insert(0, str(adlab_root))
    from adlab.pdk.metal_pex import etri_wire
    from adlab.verification.pex import etri_electrical_targets as et
    cut_r = et.load()["contact_resistance_ohm"]
    r_scale = {"kohm": 1e-3, "ohm": 1.0}[lib_units["resistance"]]
    c_scale = {"pf": 1e-3, "ff": 1.0}[lib_units["capacitance"]]       # from fF
    out_dir.mkdir(parents=True, exist_ok=True)
    col = {"best": 0, "typical": 1, "worst": 2}
    table = {}
    L = FIXTURE_UM
    typ_ict = Path(ict_dir) / "typical" / "ETRI_0p5UM_CMOS_typical.ict"
    est_ict = estimate_copy(typ_ict, work)
    cal, est = {}, {}
    for layer in ("MET1", "MET2", "MET3"):
        ly = lef.layers[layer]
        w, gap = ly.width, ly.pitch - ly.width
        cal[layer] = (_wire_values(etri_wire(typ_ict, layer, length=L, width=w)["netlist"])[1],
                      _wire_values(etri_wire(typ_ict, layer, length=L, width=w, gap=gap)["netlist"])[1])
        est[layer] = (_wire_values(etri_wire(est_ict, layer, length=L, width=w)["netlist"])[1],
                      _wire_values(etri_wire(est_ict, layer, length=L, width=w, gap=gap)["netlist"])[1])
    for corner, k in col.items():
        ict = Path(ict_dir) / corner / f"ETRI_0p5UM_CMOS_{corner}.ict"
        lines = [f"# OpenROAD wire RC for the ETRI 0.5 um 2P3M kit, {corner} corner (generated by ADLab ETRI05 OpenFlow)",
                 f"# Metals: ADLab straight-wire extraction with the ETRI Assura ICT ({ict.name}), default LEF width,",
                 "#   C/um = ground C next to a neighbour + coupling to two neighbours at routing-pitch spacing (quiet);",
                 "#   best/worst ground C = typical (Design Rule p.42 calibrated) x ICT estimate(corner)/estimate(typical).",
                 f"# Vias: ETRI Design Rule v1.1 p.41, {('min', 'typ', 'max')[k]} column, per cut.",
                 f"# Units: resistance {lib_units['resistance']}, capacitance {lib_units['capacitance']} (as the Liberty)."]
        rows = {}
        for layer in ("MET1", "MET2", "MET3"):
            ly = lef.layers[layer]
            w, gap = ly.width, ly.pitch - ly.width
            r_iso, g_iso, _ = _wire_values(etri_wire(ict, layer, length=L, width=w)["netlist"])
            r_par, g_par, cc = _wire_values(etri_wire(ict, layer, length=L, width=w, gap=gap)["netlist"])
            if corner != "typical":                    # calibrated typical x estimate ratio
                g_iso = cal[layer][0] * g_iso / est[layer][0]
                g_par = cal[layer][1] * g_par / est[layer][1]
            r_um = r_iso / L * r_scale
            c_dense = (g_par + 2 * cc) / L
            rows[layer] = {"width_um": w, "spacing_um": gap, "r_per_um": r_um, "c_per_um": c_dense * c_scale,
                           "c_isolated_ff_per_um": g_iso / L, "c_ground_with_neighbour_ff_per_um": g_par / L,
                           "c_coupling_ff_per_um_each": cc / L}
            lines.append(f"set_layer_rc -layer {layer} -resistance {r_um:.6g} -capacitance {c_dense * c_scale:.6g}"
                         f"   ;# isolated {g_iso / L * c_scale:.4g}")
        for via in ("VIA1", "VIA2"):
            r = cut_r[via][k] * r_scale
            rows[via] = {"r": r}
            lines.append(f"set_layer_rc -via {via} -resistance {r:.6g}")
        lines += ["set_wire_rc -signal -layer MET2", "set_wire_rc -clock -layer MET2"]
        (out_dir / f"etri05_rc_{corner}.tcl").write_text("\n".join(lines) + "\n", encoding="utf-8")
        table[corner] = rows
    return table
