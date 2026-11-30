"""SS / FF Liberty corners derived from the ETRI TT Liberty with ngspice k-factor tables.

For every timing arc and every point of its 5 x 5 (input slew x load) table, the same
ETRI PEX netlist is simulated in ngspice at TT (5.0 V, 25 C) and at the target corner.
The corner value is   ETRI_TT_value x ngspice_corner / ngspice_TT   (per point), so the
ETRI calibration at TT is kept and only the PVT shift comes from the ETRI SPICE models.

Simulated directly: combinational arcs (all sensitizing side-input vectors, max taken),
clock-to-Q (rising/falling edge), latch D->Q, DFFSR clear (R->Q fall) and preset (S->Q rise),
input pin capacitance.  Leakage is kept at the TT value (ngspice device leakage of these
models is below 0.1 pA, under the simulator's gmin floor).  Derived by a scalar factor: tables that are not
simulated (tri-state enable/disable -> the cell's data-arc ratio; clear cell_rise; timing
checks -> the cell's clock-to-Q ratio), internal power -> (V/5.0)^2.
"""
from __future__ import annotations

import json
import math
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from ofp_common import TOOLS, eval_lib, run, vectors

CORNERS = {
    "tt": {"model": "TT", "v": 5.0, "t": 25.0},
    "ss": {"model": "SS", "v": 4.5, "t": 85.0},
    "ff": {"model": "FF", "v": 5.5, "t": -40.0},
}
NAME = {"ss": "ss_4p50v_85c", "ff": "ff_5p50v_m40c"}
METHOD_VERSION = "kfactor-3"   # bump when the simulated stimuli/measurements change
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


def _netlist(cell, pins_order, ins, out, rel, kind, info, in_dir, edge, slews, loads, corner, pex_inc, model_lib):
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
                    L.append(f"C{p}_{k} o_{p.lower()}_{k} 0 {ld * 1e-12 if p == out else 1e-15:.4g}")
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


def characterize(lib, pex_dir: Path, pex_pins: dict, model_lib: Path, work: Path, corners=("tt", "ss", "ff"),
                 jobs=48):
    """Return {cell: {"arcs": {arc_key|edge: {corner: (delay5x5, tran5x5)}}, ...}} ."""
    work.mkdir(parents=True, exist_ok=True)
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
            for si, (kind, info, in_dir) in enumerate(job["setups"]):
                for corner in corners:
                    for i, sl in enumerate(slews):
                        for j, ld in enumerate(loads):
                            text, _m = _netlist(cell, pex_pins[cell], ins, out, rel, kind, info, in_dir, job["edge"],
                                                [sl], [ld], corner, (pex_dir / f"{cell}.pex.spice").resolve(),
                                                model_lib.resolve())
                            name = f"{cell}_{out}_{rel}_{tt}_{sense}_{job['edge']}_{si}_{corner}_{i}{j}.sp"
                            tasks.append(((cell, "|".join(job["key"]), job["edge"], si, corner), i, j,
                                          work / name, text))
    results = {}
    with ThreadPoolExecutor(max_workers=jobs) as ex:
        futs = [(ex.submit(_run_point, p, t), key, i, j) for key, i, j, p, t in tasks]
        for f, key, i, j in futs:
            d, t = f.result()
            dd, tt_ = results.setdefault(key, ([[None] * 5 for _ in range(5)], [[None] * 5 for _ in range(5)]))
            dd[i][j], tt_[i][j] = d, t
    for _key, i, j, p, _t in tasks:
        p.unlink(missing_ok=True)
    return results, len(tasks)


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


def ratio_tables(results):
    """{(cell, arc, edge, corner): (delay_xform5x5, tran_xform5x5)} for corner != tt.
    Each entry is ("k", ratio) or ("d", delta_ns); None where a point could not be measured."""
    comb = _combine(results)
    rat = {}

    def xf(c, t):
        if c is None or t is None:
            return None
        if t >= SMALL_NS and c > 0:
            return ("k", c / t)
        return ("d", c - t)

    for (cell, arc, edge, corner), (d, t) in comb.items():
        if corner == "tt":
            continue
        dt, tt = comb.get((cell, arc, edge, "tt"), (None, None))
        if dt is None:
            continue
        rd = [[xf(a, b) for a, b in zip(r1, r0)] for r1, r0 in zip(d, dt)]
        rt = [[xf(a, b) for a, b in zip(r1, r0)] for r1, r0 in zip(t, tt)]
        rat[(cell, arc, edge, corner)] = (rd, rt)
    return rat


