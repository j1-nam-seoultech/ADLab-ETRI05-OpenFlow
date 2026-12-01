"""PVT corner Liberty files derived from the ETRI TT Liberty with ngspice k-factor tables.

25 PVT points: MOS corner TT/SS/FF/SF/FS x (4.5 V, -40 C), (4.5 V, 85 C), (5.0 V, 27 C), (5.5 V, -40 C),
(5.5 V, 85 C).  For every timing arc and every point of its 5 x 5 (input slew x load) table, the same
ETRI PEX netlist is simulated in ngspice at the reference (TT, 5.0 V, 25 C = the ETRI TT Liberty
condition) and at each PVT point.  Corner value = ETRI_TT_value x ngspice_corner / ngspice_ref (per
point), so the ETRI calibration at TT is kept and only the PVT shift comes from the ETRI SPICE models.

Measurement conditions follow the ETRI tables: for a combinational arc with several sensitizing
side-input states, the state whose ngspice reference delay best matches the ETRI TT table is used
(the ETRI characterization uses one state per arc); for a three-state output the table load index
includes the output pin capacitance, so the external load is index - pin capacitance.

Simulated directly: combinational arcs (side-input state matched to ETRI, see above),
clock-to-Q (rising/falling edge), latch D->Q, DFFSR clear (R->Q fall) and preset (S->Q rise),
input pin capacitance; timing checks setup/hold/recovery/removal (ofp_constraints.py, same ratio scheme).
Scaled by one cell factor: three-state enable/disable (the cell's A->Y ratio) and the DFFSR non-sequential
R/S checks (clear/preset ratio).  Leakage is kept at the TT value (ngspice device leakage of these
models is below 0.1 pA, under the simulator's gmin floor); internal power -> (V/5.0)^2.
"""
from __future__ import annotations

import json
import math
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from ofp_common import TOOLS, eval_lib, run, vectors

REF = "ref"
PVT_VT = ((4.5, -40.0), (4.5, 85.0), (5.0, 27.0), (5.5, -40.0), (5.5, 85.0))
PVT_MOS = ("TT", "SS", "FF", "SF", "FS")


def corner_name(model: str, v: float, t: float) -> str:
    return f"{model.lower()}_{v:.2f}".replace(".", "p") + f"v_{'m' if t < 0 else ''}{abs(t):g}c"


CORNERS = {REF: {"model": "TT", "v": 5.0, "t": 25.0}}
for _m in PVT_MOS:
    for _v, _t in PVT_VT:
        CORNERS[corner_name(_m, _v, _t)] = {"model": _m, "v": _v, "t": _t}
PVT = [c for c in CORNERS if c != REF]
XYCE_REF = "tt_5v_27c"     # Xyce bundle reference point (2 C from the ETRI TT 25 C; treated as the same TT point)
CHECK_TYPES = ("setup", "hold", "recovery", "removal", "non_seq", "three_state")


def xyce_name(corner: str) -> str:
    c = CORNERS[corner]
    return f"{c['model'].lower()}_{c['v']:g}v_{c['t']:g}c"


def _xeval(t, coords):
    """Value of Liberty table ``t`` at ``coords`` (by axis variable), clamped to its index range."""
    if not t.index2 and len(t.index1) == 1:
        return t.values[0][0]
    c = {}
    for var, idx in ((t.var1, t.index1), (t.var2, t.index2)):
        if var and idx:
            c[var] = min(max(coords.get(var, idx[0]), idx[0]), idx[-1])
    return t.at(**c)


def xyce_transforms(lib, xdir: Path, parse_liberty, corners=None) -> dict:
    """{(cell, pin, related_pin, timing_type, table_key, corner): 5x5 transform} for the ETRI timing-check
    and three-state tables, from the Xyce bundle: ratio Xyce(corner)/Xyce(TT) at each ETRI table point
    (additive difference where |Xyce TT| < SMALL_NS).  Empty when the bundle is not available."""
    corners = list(corners or PVT)
    if xdir is None or not (Path(xdir) / f"{XYCE_REF}.lib").exists():
        return {}
    xt = parse_liberty(Path(xdir) / f"{XYCE_REF}.lib")
    xc = {c: parse_liberty(Path(xdir) / f"{xyce_name(c)}.lib") for c in corners}
    out = {}
    for cell, lc in lib.cells.items():
        if cell not in xt.cells:
            continue
        for pin, pt in lc.pins.items():
            for a in pt.timing:
                ttype = a.timing_type or "combinational"
                if not ttype.startswith(CHECK_TYPES):
                    continue
                xa = next((b for b in xt.cells[cell].pins.get(pin).timing if b.related_pin == a.related_pin
                           and (b.timing_type or "combinational") == ttype), None) if pin in xt.cells[cell].pins else None
                if xa is None:
                    continue
                for key, et in a.tables.items():
                    xkey = key if key in xa.tables else next(iter(xa.tables), None)
                    if xkey is None:
                        continue
                    for corner in corners:
                        xb = next((b for b in xc[corner].cells[cell].pins[pin].timing if b.related_pin == a.related_pin
                                   and (b.timing_type or "combinational") == ttype), None)
                        if xb is None or xkey not in xb.tables:
                            continue
                        rows = []
                        for x in et.index1:
                            row = []
                            for y in (et.index2 or [None]):
                                co = {et.var1: x}
                                if et.var2:
                                    co[et.var2] = y
                                vt, vc = _xeval(xa.tables[xkey], co), _xeval(xb.tables[xkey], co)
                                row.append(("k", vc / vt) if abs(vt) >= SMALL_NS and vc / vt > 0 else ("d", vc - vt))
                            rows.append(row)
                        out[(cell, pin, a.related_pin, ttype, key, corner)] = rows
    return out
