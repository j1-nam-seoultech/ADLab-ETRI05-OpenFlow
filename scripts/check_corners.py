"""Checks of the derived SS/FF Liberty files (used by build_package.py)."""
from __future__ import annotations

import re
from pathlib import Path

from ofp_common import TOOLS, run
from ofp_corners import DELAY_KEYS, TRAN_KEYS, ratio_tables, xyce_crosscheck

import os

# Optional: ADLab's earlier Xyce measurements (tt_5v_27c / ss_4.5v_85c / ff_5.5v_-40c .lib) for a cross-check.
XYCE_REF = Path(os.environ.get("OFP_XYCE_REF", "/nonexistent"))


def table_order(tt, ss, ff) -> dict:
    """Count table points where SS >= TT >= FF holds for delay/transition tables."""
    n = ok = 0
    bad = []
    for cell, ct in tt.cells.items():
        for pin, pt in ct.pins.items():
            for k, at in enumerate(pt.timing):
                for key in DELAY_KEYS + TRAN_KEYS:
                    if key not in at.tables:
                        continue
                    a = at.tables[key].values
                    b = ss.cells[cell].pins[pin].timing[k].tables[key].values
                    c = ff.cells[cell].pins[pin].timing[k].tables[key].values
                    for i, row in enumerate(a):
                        for j, v in enumerate(row):
                            n += 1
                            if b[i][j] >= v >= c[i][j]:
                                ok += 1
                            elif len(bad) < 10:
                                bad.append([cell, pin, at.related_pin, key, i, j, c[i][j], v, b[i][j]])
    return {"points": n, "ordered": ok, "examples_not_ordered": bad}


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


def xyce(arcs, parse_liberty, lib_tt):
    """lib_tt: parsed ETRI TT library (gives the table index points)."""
    t = next(a.tables["cell_rise"] for c in lib_tt.cells.values() for p in c.pins.values() for a in p.timing
             if "cell_rise" in a.tables)
    return xyce_crosscheck(ratio_tables(arcs), XYCE_REF, parse_liberty, t.index1, t.index2)