def _kvals(tbl):
    return [[(x[1] if x and x[0] == "k" else None) for x in r] for r in tbl] if tbl else None


# ------------------------------------------------------------------ pin cap and leakage
def pin_caps_and_leakage(lib, pex_dir, pex_pins, model_lib, work, corners=("tt", "ss", "ff"), jobs=48):
    work.mkdir(parents=True, exist_ok=True)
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


def write_corner_lib(src: Path, dst: Path, corner: str, lib, rat, capleak, lib_name_suffix: str) -> dict:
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
    stats = {"tables_simulated": 0, "tables_cell_factor": 0, "tables_power_v2": 0, "constraints_scaled": 0}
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
            i += 1
            continue
        if s.startswith("values(") and stack:
            blk = [line]
            while not lines[i].rstrip().endswith(");"):
                i += 1
                blk.append(lines[i])
            grp = stack[-1]
            ratio, scalar = None, 1.0
            if grp in DELAY_KEYS + TRAN_KEYS and "timing" in stack:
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
            cl, ct = capleak.get((cell, corner)), capleak.get((cell, "tt"))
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
    header = (f"/* {dst.name}: {corner.upper()} corner ({V:g} V, {T:g} C) derived by ADLab from the ETRI TT\n"
              f"   Liberty with ngspice k-factor tables on the ETRI PEX netlists and ETRI corner models\n"
              f"   ({CORNERS[corner]['model']} section of 05cmos_mosfet_corner.lib). Leakage kept at TT values.\n"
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


def xyce_crosscheck(rat, ref_dir: Path, parse_liberty, idx1=(), idx2=()) -> dict:
    """Compare ngspice k-factors with ADLab's earlier Xyce absolute measurements (same ETRI PEX and
    corner models, other simulator): k_xyce = xyce_corner / xyce_tt(27 C) at the table corners."""
    files = {"tt": "tt_5v_27c.lib", "ss": "ss_4.5v_85c.lib", "ff": "ff_5.5v_-40c.lib"}
    if not all((ref_dir / f).exists() for f in files.values()):
        return {"available": False}
    libs = {k: parse_liberty(ref_dir / f) for k, f in files.items()}
    errs = {"ss": [], "ff": []}
    worst = {"ss": (0,), "ff": (0,)}
    for cell, xc in libs["tt"].cells.items():
        for out, pin in xc.pins.items():
            for a in pin.timing:
                for kind in DELAY_KEYS:
                    if kind not in a.tables:
                        continue
                    edge = "rise" if "rise" in kind else "fall"
                    key = "|".join([out, a.related_pin, a.timing_type or "combinational", a.timing_sense or ""])
                    for corner in ("ss", "ff"):
                        mine = rat.get((cell, key, edge, corner))
                        xa = next((b for b in libs[corner].cells[cell].pins[out].timing
                                   if b.related_pin == a.related_pin and b.timing_sense == a.timing_sense), None)
                        if mine is None or xa is None or kind not in xa.tables:
                            continue
                        tt_t, c_t = a.tables[kind], xa.tables[kind]
                        for si, s in enumerate(tt_t.index1):
                            for li, ld in enumerate(tt_t.index2):
                                i = next((n for n, v in enumerate(idx1) if abs(v - s) < 1e-6), None)
                                j = next((n for n, v in enumerate(idx2) if abs(v - ld) < 1e-6), None)
                                if i is None or j is None:
                                    continue
                                x = mine[0][i][j]
                                if x is None or x[0] != "k":
                                    continue
                                kx = c_t.values[si][li] / tt_t.values[si][li]
                                errs[corner].append(x[1] / kx - 1)
                                worst[corner] = max(worst[corner], (abs(x[1] / kx - 1), cell, key, edge, s, ld))
    out = {"available": True}
    for c, e in errs.items():
        if e:
            ae = sorted(abs(x) for x in e)
            out[c] = {"points": len(e), "mean_abs_pct": 100 * sum(ae) / len(ae),
                      "p95_abs_pct": 100 * ae[int(0.95 * (len(ae) - 1))], "max_abs_pct": 100 * ae[-1],
                      "mean_signed_pct": 100 * sum(e) / len(e), "worst_point": list(worst[c][1:])}
    return out