NAME = {c: c for c in PVT}
METHOD_VERSION = "kfactor-4-pvt25"   # bump when the simulated stimuli/measurements change
SMALL_NS = 0.30   # below this TT-simulated value a point uses an additive delta instead of a ratio
DELAY_KEYS = ("cell_rise", "cell_fall")
TRAN_KEYS = ("rise_transition", "fall_transition")


# ------------------------------------------------------------------ stimulus building
def _ramp(t0, v0, v1, slew):
    tr = slew / 0.6                       # Liberty slew is 20-80 %, derate 1
    return [(t0, v0), (t0 + tr, v1)]


def _pwl(points, name, node):
    pts = [(0.0, points[0][1])] + [p for p in points if p[0] > 0]
    return f"{name} {node} 0 PWL(" + " ".join(f"{t:.4g}n {v:.4g}" for t, v in pts) + ")"


def _plan_arcs(cell, lc):
    """Yield arc jobs: dict(out, rel, ttype, sense, out_edge, setups=[(stimfn, tev, rel_dir)])."""
    ins = [p for p, v in lc.pins.items() if v.direction == "input"]
    jobs = []
    for out, pin in lc.pins.items():
        for arc in pin.timing:
            tt = arc.timing_type or "combinational"
            if not any(k in arc.tables for k in DELAY_KEYS + TRAN_KEYS):
                continue
            key = (out, arc.related_pin, tt, arc.timing_sense or "")
            for edge in ("rise", "fall"):
                setups = []
                if tt == "combinational" and lc.seq is None:
                    others = [p for p in ins if p != arc.related_pin]
                    for vec in vectors(others):
                        lo = dict(vec, **{arc.related_pin: 0})
                        hi = dict(vec, **{arc.related_pin: 1})
                        if pin.three_state and (eval_lib(pin.three_state, lo) or eval_lib(pin.three_state, hi)):
                            continue
                        f0, f1 = eval_lib(pin.function, lo), eval_lib(pin.function, hi)
                        if f0 == f1:
                            continue
                        in_dir = "rise" if (f1 == 1) == (edge == "rise") else "fall"
                        if arc.timing_sense == "positive_unate" and in_dir != edge:
                            continue
                        if arc.timing_sense == "negative_unate" and in_dir == edge:
                            continue
                        setups.append(("comb", vec, in_dir))
                elif tt == "combinational" and lc.seq and lc.seq.kind == "latch":
                    setups.append(("latch_d", {}, edge))
                elif tt in ("rising_edge", "falling_edge"):
                    setups.append(("clk_q", {"d": 1 if edge == "rise" else 0, "neg": tt == "falling_edge",
                                             "latch": bool(lc.seq and lc.seq.kind == "latch")},
                                   "fall" if tt == "falling_edge" else "rise"))
                elif tt == "clear" and edge == "fall":
                    setups.append(("clear", {}, "fall"))
                elif tt == "preset" and edge == "rise":
                    setups.append(("preset", {}, "fall"))
                if setups:
                    jobs.append({"key": key, "edge": edge, "setups": setups})
    return jobs


