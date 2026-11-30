"""ngspice views of the ETRI 12T cells and a functional check of every cell in ngspice.

The ETRI model cards use HSPICE ACM=2 with a HDIF parameter: HSPICE derives the
source/drain junction area and perimeter from W when a netlist gives none.
ngspice's BSIM3 has no ACM, so the ngspice netlists here carry the same values
explicitly: AS = AD = 2*HDIF*W, PS = PD = 4*HDIF + 2*W (per finger).
The supplied Calibre xRC PEX netlists already carry the junction capacitance
as lumped node capacitors, so they are copied without AD/AS (no double count).
"""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

from ofp_common import SRC, TOOLS, eval_lib, parse_cdl, run, si, vectors

HDIF_UM = {"nmos4": None, "pmos4": None}   # read from the model card by read_hdif()


def read_hdif(model_lib: Path) -> dict:
    """HDIF of nmos4/pmos4 from the ETRI corner model file (um)."""
    text = model_lib.read_text(encoding="utf-8", errors="replace")
    for name in ("nmos4", "pmos4"):
        m = re.search(rf"\.MODEL\s+{name}\s.*?HDIF\s*=\s*([-+0-9.eE]+)", text, re.S | re.I)
        if not m:
            raise SystemExit(f"HDIF of {name} not found in {model_lib}")
        HDIF_UM[name] = float(m.group(1)) * 1e6
    return dict(HDIF_UM)
VDD = 5.0
STEP_NS = 20.0
EDGE_NS = 0.3
LOAD_F = "10f"


def junction(w_um: float, model: str) -> str:
    h = HDIF_UM[model.lower()]
    a = 2 * h * w_um
    p = 4 * h + 2 * w_um
    return f"AD={a:.4g}p AS={a:.4g}p PD={p:.4g}u PS={p:.4g}u"


def write_schematic_spice(out: Path, fill_cells) -> dict:
    cells = parse_cdl(SRC["cdl"])
    lines = ["* ETRI NSPL 0.5um 12T standard cells - ngspice netlist",
             "* Derived from " + SRC["cdl"].name,
             "* Junction geometry added per HSPICE ACM=2 (HDIF from the model card): AS=AD=2*HDIF*W, PS=PD=4*HDIF+2*W.",
             "* Models: .lib 'models/05cmos_mosfet_corner.lib' TT|SS|FF|SF|FS", ""]
    for name, c in cells.items():
        lines.append(f".SUBCKT {name} {' '.join(c['pins'])}")
        for (dn, d, g, s, b, model, w, l, m) in c["devices"]:
            lines.append(f"{dn} {d} {g} {s} {b} {model} W={w:g}u L={l:g}u M={m} {junction(w, model)}")
        lines.append(f".ENDS {name}\n")
    for name in fill_cells:
        if name not in cells:
            lines.append(f".SUBCKT {name} VDD VSS\n* filler: no devices\n.ENDS {name}\n")
            cells[name] = {"pins": ["VDD", "VSS"], "devices": []}
    out.write_text("\n".join(lines), encoding="utf-8")
    cdl = SRC["cdl"].read_text(encoding="utf-8", errors="replace")
    extra = "".join(f"\n.SUBCKT {n} VDD VSS\n*.PININFO VDD:B VSS:B\n.ENDS\n" for n in fill_cells
                    if not re.search(rf"^\.SUBCKT\s+{n}\b", cdl, re.M | re.I))
    (out.parent / out.name.replace(".spice", ".cdl")).write_text(cdl.rstrip() + "\n" + extra, encoding="utf-8")
    return cells





def write_pex_spice(out_dir: Path) -> dict:
    """Copy the supplied PEX netlists (junction C already lumped by xRC). Returns {cell: pin order}."""
    out_dir.mkdir(parents=True, exist_ok=True)
    pins = {}
    for src in sorted(SRC["pex_dir"].glob("*.pex.netlist")):
        cell = src.name.split(".")[0]
        text = src.read_text(encoding="utf-8", errors="replace").splitlines()
        res = [f"* ngspice copy of {src.name} (ETRI supplied Calibre xRC PEX, unchanged devices;",
               "* junction capacitance is already included as lumped node capacitors)"]
        for line in text:
            mm = re.match(rf"^\.subckt\s+{cell}\s+(.*)$", line, re.I)
            if mm:
                pins[cell] = mm.group(1).split()
            res.append(line)
        (out_dir / f"{cell}.pex.spice").write_text("\n".join(res) + "\n", encoding="utf-8")
    return pins


