"""Checks of the derived SS/FF Liberty files (used by build_package.py)."""
from __future__ import annotations

import re
from pathlib import Path

from ofp_common import TOOLS, run
from ofp_corners import DELAY_KEYS, TRAN_KEYS, ratio_tables, xyce_crosscheck


def table_order(tt, libs: dict) -> dict:
    """Process ordering at each (V, T): SS >= TT >= FF on every delay/transition table point.
    ``libs``: {corner name: parsed Liberty} for the 25 PVT points."""
    from ofp_corners import CORNERS
    n = ok = 0
    by = {"delay": [0, 0], "transition": [0, 0]}
    bad = []
    groups = {}
    for name, c in CORNERS.items():
        if name in libs:
            groups.setdefault((c["v"], c["t"]), {})[c["model"]] = libs[name]
    for (v, t), g in sorted(groups.items()):
        if not all(m in g for m in ("SS", "TT", "FF")):
            continue
        for cell, ct in tt.cells.items():
            for pin, pt in ct.pins.items():
                for k, at in enumerate(pt.timing):
                    for key in DELAY_KEYS + TRAN_KEYS:
                        if key not in at.tables:
                            continue
                        a = g["TT"].cells[cell].pins[pin].timing[k].tables[key].values
                        b = g["SS"].cells[cell].pins[pin].timing[k].tables[key].values
                        c = g["FF"].cells[cell].pins[pin].timing[k].tables[key].values
                        for i, row in enumerate(a):
                            for j, val in enumerate(row):
                                n += 1
                                kind = "delay" if key in DELAY_KEYS else "transition"
                                by[kind][1] += 1
                                if b[i][j] >= val >= c[i][j]:
                                    ok += 1
                                    by[kind][0] += 1
                                elif len(bad) < 10:
                                    bad.append([f"{v:g}V/{t:g}C", cell, pin, at.related_pin, key, i, j,
                                                c[i][j], val, b[i][j]])
    return {"points": n, "ordered": ok, "delay": by["delay"], "transition": by["transition"],
            "examples_not_ordered": bad}


def tt_vs_etri(arcs, chosen, lib, capleak) -> dict:
    """ngspice reference (TT 5 V 25 C, matched side-input state) vs the ETRI TT Liberty, every table point."""
    import statistics as st
    from ofp_corners import REF
    grp = {"delay_comb": [], "delay_seq": [], "transition_comb": [], "transition_seq": []}
    per_cell = {}
    for (cell, arc, edge, si, corner), (d, t) in arcs.items():
        if corner != REF or (chosen and chosen.get((cell, arc, edge), si) != si):
            continue
        out, rel, ttype, sense = arc.split("|")
        a = next(x for x in lib.cells[cell].pins[out].timing
                 if (x.related_pin, x.timing_type or "combinational", x.timing_sense or "") == (rel, ttype, sense))
        kind = "seq" if ttype != "combinational" or lib.cells[cell].seq else "comb"
        for key, mat, g in ((f"cell_{edge}", d, "delay"), (f"{edge}_transition", t, "transition")):
            if key not in a.tables:
                continue
            for row, rr in zip(mat, a.tables[key].values):
                for v, r in zip(row, rr):
                    if v is not None and r > 0:
                        e = 100 * (v - r) / r
                        grp[f"{g}_{kind}"].append(e)
                        per_cell.setdefault(cell, []).append(abs(e))
    caps = []
    for (cell, corner), v in capleak.items():
        if corner == REF:
            for p, c in v["cap_pf"].items():
                r = lib.cells[cell].pins[p].capacitance
                if r:
                    caps.append(100 * (c - r) / r)
    grp["pin_capacitance"] = caps

    def summ(x):
        if not x:
            return None
        a = sorted(abs(v) for v in x)
        return {"points": len(x), "mean_signed_pct": round(st.mean(x), 2), "mean_abs_pct": round(st.mean(a), 2),
                "p95_abs_pct": round(a[int(0.95 * (len(a) - 1))], 2), "max_abs_pct": round(a[-1], 2)}
    worst = sorted(((st.mean(v), c) for c, v in per_cell.items()), reverse=True)[:5]
    return {**{k: summ(v) for k, v in grp.items()},
            "worst_cells_mean_abs_pct": [[c, round(m, 1)] for m, c in worst]}


def tools_read(libs, work: Path) -> dict:
    work.mkdir(parents=True, exist_ok=True)
    res = {}
    for lib in libs:
        y = run([TOOLS["yosys"], "-q", "-p", f"read_liberty -lib {lib}"], cwd=work)
        tcl = work / f"read_{lib.stem}.tcl"
        tcl.write_text(f"read_liberty {lib}\nputs \"OK [llength [get_lib_cells */*]]\"\nexit\n", encoding="utf-8")
        s = run([TOOLS["sta"], "-no_splash", "-exit", str(tcl)], cwd=work)
        m = re.search(r"OK (\d+)", s.stdout)
        res[lib.name] = {"yosys_ok": y.returncode == 0, "opensta_cells": int(m.group(1)) if m else None,
                         "opensta_warnings": len(re.findall(r"^Warning", s.stdout, re.M))}
    return res


def xyce(arcs, parse_liberty, lib_tt, chosen=None, xyce_dir=None):
    """lib_tt: parsed ETRI TT library (gives the table index points)."""
    t = next(a.tables["cell_rise"] for c in lib_tt.cells.values() for p in c.pins.values() for a in p.timing
             if "cell_rise" in a.tables)
    return xyce_crosscheck(ratio_tables(arcs, chosen), xyce_dir, parse_liberty, t.index1, t.index2)


def constraints_vs_etri(meas: dict, lib) -> dict:
    """ngspice reference timing checks (TT 5 V 25 C, all 5 x 5 points) vs the ETRI TT tables (ns)."""
    from ofp_corners import REF
    rows = {}
    for (cell, pin, rel, ttype, key, corner), vals in meas.items():
        if corner != REF:
            continue
        a = next(x for x in lib.cells[cell].pins[pin].timing
                 if x.related_pin == rel and (x.timing_type or "") == ttype)
        if key not in a.tables:          # added D-falling table: no ETRI value to compare
            continue
        ref = a.tables[key].values
        d = [v - r for row, rr in zip(vals, ref) for v, r in zip(row, rr) if v is not None]
        miss = sum(1 for row in vals for v in row if v is None)
        if d:
            rows[f"{cell} {pin}/{rel} {ttype} {key}"] = {
                "mean_diff_ns": round(sum(d) / len(d), 3), "max_abs_diff_ns": round(max(abs(x) for x in d), 3),
                "not_found": miss}
    allv = [r["max_abs_diff_ns"] for r in rows.values()]
    return {"tables": rows, "worst_abs_diff_ns": max(allv) if allv else None}