def _stimulus(kind, info, in_dir, rel, ins, V, slew):
    """Return ({pin: pwl points or level}, t_event).  rel pin waveform uses `slew`."""
    lv = lambda b: V if b else 0.0  # noqa: E731
    w = {}
    if kind == "comb":
        for p in ins:
            if p != rel:
                w[p] = [(0, lv(info.get(p, 0)))]
        a, b = (0, V) if in_dir == "rise" else (V, 0)
        # pre-pulse (a->b->a) settles every internal node before the measured edge at 25 ns
        w[rel] = [(0, a)] + _ramp(2.0, a, b, 0.15) + _ramp(12.0, b, a, 0.15) + _ramp(25.0, a, b, slew)
        return w, 25.0
    if kind == "latch_d":
        w["CLK"] = [(0, V)]
        a, b = (0, V) if in_dir == "rise" else (V, 0)
        w["D"] = [(0, a)] + _ramp(2.0, a, b, 0.15) + _ramp(12.0, b, a, 0.15) + _ramp(25.0, a, b, slew)
        return w, 25.0
    if kind == "clk_q":
        d = info["d"]
        fast = 0.15
        w["D"] = [(0, lv(not d))] + _ramp(20.0, lv(not d), lv(d), fast)
        if "R" in ins:
            w["R"] = [(0, V)]
            w["S"] = [(0, V)]
        if info["latch"]:       # transparent, close, change D, open (measured)
            w["CLK"] = [(0, V)] + _ramp(10.0, V, 0, fast) + _ramp(30.0, 0, V, slew)
        elif info["neg"]:
            w["CLK"] = [(0, V)] + _ramp(5.0, V, 0, fast) + _ramp(15.0, 0, V, fast) + _ramp(30.0, V, 0, slew)
        else:
            w["CLK"] = [(0, 0)] + _ramp(5.0, 0, V, fast) + _ramp(15.0, V, 0, fast) + _ramp(30.0, 0, V, slew)
        return w, 30.0
    if kind in ("clear", "preset"):
        d = 1 if kind == "clear" else 0
        w["D"] = [(0, lv(d))]
        w["CLK"] = [(0, 0)] + _ramp(5.0, 0, V, 0.15) + _ramp(15.0, V, 0, 0.15)
        w["R"] = [(0, V)] + (_ramp(30.0, V, 0, slew) if kind == "clear" else [])
        w["S"] = [(0, V)] + (_ramp(30.0, V, 0, slew) if kind == "preset" else [])
        return w, 30.0
    raise ValueError(kind)


def _netlist(cell, pins_order, ins, out, rel, kind, info, in_dir, edge, slews, loads, corner, pex_inc, model_lib,
             load_offset=0.0):
    c = CORNERS[corner]
    V = c["v"]
    L = [f"* {cell} {rel}->{out} {kind} {edge} {corner}", f".lib '{model_lib}' {c['model']}", f".temp {c['t']:g}",
         f".include '{pex_inc}'", f"VDD vdd 0 {V:g}", ".option method=gear"]
    meas = []
    tev = None
    k = 0
    for i, s in enumerate(slews):
        for j, ld in enumerate(loads):
            w, tev = _stimulus(kind, info, in_dir, rel, ins, V, s)
            for p, pts in w.items():
                L.append(_pwl(pts, f"V{p}_{k}", f"{p.lower()}_{k}"))
            conn = []
            for p in pins_order:
                if p == "VDD":
                    conn.append("vdd")
                elif p == "VSS":
                    conn.append("0")
                elif p in ins:
                    conn.append(f"{p.lower()}_{k}")
                else:
                    conn.append(f"o_{p.lower()}_{k}")
            L.append(f"X{k} {' '.join(conn)} {cell}")
            for p in pins_order:
                if p not in ins and p not in ("VDD", "VSS"):
                    cl = max(ld - load_offset, 1e-6) * 1e-12 if p == out else 1e-15
                    L.append(f"C{p}_{k} o_{p.lower()}_{k} 0 {cl:.4g}")
            td = tev - 0.01
            rn = f"{rel.lower()}_{k}"
            on = f"o_{out.lower()}_{k}"
            RD = "RISE" if in_dir == "rise" else "FALL"
            OD = "RISE" if edge == "rise" else "FALL"
            lo, hi = (0.2 * V, 0.8 * V) if edge == "rise" else (0.8 * V, 0.2 * V)
            L.append(f".meas tran d{k} TRIG v({rn}) VAL={V / 2:g} {RD}=1 TD={td:g}n TARG v({on}) VAL={V / 2:g} "
                     f"{OD}=1 TD={td:g}n")
            L.append(f".meas tran t{k} TRIG v({on}) VAL={lo:g} {OD}=1 TD={td:g}n TARG v({on}) VAL={hi:g} {OD}=1 "
                     f"TD={td:g}n")
            meas.append((k, i, j))
            k += 1
    stop = tev + 3 * max(slews) / 0.6 + 45 * max(loads) + 20
    L += [f".tran 0.02n {stop:.4g}n 0 0.2n", ".end", ""]
    return "\n".join(L), meas


