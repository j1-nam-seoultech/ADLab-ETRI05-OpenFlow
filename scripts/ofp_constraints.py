"""Timing checks (setup / hold / recovery / removal) of the ETRI sequential cells measured in ngspice.

Each ETRI constraint table point (constrained-pin slew x clock slew) is measured on the ETRI PEX netlist at
the reference (TT, 5.0 V, 25 C) and at every PVT point, so that the corner Liberty can apply
ETRI TT x ngspice(corner) / ngspice(reference) as for the delay tables.

Criteria: setup / recovery -- the smallest separation for which the intended value is stored and the
clock-to-Q delay is at most PUSHOUT above its value at a relaxed separation; hold / removal -- the smallest
separation for which the stored value is still the old one (functional).  LATCHX1 setup is functional
too (a transparent latch has no clock-to-Q edge to push out).  Found by nested 9-point scans
(1.25 ns -> 156 ps -> 20 ps -> 2.4 ps).  Sign convention as in Liberty:
setup / recovery = time the constrained edge must come BEFORE the clock edge, hold / removal = time it
must stay AFTER it (both at 50 %).  Non-sequential DFFSR checks (R vs S) are not measured; they keep the
cell's clear/preset ratio.
"""
from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from ofp_common import TOOLS, run
from ofp_corners import CORNERS, REF

TC = 14.0          # 50 % time of the measured clock edge (ns)
CHECK_AT = 24.0    # Q is sampled here
N = 9              # separations per simulation
LEVELS = 4
PUSHOUT = 0.10     # setup / recovery: allowed clock-to-Q increase
MEASURED = ("setup_rising", "setup_falling", "hold_rising", "hold_falling",
            "recovery_rising", "removal_rising")


def _ramp50(t50, v0, v1, slew):
    tr = slew / 0.6                       # Liberty slew is 20-80 %, derate 1
    return [(t50 - tr / 2, v0), (t50 + tr / 2, v1)]


def _pwl(points, name, node):
    pts = [(0.0, points[0][1])] + [p for p in points if p[0] > 0]
    return f"{name} {node} 0 PWL(" + " ".join(f"{t:.5g}n {v:.4g}" for t, v in pts) + ")"


def plan(lib, added_only=False) -> list:
    """[(cell, pin, related, timing_type, table_key, table)] of the measured timing checks: every ETRI
    constraint table, plus a fall_constraint (D falling) for setup_*/hold_* arcs where ETRI gives only
    rise_constraint (measured on the rise table's axes; ``added_only`` lists just these)."""
    out = []
    for cell, lc in sorted(lib.cells.items()):
        if not lc.seq:
            continue
        for pin, pt in lc.pins.items():
            for a in pt.timing:
                if (a.timing_type or "") in MEASURED:
                    for key, t in a.tables.items():
                        if key in ("rise_constraint", "fall_constraint") and not added_only:
                            out.append((cell, pin, a.related_pin, a.timing_type, key, t))
                    if (a.timing_type.startswith(("setup_", "hold_")) and "rise_constraint" in a.tables
                            and "fall_constraint" not in a.tables):
                        out.append((cell, pin, a.related_pin, a.timing_type, "fall_constraint",
                                    a.tables["rise_constraint"]))
    return out


def added_keys(lib) -> set:
    return {(c, p, r, t, k) for c, p, r, t, k, _ in plan(lib, added_only=True)}


def _waves(cell, ins, pin, rel, ttype, key, V, sd, sc, deltas):
    """Return (shared {pin: pwl}, per-instance {pin: pwl} list, expected Q per instance)."""
    lv = lambda b: V if b else 0.0  # noqa: E731
    neg = ttype.endswith("falling")
    latch = cell.startswith("LATCH")
    rising_c = key == "rise_constraint"
    kind = ttype.split("_")[0]
    shared, per, expect = {}, [], None
    # clock: measured active edge at TC
    if latch:                     # transparent while CLK high, closes on the falling edge at TC
        shared["CLK"] = [(0, V)] + _ramp50(TC, V, 0, sc)
    elif kind in ("recovery", "removal"):
        shared["CLK"] = [(0, 0)] + _ramp50(TC, 0, V, sc) + _ramp50(TC + 6, V, 0, 0.15)
    elif neg:
        shared["CLK"] = ([(0, V)] + _ramp50(3, V, 0, 0.15) + _ramp50(7, 0, V, 0.15) + _ramp50(TC, V, 0, sc)
                         + _ramp50(TC + 6, 0, V, 0.15))
    else:
        shared["CLK"] = ([(0, 0)] + _ramp50(3, 0, V, 0.15) + _ramp50(7, V, 0, 0.15) + _ramp50(TC, 0, V, sc)
                         + _ramp50(TC + 6, V, 0, 0.15))
    if "R" in ins and pin == "D":
        shared["R"] = [(0, V)]
        shared["S"] = [(0, V)]
    for dl in deltas:
        w = {}
        if pin == "D":
            new = 1 if rising_c else 0
            old = 1 - new
            if kind == "setup":
                w["D"] = [(0, lv(old))] + _ramp50(TC - dl, lv(old), lv(new), sd)
                expect = new
            else:                 # hold: start at new (stored), go to old before the clock, back to new after it
                if latch:
                    w["D"] = [(0, lv(old))] + _ramp50(TC + dl, lv(old), lv(new), sd)
                else:
                    w["D"] = [(0, lv(new))] + _ramp50(8.5, lv(new), lv(old), 0.15) + _ramp50(TC + dl, lv(old), lv(new), sd)
                expect = old
        else:                     # R or S released (rising) around the clock edge
            other = "S" if pin == "R" else "R"
            d = 1 if pin == "R" else 0          # clock would load the opposite of the forced value
            w["D"] = [(0, lv(d))]
            w[other] = [(0, V)]
            t50 = TC - dl if kind == "recovery" else TC + dl
            w[pin] = [(0, 0.0)] + _ramp50(t50, 0, V, sd)
            expect = d if kind == "recovery" else 1 - d
        per.append(w)
    return shared, per, expect