def copy_models(out_dir: Path):
    out_dir.mkdir(parents=True, exist_ok=True)
    for key in ("model_corner", "model_full"):
        shutil.copy2(SRC[key], out_dir / SRC[key].name)


# ------------------------------------------------------------------ functional checks
def _steps_for(cell, lib_cell):
    """Return (inputs, outputs, steps) where steps = [(inputs dict, expected dict)].
    Expected value 'Z' = high impedance."""
    pins = lib_cell.pins
    ins = [p for p, v in pins.items() if v.direction == "input"]
    outs = [p for p, v in pins.items() if v.direction == "output"]
    seq = lib_cell.seq
    steps = []
    if seq is None:
        for vec in vectors(ins):
            exp = {}
            for o in outs:
                p = pins[o]
                if p.three_state and eval_lib(p.three_state, vec):
                    exp[o] = "Z"
                else:
                    exp[o] = eval_lib(p.function, vec)
            steps.append((vec, exp))
        if not ins:
            steps.append(({}, {o: eval_lib(pins[o].function, {}) for o in outs}))
        return ins, outs, steps
    q = outs[0]
    if seq.kind == "latch":
        seqs = [(1, 1, 1), (1, 0, 0), (0, 0, 0), (1, 1, 1), (0, 1, 1), (0, 0, 1), (1, 0, 0), (0, 1, 0)]
        for clk, d, qv in seqs:
            steps.append(({"CLK": clk, "D": d}, {q: qv}))
        return ins, outs, steps
    pos = "!" not in (seq.clocked_on or "")
    idle, act = (0, 1) if pos else (1, 0)
    base = {}
    if "R" in ins:
        base.update(R=1, S=1)
        steps += [({"CLK": idle, "D": 1, "R": 0, "S": 1}, {q: 0}),
                  ({"CLK": idle, "D": 1, "R": 1, "S": 1}, {q: 0}),
                  ({"CLK": idle, "D": 0, "R": 1, "S": 0}, {q: 1}),
                  ({"CLK": idle, "D": 0, "R": 1, "S": 1}, {q: 1}),
                  ({"CLK": idle, "D": 1, "R": 0, "S": 0}, {q: 0}),
                  ({"CLK": idle, "D": 1, "R": 1, "S": 1}, {q: None})]
    for d in (1, 0, 1, 1, 0, 0, 1):
        steps.append(({**base, "CLK": idle, "D": d}, {q: None}))
        steps.append(({**base, "CLK": act, "D": d}, {q: d}))
    return ins, outs, steps


def _pwl(values):
    pts = [f"0 {values[0] * VDD:g}"]
    for k in range(1, len(values)):
        t = k * STEP_NS
        pts.append(f"{t:g}n {values[k - 1] * VDD:g}")
        pts.append(f"{t + EDGE_NS:g}n {values[k] * VDD:g}")
    return "PWL(" + " ".join(pts) + ")"


def build_tb(cell, lib_cell, include: str, pin_order, corner="TT", model_lib="../models/05cmos_mosfet_corner.lib"):
    ins, outs, steps = _steps_for(cell, lib_cell)
    lines = [f"* ngspice functional testbench: {cell}", f".lib '{model_lib}' {corner}", f".include '{include}'",
             f"VDD vdd 0 {VDD:g}", "VSS vss 0 0"]
    for p in ins:
        lines.append(f"V{p} in_{p} 0 {_pwl([s[0][p] for s in steps])}")
    conn = []
    for p in pin_order:
        if p == "VDD":
            conn.append("vdd")
        elif p == "VSS":
            conn.append("vss")
        elif p in ins:
            conn.append(f"in_{p}")
        else:
            conn.append(f"out_{p}")
    lines.append(f"X1 {' '.join(conn)} {cell}")
    for o in outs:
        lines.append(f"CL{o} out_{o} 0 {LOAD_F}")
        if any(s[1].get(o) == "Z" for s in steps):
            lines.append(f"RZ{o} out_{o} mid 10k")
    if any("Z" in s[1].values() for s in steps):
        lines.append(f"VMID mid 0 {VDD / 2:g}")
    meas = []
    for k, (_vec, exp) in enumerate(steps):
        t = (k + 1) * STEP_NS - 1.0
        for o, e in exp.items():
            if e is None:
                continue
            name = f"v_{o}_{k}".lower()
            meas.append((name, o, k, e))
            lines.append(f".meas tran {name} FIND v(out_{o}) AT={t:g}n")
    lines += [f".tran 0.05n {len(steps) * STEP_NS:g}n", ".end", ""]
    return "\n".join(lines), meas