def _run_point(path: Path, text: str):
    path.write_text(text, encoding="utf-8")
    p = run([TOOLS["ngspice"], "-b", path.name], cwd=path.parent, timeout=600)
    got = {m.group(1): float(m.group(2)) for m in
           re.finditer(r"^([dt]0)\s*=\s*([-+0-9.eE]+)", p.stdout, re.M)}
    d, t = got.get("d0"), got.get("t0")
    return (d * 1e9 if d is not None else None), (t * 1e9 if t is not None else None)


def _arc_tasks(lib, pex_dir, pex_pins, model_lib, work, corners, only=None):
    tasks = []
    for cell, lc in sorted(lib.cells.items()):
        if cell not in pex_pins or lc.is_filler:
            continue
        ins = [p for p, v in lc.pins.items() if v.direction == "input"]
        for job in _plan_arcs(cell, lc):
            out, rel, tt, sense = job["key"]
            arc = next(a for a in lc.pins[out].timing if (a.related_pin, a.timing_type or "combinational",
                                                          a.timing_sense or "") == (rel, tt, sense))
            tab = next(arc.tables[k] for k in DELAY_KEYS + TRAN_KEYS if k in arc.tables)
            slews, loads = tab.index1, tab.index2
            opin = lc.pins[out]
            offset = (opin.capacitance or 0.0) if opin.three_state else 0.0
            akey = (cell, "|".join(job["key"]), job["edge"])
            for si, (kind, info, in_dir) in enumerate(job["setups"]):
                if only is not None and only.get(akey, si) != si:
                    continue
                for corner in corners:
                    for i, sl in enumerate(slews):
                        for j, ld in enumerate(loads):
                            text, _m = _netlist(cell, pex_pins[cell], ins, out, rel, kind, info, in_dir, job["edge"],
                                                [sl], [ld], corner, (pex_dir / f"{cell}.pex.spice").resolve(),
                                                model_lib.resolve(), offset)
                            name = f"{cell}_{out}_{rel}_{tt}_{sense}_{job['edge']}_{si}_{corner}_{i}{j}.sp"
                            tasks.append((akey + (si, corner), i, j, work / name, text))
    return tasks


def _run_tasks(tasks, jobs):
    results = {}
    with ThreadPoolExecutor(max_workers=jobs) as ex:
        futs = [(ex.submit(_run_point, p, t), key, i, j) for key, i, j, p, t in tasks]
        for f, key, i, j in futs:
            d, t = f.result()
            dd, tt_ = results.setdefault(key, ([[None] * 5 for _ in range(5)], [[None] * 5 for _ in range(5)]))
            dd[i][j], tt_[i][j] = d, t
    for _key, i, j, p, _t in tasks:
        p.unlink(missing_ok=True)
    return results


def choose_states(lib, results) -> dict:
    """{(cell, arc, edge): setup index} -- the side-input state whose reference (TT 5 V 25 C) ngspice
    delay best matches the ETRI TT table (mean relative difference over the 5 x 5 table)."""
    errs = {}
    for (cell, arc, edge, si, corner), (d, _t) in results.items():
        if corner != REF:
            continue
        out, rel, tt, sense = arc.split("|")
        a = next(x for x in lib.cells[cell].pins[out].timing
                 if (x.related_pin, x.timing_type or "combinational", x.timing_sense or "") == (rel, tt, sense))
        ref = a.tables.get(f"cell_{edge}")
        if ref is None:
            e = 0.0
        else:
            vals = [abs(v - r) / r for row, rr in zip(d, ref.values) for v, r in zip(row, rr) if v and r > 0]
            e = sum(vals) / len(vals) if vals else 9e9
        errs.setdefault((cell, arc, edge), []).append((e, si))
    return {k: min(v)[1] for k, v in errs.items()}


def characterize(lib, pex_dir: Path, pex_pins: dict, model_lib: Path, work: Path, corners=None, jobs=48):
    """Reference corner for every side-input state, then every PVT point for the chosen state.
    Returns (results {(cell, arc, edge, si, corner): (delay5x5, tran5x5)}, chosen {(cell, arc, edge): si},
    number of simulated points)."""
    work.mkdir(parents=True, exist_ok=True)
    corners = list(corners or PVT)
    t1 = _arc_tasks(lib, pex_dir, pex_pins, model_lib, work, [REF])
    results = _run_tasks(t1, jobs)
    chosen = choose_states(lib, results)
    t2 = _arc_tasks(lib, pex_dir, pex_pins, model_lib, work, corners, only=chosen)
    results.update(_run_tasks(t2, jobs))
    return results, chosen, len(t1) + len(t2)


def _combine(results):
    """max over sensitizing setups -> {(cell, arc, edge, corner): (delay, tran)}"""
    out = {}
    for (cell, arc, edge, si, corner), (d, t) in results.items():
        k = (cell, arc, edge, corner)
        if k not in out:
            out[k] = (d, t)
        else:
            d0, t0 = out[k]
            out[k] = ([[_mx(a, b) for a, b in zip(r0, r1)] for r0, r1 in zip(d0, d)],
                      [[_mx(a, b) for a, b in zip(r0, r1)] for r0, r1 in zip(t0, t)])
    return out