def _netlist(cell, pins, ins, corner, pex, model, shared, per, q_edge=None, clk_edge="RISE"):
    c = CORNERS[corner]
    V = c["v"]
    L = [f"* {cell} constraint {corner}", f".lib '{model}' {c['model']}", f".temp {c['t']:g}",
         f".include '{pex}'", f"VDD vdd 0 {V:g}", ".option method=gear"]
    for p, pts in shared.items():
        L.append(_pwl(pts, f"V{p}_s", f"{p.lower()}_s"))
    for k, w in enumerate(per):
        for p, pts in w.items():
            L.append(_pwl(pts, f"V{p}_{k}", f"{p.lower()}_{k}"))
        conn = []
        for p in pins:
            if p == "VDD":
                conn.append("vdd")
            elif p == "VSS":
                conn.append("0")
            elif p in ins:
                conn.append(f"{p.lower()}_{k}" if p in w else f"{p.lower()}_s")
            else:
                conn.append(f"o_{p.lower()}_{k}")
        L.append(f"X{k} {' '.join(conn)} {cell}")
        for p in pins:
            if p not in ins and p not in ("VDD", "VSS"):
                L.append(f"C{p}_{k} o_{p.lower()}_{k} 0 10f")
        L.append(f".meas tran q{k} FIND v(o_q_{k}) AT={CHECK_AT:g}n")
        if q_edge:
            L.append(f".meas tran d{k} TRIG v(clk_s) VAL={V / 2:g} {clk_edge}=1 TD={TC - 1:g}n "
                     f"TARG v(o_q_{k}) VAL={V / 2:g} {q_edge}=1 TD={TC - 1:g}n")
    L += [f".tran 0.02n {CHECK_AT + 1:g}n 0 0.1n", ".end", ""]
    return "\n".join(L)


def _scan(work: Path, tag: str, args, deltas, ref_d=None):
    """Pass/fail per separation; also returns the clock-to-Q delays (setup / recovery)."""
    cell, pins, ins, pin, rel, ttype, key, corner, pex, model, sd, sc = args
    V = CORNERS[corner]["v"]
    shared, per, expect = _waves(cell, ins, pin, rel, ttype, key, V, sd, sc, deltas)
    kind = ttype.split("_")[0]
    push = kind in ("setup", "recovery") and not cell.startswith("LATCH")   # latch: Q follows D, no clock edge
    clk_edge = "FALL" if ttype.endswith("falling") else "RISE"
    q_edge = ("RISE" if expect else "FALL") if push else None
    path = work / f"{tag}.sp"
    path.write_text(_netlist(cell, pins, ins, corner, pex, model, shared, per, q_edge, clk_edge), encoding="utf-8")
    p = run([TOOLS["ngspice"], "-b", path.name], cwd=work, timeout=900)
    path.unlink(missing_ok=True)
    got = {int(m.group(1)): float(m.group(2)) for m in re.finditer(r"^q(\d+)\s*=\s*([-+0-9.eE]+)", p.stdout, re.M)}
    dly = {int(m.group(1)): float(m.group(2)) * 1e9 for m in
           re.finditer(r"^d(\d+)\s*=\s*([-+0-9.eE]+)", p.stdout, re.M)}
    ok = [(k in got) and ((got[k] > V / 2) == bool(expect)) for k in range(len(deltas))]
    if push:
        if ref_d is None:
            ref_d = dly.get(len(deltas) - 1)
        ok = [o and ref_d is not None and k in dly and dly[k] <= ref_d * (1 + PUSHOUT) for k, o in enumerate(ok)]
    return ok, ref_d