def check_cell(cell, lib_cell, tb_dir: Path, include: Path, pin_order, tag: str, rel_include: str | None = None):
    text, meas = build_tb(cell, lib_cell, rel_include or str(include), pin_order)
    tb = tb_dir / f"tb_{cell}_{tag}.sp"
    tb.write_text(text, encoding="utf-8")
    proc = run([TOOLS["ngspice"], "-b", tb.name], cwd=tb_dir, timeout=300,
               log=tb_dir / "logs" / f"tb_{cell}_{tag}.log")
    got = dict(re.findall(r"^(v_\S+)\s*=\s*([-+0-9.eE]+)", proc.stdout, re.M))
    fails, worst = [], None
    for name, o, k, e in meas:
        if name not in got:
            fails.append(f"{name}: no result")
            continue
        v = float(got[name])
        if e == "Z":
            ok = abs(v - VDD / 2) < 0.5
        elif e == 1:
            ok = v > 0.9 * VDD
        else:
            ok = v < 0.1 * VDD
        if not ok:
            fails.append(f"step {k} {o}: expected {e}, got {v:.3f} V")
    return {"cell": cell, "view": tag, "checks": len(meas), "fails": fails,
            "ok": not fails and proc.returncode == 0 and len(meas) > 0, "testbench": tb.name}


def run_checks(lib, sch_spice: Path, sch_cells: dict, pex_dir: Path, pex_pins: dict, tb_dir: Path):
    tb_dir.mkdir(parents=True, exist_ok=True)
    results = []
    for cell, lc in sorted(lib.cells.items()):
        if lc.is_filler or not any(p.direction == "output" for p in lc.pins.values()):
            continue
        results.append(check_cell(cell, lc, tb_dir, sch_spice, sch_cells[cell]["pins"], "sch",
                                  rel_include="../" + sch_spice.name))
        if cell in pex_pins:
            results.append(check_cell(cell, lc, tb_dir, pex_dir / f"{cell}.pex.spice", pex_pins[cell], "pex",
                                      rel_include=f"../pex/{cell}.pex.spice"))
    (tb_dir / "ngspice_results.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
    return results


def inverter_delay(tb_dir: Path, include_rel: str, pins: str = "a y vdd 0", tag: str = "sch", *, load_pf, slew_ns):
    """INVX1 50%-50% delay in ngspice for a sanity comparison with the Liberty table."""
    tr = slew_ns / 0.6   # 20-80 % slew -> 0-100 % ramp
    text = f"""* INVX1 delay vs Liberty sanity check
.lib '../models/05cmos_mosfet_corner.lib' TT
.include '{include_rel}'
.temp 25
VDD vdd 0 5
VIN a 0 PULSE(0 5 2n {tr:g}n {tr:g}n 20n 40n)
X1 {pins} INVX1
CL y 0 {load_pf}p
.tran 0.005n 50n
.meas tran tphl TRIG v(a) VAL=2.5 RISE=1 TARG v(y) VAL=2.5 FALL=1
.meas tran tplh TRIG v(a) VAL=2.5 FALL=1 TARG v(y) VAL=2.5 RISE=1
.end
"""
    tb = tb_dir / f"tb_INVX1_delay_{tag}.sp"
    tb.write_text(text, encoding="utf-8")
    proc = run([TOOLS["ngspice"], "-b", tb.name], cwd=tb_dir, log=tb_dir / "logs" / f"tb_INVX1_delay_{tag}.log")
    got = dict(re.findall(r"^(tp\w+)\s*=\s*([-+0-9.eE]+)", proc.stdout, re.M))
    return {k: float(v) * 1e9 for k, v in got.items()}