def _mx(a, b):
    if a is None:
        return b
    if b is None:
        return a
    return max(a, b)


def ratio_tables(results, chosen=None):
    """{(cell, arc, edge, corner): (delay_xform5x5, tran_xform5x5)} for every PVT corner.
    Each entry is ("k", ratio) or ("d", delta_ns); None where a point could not be measured.
    With ``chosen`` only the matched side-input state is used (else the max over states)."""
    if chosen is not None:
        results = {k: v for k, v in results.items() if chosen.get(k[:3], k[3]) == k[3]}
    comb = _combine(results)
    rat = {}

    def xf(c, t):
        if c is None or t is None:
            return None
        if t >= SMALL_NS and c > 0:
            return ("k", c / t)
        return ("d", c - t)

    for (cell, arc, edge, corner), (d, t) in comb.items():
        if corner == REF:
            continue
        dt, tt = comb.get((cell, arc, edge, REF), (None, None))
        if dt is None:
            continue
        rd = [[xf(a, b) for a, b in zip(r1, r0)] for r1, r0 in zip(d, dt)]
        rt = [[xf(a, b) for a, b in zip(r1, r0)] for r1, r0 in zip(t, tt)]
        rat[(cell, arc, edge, corner)] = (rd, rt)
    return rat


def _kvals(tbl):
    return [[(x[1] if x and x[0] == "k" else None) for x in r] for r in tbl] if tbl else None


# ------------------------------------------------------------------ pin cap and leakage
def pin_caps_and_leakage(lib, pex_dir, pex_pins, model_lib, work, corners=None, jobs=48):
    work.mkdir(parents=True, exist_ok=True)
    corners = list(corners or CORNERS)
    tasks = []
    for cell, lc in sorted(lib.cells.items()):
        if cell not in pex_pins:
            continue
        ins = [p for p, v in lc.pins.items() if v.direction == "input"]
        for corner in corners:
            c = CORNERS[corner]
            V = c["v"]
            L = [f"* cap/leak {cell} {corner}", f".lib '{model_lib.resolve()}' {c['model']}", f".temp {c['t']:g}",
                 f".include '{(pex_dir / (cell + '.pex.spice')).resolve()}'", ".option method=gear"]
            # leakage instance: all inputs low (DFFSR: R=S=1 so it is in a normal state)
            idx = 0
            for tgt in [None] + ins:
                conn = []
                for p in pex_pins[cell]:
                    if p == "VDD":
                        conn.append(f"vdd{idx}")
                    elif p == "VSS":
                        conn.append("0")
                    elif p in ins:
                        conn.append(f"{p.lower()}_{idx}")
                    else:
                        conn.append(f"o_{p.lower()}_{idx}")
                L.append(f"VDD{idx} vdd{idx} 0 {V:g}")
                for p in ins:
                    lvl = V if (p in ("R", "S") and "R" in ins) else 0.0
                    if p == tgt:
                        L.append(f"V{p}_{idx} {p.lower()}_{idx} 0 PWL(0 {lvl:g} 5n {lvl:g} 5.5n {V - lvl:g})")
                    else:
                        L.append(f"V{p}_{idx} {p.lower()}_{idx} 0 {lvl:g}")
                L.append(f"X{idx} {' '.join(conn)} {cell}")
                for p in pex_pins[cell]:
                    if p not in ins and p not in ("VDD", "VSS"):
                        L.append(f"C{p}_{idx} o_{p.lower()}_{idx} 0 10f")
                if tgt is None:
                    L.append(f".meas tran ileak AVG i(VDD{idx}) FROM=3n TO=4.5n")
                else:
                    L.append(f".meas tran q_{tgt.lower()} INTEG i(V{tgt}_{idx}) FROM=4.9n TO=15n")
                idx += 1
            L += [".tran 0.02n 15n 0 0.1n", ".end", ""]
            tasks.append(((cell, corner), work / f"cap_{cell}_{corner}.sp", "\n".join(L), V))
    res = {}

    def one(path, text, V):
        path.write_text(text, encoding="utf-8")
        p = run([TOOLS["ngspice"], "-b", path.name], cwd=path.parent, timeout=600)
        got = {m.group(1): float(m.group(2)) for m in re.finditer(r"^(\w+)\s*=\s*([-+0-9.eE]+)", p.stdout, re.M)}
        caps = {k[2:].upper(): abs(v) / V * 1e12 for k, v in got.items() if k.startswith("q_")}
        return {"cap_pf": caps, "leak_w": abs(got.get("ileak", 0.0)) * V}

    with ThreadPoolExecutor(max_workers=jobs) as ex:
        futs = {ex.submit(one, p, t, V): key for key, p, t, V in tasks}
        for f, key in futs.items():
            res[key] = f.result()
    return res