def _search(work: Path, tag: str, args, lo=-4.0, hi=6.0):
    """Smallest separation from which every larger one passes; None if no pass in range."""
    ref_d = None
    for level in range(LEVELS):
        deltas = [lo + (hi - lo) * i / (N - 1) for i in range(N)]
        ok, ref_d = _scan(work, f"{tag}_{level}", args, deltas, ref_d)
        if not ok[-1]:
            # level 0: nothing passes in range; deeper: the bracket's upper end passed one level up
            # (re-simulated at the pushout limit it may flip by numerical noise) -> keep it
            return None if level == 0 else hi
        i = N - 1
        while i > 0 and ok[i - 1]:
            i -= 1
        if i == 0:
            return deltas[0]
        lo, hi = deltas[i - 1], deltas[i]
    return hi


CORNER_POINTS = (0, 2, 4)   # table rows/columns measured at the PVT corners (the reference gets all 5 x 5)


def measure(lib, pex_dir: Path, pex_pins: dict, model_lib: Path, work: Path, corners=None, jobs=44,
            skip=None, added_only=False) -> dict:
    """{(cell, pin, related, timing_type, key, corner): 5x5 separations in ns (None = not measured / found)}."""
    work.mkdir(parents=True, exist_ok=True)
    corners = [REF] + list(corners or [c for c in CORNERS if c != REF])
    tasks = []
    for cell, pin, rel, ttype, key, t in plan(lib, added_only):
        if skip and (cell, pin, rel, ttype, key, REF) in skip:
            continue
        lc = lib.cells[cell]
        ins = [p for p, v in lc.pins.items() if v.direction == "input"]
        pex = (pex_dir / f"{cell}.pex.spice").resolve()
        for corner in corners:
            pts = range(5) if corner == REF else CORNER_POINTS
            for i in pts:
                for j in pts:
                    tag = f"{cell}_{pin}_{rel}_{ttype}_{key}_{corner}_{i}{j}"
                    args = (cell, pex_pins[cell], ins, pin, rel, ttype, key, corner, pex, model_lib.resolve(),
                            t.index1[i], t.index2[j])
                    tasks.append(((cell, pin, rel, ttype, key, corner), i, j, tag, args))
    out = {}
    with ThreadPoolExecutor(max_workers=jobs) as ex:
        futs = [(ex.submit(_search, work, tag, args), k, i, j) for k, i, j, tag, args in tasks]
        for f, k, i, j in futs:
            out.setdefault(k, [[None] * 5 for _ in range(5)])[i][j] = f.result()
    return out, len(tasks)


def _fill(m):
    """Fill rows/columns 1 and 3 of a 5x5 table measured at 0/2/4 by linear interpolation of neighbours."""
    m = [list(r) for r in m]
    for i in (0, 2, 4):
        for j in (1, 3):
            if m[i][j] is None and m[i][j - 1] is not None and m[i][j + 1] is not None:
                m[i][j] = (m[i][j - 1] + m[i][j + 1]) / 2
    for i in (1, 3):
        for j in range(5):
            if m[i][j] is None and m[i - 1][j] is not None and m[i + 1][j] is not None:
                m[i][j] = (m[i - 1][j] + m[i + 1][j]) / 2
    return m


def transforms(meas: dict, small_ns: float) -> dict:
    """{(cell, pin, related, ttype, key, corner): 5x5 ("k", ratio) / ("d", delta)} for the PVT corners.
    One mode per table: ratio when every reference value is >= small_ns in magnitude with one sign,
    otherwise an additive difference; values between the measured corner points are interpolated."""
    out = {}
    for (cell, pin, rel, ttype, key, corner), vals in meas.items():
        if corner == REF:
            continue
        ref = meas.get((cell, pin, rel, ttype, key, REF))
        if ref is None:
            continue
        pts = [(ref[i][j], vals[i][j]) for i in range(5) for j in range(5)
               if ref[i][j] is not None and vals[i][j] is not None]
        if not pts:
            continue
        ratio = all(abs(a) >= small_ns for a, _ in pts) and all(b / a > 0 for a, b in pts)
        m = [[None] * 5 for _ in range(5)]
        for i in range(5):
            for j in range(5):
                a, b = ref[i][j], vals[i][j]
                if a is not None and b is not None:
                    m[i][j] = b / a if ratio else b - a
        m = _fill(m)
        out[(cell, pin, rel, ttype, key, corner)] = [[None if v is None else (("k" if ratio else "d"), v)
                                                      for v in r] for r in m]
    return out


def absolute_tables(meas: dict, lib) -> dict:
    """{(cell, pin, related, ttype, "fall_constraint", corner): 5x5 ns} for the added D-falling checks --
    absolute ngspice values (ETRI gives no TT table to scale), corners interpolated from 3x3 points."""
    out = {}
    added = added_keys(lib)
    for (cell, pin, rel, ttype, key, corner), vals in meas.items():
        if (cell, pin, rel, ttype, key) in added:
            m = _fill(vals)
            if all(v is not None for r in m for v in r):
                out[(cell, pin, rel, ttype, key, corner)] = m
    return out