# ------------------------------------------------------------------ Liberty rewrite
_NUM = re.compile(r"-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?")


def _fmt(x):
    return f"{x:.4g}"


def _scale_values(block_lines, ratio, scalar):
    """ratio: 5x5 of ("k", r) / ("d", delta) / None, or None. scalar: fallback factor."""
    text = "\n".join(block_lines)
    rows = re.findall(r'"([^"]*)"', text)
    new_rows = []
    for i, r in enumerate(rows):
        vals = [float(x) for x in _NUM.findall(r)]
        out = []
        for j, v in enumerate(vals):
            x = ratio[i][j] if (ratio is not None and i < len(ratio) and j < len(ratio[i])) else None
            if x is None:
                nv = v * scalar
            elif x[0] == "k":
                nv = v * x[1]
            else:
                nv = max(v + x[1], 0.2 * v * scalar if v > 0 else v + x[1])
            out.append(_fmt(nv))
        new_rows.append('"' + ", ".join(out) + '"')
    indent = re.match(r"\s*", block_lines[0]).group(0)
    if len(new_rows) == 1:
        return [f"{indent}values({new_rows[0]});"]
    pad = indent + " " * len("values(")
    lines = [f"{indent}values({new_rows[0]},\\"]
    for r in new_rows[1:-1]:
        lines.append(f"{pad}{r},\\")
    lines.append(f"{pad}{new_rows[-1]});")
    return lines


def _mean(tbls):
    vals = [v for t in tbls if t for r in t for v in r if v is not None and math.isfinite(v)]
    return sum(vals) / len(vals) if vals else None


def _values_lines(indent, rows):
    rs = ['"' + ", ".join(_fmt(v) for v in r) + '"' for r in rows]
    pad = indent + " " * len("values(")
    if len(rs) == 1:
        return [f"{indent}values({rs[0]});"]
    return [f"{indent}values({rs[0]},\\"] + [f"{pad}{r},\\" for r in rs[1:-1]] + [f"{pad}{rs[-1]});"]


def write_corner_lib(src: Path, dst: Path, corner: str, lib, rat, capleak, lib_name_suffix: str,
                     xform: "dict | None" = None, added: "dict | None" = None) -> dict:
    """``added``: {(cell, pin, related, ttype, "fall_constraint", corner): 5x5} absolute tables inserted
    after the rise_constraint of setup/hold arcs that have no fall_constraint in the ETRI TT."""
    xform = xform or {}
    added = added or {}
    rc_start = None
    c = CORNERS[corner]
    V, T = c["v"], c["t"]
    lines = src.read_text(encoding="utf-8").splitlines()
    # per-cell fallback ratios
    cell_delay, cell_tran, cell_clkq = {}, {}, {}
    for (cell, arc, edge, cn), (rd, rt) in rat.items():
        if cn != corner:
            continue
        cell_delay.setdefault(cell, []).append(_kvals(rd))
        cell_tran.setdefault(cell, []).append(_kvals(rt))
        if any(s in arc for s in ("rising_edge", "falling_edge", "|clear|", "|preset|")):
            cell_clkq.setdefault(cell, []).append(_kvals(rd))
    lib_d = _mean([t for v in cell_delay.values() for t in v])
    lib_t = _mean([t for v in cell_tran.values() for t in v])
    stats = {"tables_simulated": 0, "tables_constraint_measured": 0, "tables_cell_factor": 0,
             "tables_power_v2": 0, "constraints_scaled": 0, "fall_constraint_added": 0}
    out = []
    stack = []          # group names
    cell = pin = None
    tinfo = {}
    i = 0
    vfac = (V / 5.0) ** 2
    while i < len(lines):
        line = lines[i]
        s = line.strip()
        m = re.match(r"(\w+)\s*\(([^)]*)\)\s*\{", s)
        if m:
            g, arg = m.group(1), m.group(2).strip().strip('"')
            stack.append(g)
            if g == "cell":
                cell = arg
            elif g == "pin":
                pin = arg
            elif g == "timing":
                # look ahead for attributes of this timing group
                tinfo = {"related_pin": None, "timing_type": "combinational", "timing_sense": ""}
                depth, k = 0, i
                while k < len(lines):
                    t = lines[k]
                    depth += t.count("{") - t.count("}")
                    a = re.match(r'\s*(related_pin|timing_type|timing_sense)\s*:\s*"?([^";]+)"?\s*;', t)
                    if a and depth == 1:
                        tinfo[a.group(1)] = a.group(2).strip()
                    if depth == 0 and k > i:
                        break
                    k += 1
            if g == "rise_constraint" and "timing" in stack and \
                    (cell, pin, tinfo["related_pin"], tinfo["timing_type"], "fall_constraint", corner) in added:
                rc_start = len(out)
            out.append(_patch_attr(line, corner, V, T, lib_name_suffix))
            i += 1
            continue
        if s.startswith("}"):
            if stack:
                g = stack.pop()
                if g == "pin":
                    pin = None
                elif g == "cell":
                    cell = None
            out.append(line)
            if rc_start is not None and g == "rise_constraint":
                rows = added[(cell, pin, tinfo["related_pin"], tinfo["timing_type"], "fall_constraint", corner)]
                blk = out[rc_start:]
                new = [blk[0].replace("rise_constraint", "fall_constraint")]
                k = 1
                while k < len(blk) and not blk[k].strip().startswith("values("):
                    new.append(blk[k])
                    k += 1
                indent = re.match(r"\s*", blk[k]).group(0) if k < len(blk) else "  "
                new += _values_lines(indent, rows)
                new.append(blk[-1])
                out.extend(new)
                stats["fall_constraint_added"] += 1
                rc_start = None
            i += 1
            continue
        if s.startswith("values(") and stack:
            blk = [line]
            while not lines[i].rstrip().endswith(");"):
                i += 1
                blk.append(lines[i])
            grp = stack[-1]
            ratio, scalar = None, 1.0
            xk = (cell, pin, tinfo.get("related_pin"), tinfo.get("timing_type"), grp, corner)
            if "timing" in stack and xk in xform:
                ratio = xform[xk]
                scalar = _mean([_kvals(ratio)]) or 1.0
                stats["tables_constraint_measured"] += 1
            elif grp in DELAY_KEYS + TRAN_KEYS and "timing" in stack:
                edge = "rise" if "rise" in grp else "fall"
                key = (cell, "|".join([pin, tinfo["related_pin"], tinfo["timing_type"], tinfo["timing_sense"]]),
                       edge, corner)
                r = rat.get(key)
                if r is not None:
                    ratio = r[0] if grp in DELAY_KEYS else r[1]
                    scalar = _mean([_kvals(ratio)]) or 1.0
                    stats["tables_simulated"] += 1
                else:
                    base = cell_delay if grp in DELAY_KEYS else cell_tran
                    scalar = _mean(base.get(cell, [])) or (lib_d if grp in DELAY_KEYS else lib_t) or 1.0
                    stats["tables_cell_factor"] += 1
            elif grp in ("rise_constraint", "fall_constraint"):
                scalar = _mean(cell_clkq.get(cell, [])) or _mean(cell_delay.get(cell, [])) or lib_d or 1.0
                stats["constraints_scaled"] += 1
            elif grp in ("rise_power", "fall_power"):
                scalar = vfac
                stats["tables_power_v2"] += 1
            out.extend(_scale_values(blk, ratio, scalar))
            i += 1
            continue
        # scalar attributes
        if cell and capleak:
            cl, ct = capleak.get((cell, corner)), capleak.get((cell, REF))
            if pin and cl and ct and pin in cl["cap_pf"] and ct["cap_pf"].get(pin):
                k = cl["cap_pf"][pin] / ct["cap_pf"][pin]
                m2 = re.match(r"(\s*(?:capacitance|rise_capacitance|fall_capacitance)\s*:\s*)([-0-9.eE+]+)(\s*;.*)",
                              line)
                if m2:
                    line = f"{m2.group(1)}{_fmt(float(m2.group(2)) * k)}{m2.group(3)}"
                m3 = re.match(r"(\s*(?:rise|fall)_capacitance_range\()([^)]*)(\).*)", line)
                if m3:
                    vals = [_fmt(float(x) * k) for x in m3.group(2).split(",")]
                    line = f"{m3.group(1)}{', '.join(vals)}{m3.group(3)}"
        out.append(_patch_attr(line, corner, V, T, lib_name_suffix))
        i += 1
    header = (f"/* {dst.name}: {c['model']} MOS corner, {V:g} V, {T:g} C, derived by ADLab from the ETRI TT\n"
              f"   Liberty (TT, 5.0 V, 25 C) with ngspice k-factor tables on the ETRI PEX netlists and ETRI corner models\n"
              f"   ({CORNERS[corner]['model']} section of 05cmos_mosfet_corner.lib); timing checks and three-state arcs\n"
              f"   {'measured in ngspice (setup/hold/recovery/removal)' if xform else 'scaled by cell factors'}. Leakage kept at TT values.\n"
              "   Not an ETRI deliverable;\n"
              "   see the package README for the method and its limits. */\n")
    dst.write_text(header + "\n".join(out) + "\n", encoding="utf-8")
    return stats


def _patch_attr(line, corner, V, T, suffix):
    s = line
    s = re.sub(r"^(\s*library\()([^)]*?)_tt(\))", rf"\g<1>\g<2>_{suffix}\g<3>", s)
    s = re.sub(r"^(\s*nom_voltage\s*:\s*)[-0-9.]+", rf"\g<1>{V:g}", s)
    s = re.sub(r"^(\s*nom_temperature\s*:\s*)[-0-9.]+", rf"\g<1>{T:g}", s)
    s = re.sub(r"^(\s*voltage\s*:\s*)[-0-9.]+", rf"\g<1>{V:g}", s)
    s = re.sub(r"^(\s*temperature\s*:\s*)[-0-9.]+", rf"\g<1>{T:g}", s)
    s = re.sub(r"^(\s*operating_conditions\()typical(\))", rf"\g<1>{suffix}\g<2>", s)
    s = re.sub(r"^(\s*default_operating_conditions\s*:\s*)typical", rf"\g<1>{suffix}", s)
    s = re.sub(r"^(\s*voltage_map\(VDD,\s*)[-0-9.]+", rf"\g<1>{V:g}", s)
    s = re.sub(r"^(\s*(?:voh|vomax)\s*:\s*)[-0-9.]+", rf"\g<1>{V:g}", s)
    return s


def save_raw(path: Path, results, capleak):
    data = {"arcs": {"|".join(map(str, k)): v for k, v in results.items()},
            "capleak": {"|".join(k): v for k, v in capleak.items()}}
    path.write_text(json.dumps(data), encoding="utf-8")


def xyce_crosscheck(rat, ref_dir: Path, parse_liberty, idx1=(), idx2=(), corners=None) -> dict:
    """Compare ngspice delay k-factors with ADLab's Xyce PVT bundle (same ETRI PEX and corner models, other
    simulator): k_xyce = xyce_corner / xyce_tt(5 V 27 C) at the Xyce grid points that are also ETRI points."""
    corners = list(corners or PVT)
    if ref_dir is None or not (Path(ref_dir) / f"{XYCE_REF}.lib").exists():
        return {"available": False}
    xt = parse_liberty(Path(ref_dir) / f"{XYCE_REF}.lib")
    out = {"available": True, "corners": {}}
    allerr = []
    for corner in corners:
        xc = parse_liberty(Path(ref_dir) / f"{xyce_name(corner)}.lib")
        errs = []
        for cell, xcell in xt.cells.items():
            for opin, pin in xcell.pins.items():
                for a in pin.timing:
                    ttype = a.timing_type or "combinational"
                    if ttype.startswith(CHECK_TYPES):
                        continue
                    key = "|".join([opin, a.related_pin, ttype, a.timing_sense or ""])
                    xb = next((b for b in xc.cells[cell].pins[opin].timing if b.related_pin == a.related_pin
                               and (b.timing_type or "combinational") == ttype
                               and (b.timing_sense or "") == (a.timing_sense or "")), None)
                    for kind in DELAY_KEYS:
                        mine = rat.get((cell, key, "rise" if "rise" in kind else "fall", corner))
                        if mine is None or xb is None or kind not in a.tables or kind not in xb.tables:
                            continue
                        ta, tb = a.tables[kind], xb.tables[kind]
                        for si, s in enumerate(ta.index1):
                            for li, ld in enumerate(ta.index2):
                                i = next((n for n, v in enumerate(idx1) if abs(v - s) < 1e-6), None)
                                j = next((n for n, v in enumerate(idx2) if abs(v - ld) < 1e-6), None)
                                if i is None or j is None:
                                    continue
                                x = mine[0][i][j]
                                if x is None or x[0] != "k" or ta.values[si][li] <= 0:
                                    continue
                                errs.append(x[1] / (tb.values[si][li] / ta.values[si][li]) - 1)
        if errs:
            ae = sorted(abs(e) for e in errs)
            out["corners"][corner] = {"points": len(errs), "mean_abs_pct": 100 * sum(ae) / len(ae),
                                      "p95_abs_pct": 100 * ae[int(0.95 * (len(ae) - 1))], "max_abs_pct": 100 * ae[-1],
                                      "mean_signed_pct": 100 * sum(errs) / len(errs)}
            allerr += errs
    if allerr:
        ae = sorted(abs(e) for e in allerr)
        out["all"] = {"points": len(ae), "mean_abs_pct": 100 * sum(ae) / len(ae),
                      "p95_abs_pct": 100 * ae[int(0.95 * (len(ae) - 1))], "max_abs_pct": 100 * ae[-1]}
    return out
