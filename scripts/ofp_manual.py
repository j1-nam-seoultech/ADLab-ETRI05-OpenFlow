"""User manual: a 4-bit counter walked through Yosys, OpenSTA, ngspice, magic, netgen and KLayout.

write_example()  puts examples/counter4/ into the package (sources, step scripts, run.sh),
run_example()    runs run.sh inside the package exactly as a user would and parses every result,
figures()        draws the waveform / layout figures from those results,
build_manual()   fills the English, Korean and French templates (src/manual/<lang>.md) with the results,
                 checks that all three carry the same command blocks, and renders the PDFs.
Templates hold no process numbers; every number comes from this run.
"""
from __future__ import annotations

import json
import os
import re
import shutil
from pathlib import Path

from ofp_common import PROJECT, TOOLS, run

EX = "counter4"
LANGS = ("en", "ko", "fr")
TEMPLATES = PROJECT / "src" / "manual"

# ------------------------------------------------------------------ example sources
FILES = {
    "counter4.v": """// 4-bit counter with enable, asynchronous active-low reset and carry output
module counter4 (input clk, input rst_n, input en, output reg [3:0] q, output carry);
  always @(posedge clk or negedge rst_n)
    if (!rst_n) q <= 4'd0;
    else if (en) q <= q + 4'd1;
  assign carry = en & (q == 4'd15);
endmodule
""",
    "tb_counter4.v": """// Synthesizable stimulus for Yosys "sim": enable is low for one cycle (cycle 6)
module tb_counter4 (input clk, input rst_n, output [3:0] q, output carry, output en);
  reg [4:0] t;
  always @(posedge clk or negedge rst_n)
    if (!rst_n) t <= 5'd0; else t <= t + 5'd1;
  assign en = (t != 5'd6);
  counter4 dut (.clk(clk), .rst_n(rst_n), .en(en), .q(q), .carry(carry));
endmodule
""",
    "counter4.sdc": """# 20 ns clock (50 MHz) for the 4-bit counter
create_clock -name clk -period 20 [get_ports clk]
set_input_delay  2 -clock clk [get_ports {rst_n en}]
set_output_delay 2 -clock clk [get_ports {q[*] carry}]
set_input_transition 0.5 [all_inputs]
set_load 0.05 [all_outputs]
""",
    "synth.tcl": """# Yosys: map counter4 onto the ETRI 12T cells (LIB = Liberty file)
yosys -import
set LIB $::env(LIB)
read_verilog counter4.v
synth -top counter4 -flatten
dfflibmap -liberty $LIB
abc -liberty $LIB -D 20000
opt_clean
hilomap -hicell TIEHIX1 Y -locell TIELOX1 Y
setundef -zero
opt_clean
stat -liberty $LIB
write_verilog -noattr -noexpr counter4.yosys.v
""",
    "gate_sim.ys": """# Yosys: simulate the synthesized gate netlist; cell behaviour comes from the Liberty functions
read_liberty -ignore_miss_func ../../lib/NSPL_0p5um_Digital_CMOS_2P3M_5V_V1p1_12T_std_tt.lib
read_verilog counter4.yosys.v tb_counter4.v
hierarchy -top tb_counter4
proc
flatten
sim -clock clk -resetn rst_n -n 24 -vcd gate.vcd
""",
    "sta.tcl": """# OpenSTA: gate netlist from Yosys, one Liberty corner (LIB)
read_liberty $::env(LIB)
read_verilog counter4.yosys.v
link_design counter4
read_sdc counter4.sdc
report_checks -path_delay max -fields {slew cap input_pins} -digits 3
report_checks -path_delay min -digits 3
puts "worst setup slack [format %.3f [worst_slack -max]]"
puts "worst hold slack [format %.3f [worst_slack -min]]"
# flip-flop to flip-flop paths only (the checks above include the reset recovery/removal checks)
foreach {kind dly} {setup max hold min} {
  set p [find_timing_paths -from [all_registers -clock_pins] -to [all_registers -data_pins] -path_delay $dly]
  puts "reg-to-reg $kind slack [format %.3f [get_property [lindex $p 0] slack]]"
}
""",
    "inv_delay.sp": """* INVX1 (ETRI PEX netlist) delay at {SLEW} ns input slew and {LOAD} pF load, TT 5 V 25 C
.lib '../../spice/models/05cmos_mosfet_corner.lib' TT
.include '../../spice/pex/INVX1.pex.spice'
.temp 25
VDD vdd 0 5
* {SLEW} ns 20-80 % slew = {RAMP} ns 0-100 % ramp
VIN a 0 PULSE(0 5 2n {RAMP}n {RAMP}n 10n 24n)
* PEX pin order: A VDD VSS Y
X1 a vdd 0 y INVX1
CL y 0 {LOAD}p
.tran 0.005n 26n
.meas tran tphl TRIG v(a) VAL=2.5 RISE=1 TARG v(y) VAL=2.5 FALL=1
.meas tran tplh TRIG v(a) VAL=2.5 FALL=1 TARG v(y) VAL=2.5 RISE=1
.control
run
wrdata inv_delay.dat v(a) v(y)
.endc
.end
""",
    "magic_nand2.tcl": """# magic (batch): DRC and extraction of NAND2X1 with the package technology
load NAND2X1
select top cell
drc check
drc catchup
puts "DRC errors: [drc listall count total]"
extract all
ext2spice lvs
ext2spice -o NAND2X1.spice
quit -noprompt
""",
    "vcd_compare.py": '''#!/usr/bin/env python3
"""Compare two VCD files (top-level signals) at every clock rising edge.  Standard library only.
usage: python3 vcd_compare.py rtl.vcd gate.vcd [signals...]"""
import sys


def read_vcd(path):
    ids, vals, t, out, depth = {}, {}, 0, [], 0
    for line in open(path, encoding="utf-8"):
        tok = line.split()
        if not tok:
            continue
        if tok[0] == "$scope":
            depth += 1
        elif tok[0] == "$upscope":
            depth -= 1
        elif tok[0] == "$var" and depth == 1:
            ids[tok[3]] = tok[4]
        elif tok[0].startswith("#"):
            out.append((t, dict(vals)))
            t = int(tok[0][1:])
        elif tok[0][0] == "b" and len(tok) == 2 and tok[1] in ids:
            vals[ids[tok[1]]] = tok[0][1:]
        elif tok[0][0] in "01xz" and tok[0][1:] in ids:
            vals[ids[tok[0][1:]]] = tok[0][0]
    out.append((t, dict(vals)))
    return out


def edges(trace):
    prev, res = "0", []
    for t, v in trace:
        c = v.get("clk", "0")
        if prev == "0" and c == "1":
            res.append((t, v))
        prev = c
    return res


if __name__ == "__main__":
    a, b = read_vcd(sys.argv[1]), read_vcd(sys.argv[2])
    sigs = sys.argv[3:] or ["q", "carry"]
    ea, eb = edges(a), edges(b)
    bad = [(t, s, x.get(s), y.get(s)) for (t, x), (_, y) in zip(ea, eb) for s in sigs if x.get(s) != y.get(s)]
    same = not bad and len(ea) == len(eb)
    print(f"compared {len(ea)} clock edges, signals {', '.join(sigs)}: " + ("identical" if same else f"{len(bad)} differences"))
    for t, s, x, y in bad[:10]:
        print(f"  t={t} {s}: {x} vs {y}")
    sys.exit(0 if same else 1)
''',
    "klayout_view.py": '''#!/usr/bin/env python3
"""Render PNG views with the KLayout Python module (pip install klayout):
   NAND2X1 from the package GDS, and the placed-and-routed example from DEF + LEF (+ GDS macros)."""
import glob
import os
import klayout.db as db
import klayout.lay as lay


def save(view, out, w, h):
    view.max_hier()
    view.zoom_fit()
    view.set_config("background-color", "#ffffff")
    view.set_config("grid-visible", "false")
    view.save_image(out, w, h)
    print("wrote", out)


pkg = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
gds = glob.glob(os.path.join(pkg, "gds", "*.gds"))[0]
v = lay.LayoutView()
v.load_layout(gds, True)
v.active_cellview().cell = v.active_cellview().layout().cell("NAND2X1")
save(v, "nand2x1.png", 600, 800)

defs = glob.glob(os.path.join(pkg, "def", "*.def"))
if defs:
    opt = db.LoadLayoutOptions()
    cfg = opt.lefdef_config
    cfg.lef_files = sorted(glob.glob(os.path.join(pkg, "lef", "*.lef")))
    cfg.macro_layout_files = [gds]
    cfg.read_lef_with_def = False
    opt.lefdef_config = cfg
    v2 = lay.LayoutView()
    v2.load_layout(defs[0], opt, True)
    save(v2, "def_example.png", 900, 760)
''',
}

RUN_SH = """#!/bin/bash
# Manual walk-through: every step of the user manual, in order.
# Tools are taken from PATH, or from YOSYS / STA / NGSPICE / MAGIC / NETGEN / PYTHON.
set -e
cd "$(dirname "$0")"
YOSYS=${YOSYS:-yosys}; STA=${STA:-sta}; NGSPICE=${NGSPICE:-ngspice}
MAGIC=${MAGIC:-magic}; NETGEN=${NETGEN:-netgen}; PYTHON=${PYTHON:-python3}
L=../../lib/NSPL_0p5um_Digital_CMOS_2P3M_5V_V1p1_12T_std
echo "== 1 RTL simulation (Yosys sim)"
$YOSYS -q -p "read_verilog counter4.v tb_counter4.v; prep -top tb_counter4; sim -clock clk -resetn rst_n -n 24 -vcd rtl.vcd"
echo "== 2 synthesis (Yosys)"
LIB=${L}_tt.lib $YOSYS -c synth.tcl > synth.log
grep -E "^ +[0-9]+ +[0-9.]+ +[A-Z0-9]+X[0-9]$|Chip area" synth.log
echo "== 3 gate-level simulation (Yosys sim)"
$YOSYS -q -s gate_sim.ys
$PYTHON vcd_compare.py rtl.vcd gate.vcd q carry
echo "== 4 static timing (OpenSTA) at TT, SS, FF"
for c in tt ss_4p50v_85c ff_5p50v_m40c; do
  LIB=${L}_$c.lib $STA -no_splash -exit sta.tcl > sta_$c.rpt
  echo "$c $(grep -E '^(worst|reg-to-reg)' sta_$c.rpt | tr '\\n' ' ')"
done
echo "== 5 cell simulation (ngspice)"
$NGSPICE -b inv_delay.sp > inv_delay.log 2>&1
grep -E "^tp(hl|lh)" inv_delay.log | sort -u
echo "== 6 layout DRC and extraction (magic)"
$MAGIC -dnull -noconsole -rcfile ../../magic/etri05.magicrc magic_nand2.tcl > magic.log 2>&1
grep "DRC errors" magic.log
echo "== 7 LVS (netgen)"
$NETGEN -batch lvs "NAND2X1.spice NAND2X1" "../../spice/etri05_12t.spice NAND2X1" ../../netgen/etri05_setup.tcl lvs.out > netgen.log 2>&1
grep "Circuits match" lvs.out | tail -1
echo "== 8 layout views (KLayout Python module)"
$PYTHON klayout_view.py || echo "KLayout Python module not found: pip install klayout"
"""


def inv_point(lib) -> tuple:
    """(input slew ns, load pF) for the INVX1 check: the middle point of its Liberty delay table."""
    t = lib.cells["INVX1"].pins["Y"].timing[0].tables["cell_rise"]
    return t.index1[len(t.index1) // 2], t.index2[len(t.index2) // 2]


def write_example(pkg: Path, lib) -> Path:
    ex = pkg / "examples" / EX
    if ex.exists():
        shutil.rmtree(ex)
    ex.mkdir(parents=True)
    slew, load = inv_point(lib)
    for name, text in FILES.items():
        if name == "inv_delay.sp":
            text = (text.replace("{SLEW}", f"{slew:g}").replace("{LOAD}", f"{load:g}")
                    .replace("{RAMP}", f"{slew / 0.6:.5g}"))
        (ex / name).write_text(text, encoding="utf-8")
    (ex / "run.sh").write_text(RUN_SH, encoding="utf-8")
    (ex / "run.sh").chmod(0o755)
    return ex


# ------------------------------------------------------------------ run and parse
def run_example(ex: Path, python: str) -> dict:
    env = dict(os.environ, YOSYS=TOOLS["yosys"], STA=TOOLS["sta"], NGSPICE=TOOLS["ngspice"], MAGIC=TOOLS["magic"],
               NETGEN=TOOLS["netgen"], PYTHON=python)
    tcl = os.environ.get("OFP_TCL_LIB")
    if tcl:
        env["LD_LIBRARY_PATH"] = tcl + (":" + env["LD_LIBRARY_PATH"] if env.get("LD_LIBRARY_PATH") else "")
    p = run(["bash", "run.sh"], cwd=ex, env=env, timeout=900, log=ex / "run.log")
    out = p.stdout
    r = {"returncode": p.returncode, "log": out}
    syn = (ex / "synth.log").read_text(encoding="utf-8", errors="replace") if (ex / "synth.log").exists() else ""
    r["cells"] = [(c, int(n), float(a)) for n, a, c in re.findall(r"^\s+(\d+)\s+([0-9.]+)\s+([A-Z0-9]+X\d)\s*$", syn, re.M)]
    m = re.search(r"Chip area for module .*?:\s*([0-9.]+)", syn)
    r["area_um2"] = float(m.group(1)) if m else None
    m = re.search(r"compared (\d+) clock edges.*?: (\w+)", out)
    r["vcd"] = {"edges": int(m.group(1)), "result": m.group(2)} if m else None
    r["sta"] = {}
    for c in ("tt", "ss_4p50v_85c", "ff_5p50v_m40c"):
        f = ex / f"sta_{c}.rpt"
        if f.exists():
            t = f.read_text(encoding="utf-8", errors="replace")
            s = re.search(r"worst setup slack (-?[0-9.]+)", t)
            h = re.search(r"worst hold slack (-?[0-9.]+)", t)
            mn = t[t.find("Path Type: min"):]
            kind = re.search(r"library (hold|removal) time", mn)
            sp = re.search(r"Startpoint: (\S+)", t)
            rs = re.search(r"reg-to-reg setup slack (-?[0-9.]+)", t)
            rh = re.search(r"reg-to-reg hold slack (-?[0-9.]+)", t)
            r["sta"][c] = {"setup": float(s.group(1)) if s else None, "hold": float(h.group(1)) if h else None,
                           "r2r_setup": float(rs.group(1)) if rs else None, "r2r_hold": float(rh.group(1)) if rh else None,
                           "min_check": kind.group(1) if kind else None,
                           "setup_start": sp.group(1) if sp else None}
    m1 = re.search(r"^tphl\s*=\s*([-+0-9.eE]+)", out, re.M)
    m2 = re.search(r"^tplh\s*=\s*([-+0-9.eE]+)", out, re.M)
    r["inv"] = {"tphl_ns": float(m1.group(1)) * 1e9 if m1 else None, "tplh_ns": float(m2.group(1)) * 1e9 if m2 else None}
    m = re.search(r"DRC errors: (\d+)", out)
    r["drc"] = int(m.group(1)) if m else None
    r["lvs"] = "match" if "Circuits match uniquely" in out else "MISMATCH"
    r["images"] = sorted(p.name for p in ex.glob("*.png"))
    return r


def liberty_inv(lib) -> dict:
    tab = lib.cells["INVX1"].pins["Y"].timing[0].tables
    slew, load = inv_point(lib)
    pt = {"input_net_transition": slew, "total_output_net_capacitance": load}
    return {"cell_fall": tab["cell_fall"].at(**pt), "cell_rise": tab["cell_rise"].at(**pt)}


# ------------------------------------------------------------------ figures (PIL only)
def _font(size):
    from PIL import ImageFont
    for f in ("/usr/share/fonts/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"):
        if Path(f).exists():
            return ImageFont.truetype(f, size)
    return ImageFont.load_default()


def waveform_png(vcd: Path, out: Path, signals=("clk", "rst_n", "en", "q", "carry"), t_end=None):
    """Digital waveform of the top-level signals of a VCD file."""
    from PIL import Image, ImageDraw
    import importlib.util
    import sys
    spec = importlib.util.spec_from_file_location("vcdc", vcd.parent / "vcd_compare.py")
    mod = importlib.util.module_from_spec(spec)
    keep, sys.dont_write_bytecode = sys.dont_write_bytecode, True   # no __pycache__ in the example folder
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.dont_write_bytecode = keep
    trace = mod.read_vcd(str(vcd))
    t_end = t_end or trace[-1][0]
    W, H, left, row = 1400, 70 + 70 * len(signals), 150, 70
    img = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(img)
    f, fs = _font(22), _font(18)
    x = lambda t: left + (W - left - 30) * t / t_end  # noqa: E731
    for k in range(0, int(t_end) + 1, 10):
        d.line([(x(k), 20), (x(k), H - 40)], fill="#e3e8ef")
    for i, s in enumerate(signals):
        y0 = 40 + i * row
        d.text((15, y0 + 12), s, fill="#1d2733", font=f)
        pts = []
        for t, v in trace:
            val = v.get(s, "x")
            if t <= t_end and (not pts or pts[-1][1] != val):
                pts.append((t, val))
        for (t, v), (t2, _v2) in zip(pts, pts[1:] + [(t_end, None)]):
            if len(v) == 1:
                yv = y0 + (8 if v == "1" else 40)
                d.line([(x(t), yv), (x(t2), yv)], fill="#1f5fa8", width=3)
                if (t2, _v2) != (t_end, None) and _v2 is not None and _v2 != v:
                    d.line([(x(t2), y0 + 8), (x(t2), y0 + 40)], fill="#1f5fa8", width=3)
            else:
                d.polygon([(x(t) + 3, y0 + 24), (x(t) + 8, y0 + 8), (x(t2) - 8, y0 + 8), (x(t2) - 3, y0 + 24),
                           (x(t2) - 8, y0 + 40), (x(t) + 8, y0 + 40)], outline="#1f5fa8")
                txt = str(int(v, 2)) if set(v) <= {"0", "1"} else v
                room = x(t2) - x(t) - 14
                for fnt in (fs, _font(14), _font(11)):
                    if d.textlength(txt, font=fnt) <= room:
                        d.text(((x(t) + x(t2)) / 2, y0 + 24), txt, fill="#1d2733", font=fnt, anchor="mm")
                        break
    d.text((left, H - 34), f"simulation time 0 … {int(t_end)} (one clock period = 10)", fill="#5a6676", font=fs)
    img.save(out)


def spice_png(dat: Path, out: Path):
    """v(a), v(y) of inv_delay.dat (ngspice wrdata: t, v(a), t, v(y))."""
    from PIL import Image, ImageDraw
    rows = [list(map(float, ln.split())) for ln in dat.read_text().splitlines() if ln.strip()]
    W, H, l, b, top = 1200, 520, 90, 70, 30
    img = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(img)
    f = _font(18)
    tmax = rows[-1][0] * 1e9
    X = lambda t: l + (W - l - 30) * t / tmax  # noqa: E731
    Y = lambda v: top + (H - top - b) * (1 - v / 5.0)  # noqa: E731
    for v in (0, 2.5, 5):
        d.line([(l, Y(v)), (W - 30, Y(v))], fill="#e3e8ef")
        d.text((20, Y(v) - 10), f"{v:g} V", fill="#5a6676", font=f)
    for t in range(0, int(tmax) + 1, 2):
        d.text((X(t) - 8, H - b + 10), str(t), fill="#5a6676", font=f)
    for col, color, name in ((1, "#9aa7b8", "A (input)"), (3, "#1f5fa8", "Y (output)")):
        pts = [(X(r[0] * 1e9), Y(r[col])) for r in rows]
        d.line(pts, fill=color, width=3)
        d.text((W - 190, 40 + (0 if col == 1 else 26)), name, fill=color, font=f)
    d.text((l, H - 34), "time (ns)", fill="#5a6676", font=f)
    img.save(out)


def figures(ex: Path, fig_dir: Path) -> list:
    fig_dir.mkdir(parents=True, exist_ok=True)
    made = []
    if (ex / "rtl.vcd").exists():
        waveform_png(ex / "rtl.vcd", fig_dir / "rtl_waveform.png", t_end=200)
        made.append("rtl_waveform.png")
    if (ex / "inv_delay.dat").exists():
        spice_png(ex / "inv_delay.dat", fig_dir / "inv_delay.png")
        made.append("inv_delay.png")
    for name in ("nand2x1.png", "def_example.png"):
        if (ex / name).exists():
            shutil.copy2(ex / name, fig_dir / name)
            made.append(name)
    return made


def save_results(r: dict, path: Path):
    path.write_text(json.dumps({k: v for k, v in r.items() if k != "log"}, indent=1), encoding="utf-8")


# ------------------------------------------------------------------ fill templates
def tool_versions(python: str) -> dict:
    def ver(cmd, pat):
        try:
            m = re.search(pat, run(cmd, timeout=60).stdout)
            return m.group(1) if m else "?"
        except Exception:  # noqa: BLE001
            return "?"
    return {"v_yosys": "Yosys " + ver([TOOLS["yosys"], "-V"], r"Yosys (\S+)"),
            "v_sta": "OpenSTA " + ver([TOOLS["sta"], "-version"], r"([0-9][0-9.]+\S*)"),
            "v_ngspice": "ngspice " + ver([TOOLS["ngspice"], "-v"], r"ngspice-([0-9]+\S*)"),
            "v_magic": "magic " + ver([TOOLS["magic"], "--version"], r"([0-9][0-9.]+)"),
            "v_openroad": "OpenROAD build " + ver([TOOLS["openroad"], "-version"], r"\b([0-9a-f]{9})[0-9a-f]*\b"),
            "v_klayout": "KLayout " + ver([python, "-c", "import klayout.db as d; print(d.__version__)"],
                                          r"([0-9][0-9.]+)")}


def _pct(a, b):
    return f"{100 * (a - b) / b:+.1f} %".replace("-", "−")


def values(r: dict, lib, ex: Path, pkg_label: str, date: str, versions: dict, pkg_dir_name: str = "") -> dict:
    from ofp_common import cell_sort_key
    li = liberty_inv(lib)
    slew, load = inv_point(lib)
    v = {"pkg": pkg_label, "date": date, **versions, "inv_slew": f"{slew:g}", "inv_load": f"{load:g}",
         "pkgdir": pkg_dir_name,
         "ncells": str(sum(n for _c, n, _a in r["cells"])), "area": f"{r['area_um2']:.1f}",
         "vcd_edges": str(r["vcd"]["edges"]), "vcd_result": f"`{r['vcd']['result']}`",
         "min_check": next(iter(r["sta"].values()))["min_check"] or "hold",
         "tphl": f"{r['inv']['tphl_ns']:.3f}", "tplh": f"{r['inv']['tplh_ns']:.3f}",
         "lib_fall": f"{li['cell_fall']:.3f}", "lib_rise": f"{li['cell_rise']:.3f}",
         "d_fall": _pct(r["inv"]["tphl_ns"], li["cell_fall"]), "d_rise": _pct(r["inv"]["tplh_ns"], li["cell_rise"]),
         "drc": str(r["drc"]), "lvs_text": "`Final result: Circuits match uniquely.`" if r["lvs"] == "match"
         else "`MISMATCH`"}
    v["rows:cells"] = "\n".join(f"| {c} | {n} | {a:.1f} |" for c, n, a in r["cells"])
    names = {"tt": "TT 5.0 V 25 °C (ETRI)", "ss_4p50v_85c": "SS 4.5 V 85 °C", "ff_5p50v_m40c": "FF 5.5 V −40 °C"}
    v["rows:sta"] = "\n".join(f"| {names[c]} | {s['setup']:.3f} | {s['hold']:.3f} | {s['r2r_setup']:.3f} | "
                              f"{s['r2r_hold']:.3f} |" for c, s in r["sta"].items())
    rows = []
    for c in sorted(lib.cells, key=cell_sort_key):
        lc = lib.cells[c]
        outs = [f"{p} = {pt.function}" for p, pt in lc.pins.items() if pt.direction == "output" and pt.function]
        if lc.seq:
            outs = [f"{p} = {pt.function}" for p, pt in lc.pins.items() if pt.direction == "output"]
        func = "; ".join(outs).replace("|", "+") or "—"      # Liberty OR '|' would split the table cell
        rows.append(f"| {c} | {func} | {lc.area:.1f} |")
    v["rows:celllist"] = "\n".join(rows)
    for name in FILES:
        v[f"file:{name}"] = (ex / name).read_text(encoding="utf-8").rstrip("\n")
    return v


def fill(template: str, vals: dict) -> str:
    def sub(m):
        k = m.group(1)
        if k not in vals:
            raise KeyError(f"manual template placeholder {{{{{k}}}}} has no value")
        return vals[k]
    return re.sub(r"\{\{([^{}]+)\}\}", sub, template)


def code_blocks(md: str) -> list:
    return re.findall(r"```[a-z]*\n(.*?)```", md, re.S)


# ------------------------------------------------------------------ PDF
def _fonts(lang: str):
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    dv = Path("/usr/share/fonts/dejavu")
    reg = [("MDV", dv / "DejaVuSans.ttf"), ("MDVB", dv / "DejaVuSans-Bold.ttf"), ("MDVM", dv / "DejaVuSansMono.ttf")]
    if lang == "ko":
        nan = Path("/usr/share/fonts/nhn-nanum")
        if not (nan / "NanumGothic.ttf").exists():
            return None
        reg = [("MKO", nan / "NanumGothic.ttf"), ("MKOB", nan / "NanumGothicBold.ttf"), reg[2]]
    for name, path in reg:
        if name not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont(name, str(path)))
    return (reg[0][0], reg[1][0], "MDVM")


_FALLBACK: dict = {}


def _has(font: str, ch: str) -> bool:
    from reportlab.pdfbase import pdfmetrics
    try:
        return ord(ch) in pdfmetrics.getFont(font).face.charToGlyph
    except Exception:  # noqa: BLE001 - built-in fonts
        return ord(ch) < 256


def _width(text: str) -> int:
    """Display width in mono cells: East Asian wide characters take two."""
    import unicodedata
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in text)


def _runs(text: str, base: str) -> str:
    """Escape text; wrap characters the base font lacks in a fallback font that has them."""
    from xml.sax.saxutils import escape
    out, cur, buf = [], None, []

    def flush():
        if buf:
            t = escape("".join(buf))
            out.append(t if cur is None else f'<font name="{cur}">{t}</font>')
            buf.clear()
    for ch in text:
        f = None
        if not _has(base, ch):
            f = next((c for c in _FALLBACK.get(base, []) if _has(c, ch)), None)
        if f != cur:
            flush()
            cur = f
        buf.append(ch)
    flush()
    return "".join(out)


def _inline(text: str, mono: str, base: str) -> str:
    out = []
    for p in re.split(r"(`[^`]+`)", text):
        if p.startswith("`") and p.endswith("`") and len(p) > 1:
            out.append(f'<font name="{mono}">{_runs(p[1:-1], mono)}</font>')
        else:
            bits = re.split(r"(\*\*.+?\*\*)", p)
            for b in bits:
                if b.startswith("**") and b.endswith("**") and len(b) > 4:
                    out.append(f"<b>{_runs(b[2:-2], base)}</b>")
                else:
                    out.append(_runs(b, base))
    return "".join(out)


def render_pdf(md: str, base: Path, out: Path, lang: str, title_note: str) -> bool:
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_LEFT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import (Image, KeepTogether, PageBreak, Paragraph, Preformatted, SimpleDocTemplate,
                                    XPreformatted,
                                    Spacer, Table, TableStyle)
    import ofp_datasheet as ds
    fonts = _fonts(lang)
    if fonts is None:
        return False
    F, FB, FM = fonts
    _FALLBACK.clear()
    _FALLBACK.update({"MKO": ["MDV"], "MKOB": ["MDVB", "MDV"], "MDVM": (["MKO"] if lang == "ko" else []) + ["MDV"],
                      "MDV": [], "MDVB": []})
    if lang == "ko":
        _fonts("en")
    ink, accent, light, rule = (colors.HexColor(c) for c in ("#1d2733", "#1f5fa8", "#eef3f9", "#c4cfdc"))
    wrap = "CJK" if lang == "ko" else "LTR"
    st = {
        "title": ParagraphStyle("t", fontName=FB, fontSize=20, leading=26, textColor=ink, spaceAfter=6),
        "h1": ParagraphStyle("h1", fontName=FB, fontSize=13.5, leading=18, textColor=accent, spaceBefore=10, spaceAfter=4),
        "h2": ParagraphStyle("h2", fontName=FB, fontSize=11, leading=15, textColor=ink, spaceBefore=6, spaceAfter=3),
        "p": ParagraphStyle("p", fontName=F, fontSize=9.4, leading=13.6, textColor=ink, spaceAfter=4, alignment=TA_LEFT,
                            wordWrap=wrap),
        "li": ParagraphStyle("li", fontName=F, fontSize=9.4, leading=13.4, textColor=ink, leftIndent=12, bulletIndent=3,
                             wordWrap=wrap),
        "code": ParagraphStyle("c", fontName=FM, fontSize=7.4, leading=9.4, textColor=ink, backColor=light,
                               borderPadding=(4, 4, 4, 4), leftIndent=4, rightIndent=4, spaceBefore=3, spaceAfter=7),
        "cell": ParagraphStyle("cl", fontName=F, fontSize=8.2, leading=10.6, textColor=ink, wordWrap=wrap),
        "cellb": ParagraphStyle("cb", fontName=FB, fontSize=8.2, leading=10.6, textColor=colors.white, wordWrap=wrap),
        "cap": ParagraphStyle("cap", fontName=F, fontSize=8.2, leading=11, textColor=colors.HexColor("#5a6676"),
                              spaceAfter=8, wordWrap=wrap),
    }
    flow = []
    lines = md.splitlines()
    i = 0
    para = []
    item = []

    def flush():
        if para:
            flow.append(Paragraph(_inline(" ".join(para), FM, F), st["p"]))
            para.clear()
        if item:
            flow.append(Paragraph(_inline(" ".join(item), FM, F), st["li"], bulletText="•"))
            item.clear()

    width = A4[0] - 40 * mm
    while i < len(lines):
        ln = lines[i]
        if ln.startswith("```"):
            flush()
            j = i + 1
            while not lines[j].startswith("```"):
                j += 1
            code = "\n".join(lines[i + 1:j])
            if all(_has(FM, ch) for ch in code if ch not in "\n"):
                flow.append(Preformatted(code, st["code"], maxLineLength=104, newLineChars="  "))
            else:              # characters the mono font lacks (Korean notes): wrap by hand, fall back per run
                wrapped = []
                for cl in code.split("\n"):
                    while _width(cl) > 104:
                        k, w = 0, 0
                        while k < len(cl) and w + _width(cl[k]) <= 104:
                            w += _width(cl[k])
                            k += 1
                        wrapped.append(cl[:k])
                        cl = "  " + cl[k:]
                    wrapped.append(cl)
                flow.append(XPreformatted("\n".join(_runs(x, FM) for x in wrapped), st["code"]))
            i = j + 1
            continue
        if ln.startswith("# "):
            flush()
            if ds.LOGO_WIDE.exists():
                flow.append(Image(str(ds.LOGO_WIDE), width=80 * mm, height=80 * mm * 198 / 640, hAlign="LEFT"))
                flow.append(Spacer(1, 6 * mm))
            flow.append(Paragraph(_inline(ln[2:], FM, FB), st["title"]))
            a = ds.AUTHOR
            flow.append(Paragraph(f"{title_note}<br/><b>{a['name']}</b>, {a['affiliation']} — ADLab<br/>"
                                  f"{a['website']} · {a['youtube']}", st["cap"]))
        elif ln.startswith("## "):
            flush()
            flow.append(Paragraph(_inline(ln[3:], FM, FB), st["h1"]))
        elif ln.startswith("### "):
            flush()
            flow.append(Paragraph(_inline(ln[4:], FM, FB), st["h2"]))
        elif ln.startswith("|"):
            flush()
            rows = []
            while i < len(lines) and lines[i].startswith("|"):
                cells = [c.strip() for c in lines[i].strip().strip("|").split("|")]
                if not all(re.fullmatch(r":?-+:?", c) for c in cells):
                    rows.append(cells)
                i += 1
            data = [[Paragraph(_inline(c, FM, FB if r == 0 else F), st["cellb" if r == 0 else "cell"]) for c in row]
                    for r, row in enumerate(rows)]
            ncol = max(len(rw) for rw in rows)
            def tlen(txt):
                txt = re.sub(r"[`*]", "", txt)
                return sum(1.7 if ord(ch) > 0x1100 else 1 for ch in txt)
            need = [max(10, max(min(tlen(rw[k]) if k < len(rw) else 0, 60) for rw in rows)) + 3 for k in range(ncol)]
            per = 5.3
            cw = [width * n / sum(need) for n in need] if sum(need) * per > width else [n * per for n in need]
            t = Table(data, repeatRows=1, hAlign="LEFT", colWidths=cw)
            t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), accent), ("GRID", (0, 0), (-1, -1), 0.4, rule),
                                   ("VALIGN", (0, 0), (-1, -1), "TOP"),
                                   ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, light]),
                                   ("LEFTPADDING", (0, 0), (-1, -1), 4), ("RIGHTPADDING", (0, 0), (-1, -1), 4)]))
            flow.append(t)
            flow.append(Spacer(1, 3 * mm))
            continue
        elif ln.startswith("!["):
            flush()
            m = re.match(r"!\[(.*?)\]\((.*?)\)", ln)
            img = base / m.group(2)
            if img.exists():
                from PIL import Image as PI
                w, h = PI.open(img).size
                iw = min(width, 160 * mm)
                ih = iw * h / w
                if ih > 120 * mm:
                    ih, iw = 120 * mm, 120 * mm * w / h
                flow.append(KeepTogether([Image(str(img), width=iw, height=ih),
                                          Paragraph(_inline(m.group(1), FM, F), st["cap"])]))
        elif ln.startswith("- "):
            flush()
            item.append(ln[2:].strip())
        elif ln.startswith("  ") and item:
            item.append(ln.strip())
        elif not ln.strip():
            flush()
        else:
            para.append(ln.strip())
        i += 1
    flush()

    def deco(canv, doc):
        canv.saveState()
        canv.setStrokeColor(rule)
        canv.line(20 * mm, 14 * mm, A4[0] - 20 * mm, 14 * mm)
        if ds.LOGO_MARK.exists():
            canv.drawImage(str(ds.LOGO_MARK), 20 * mm, 5.5 * mm, 7 * mm, 7 * mm, mask="auto")
        canv.setFont(F, 7.2)
        canv.setFillColor(colors.HexColor("#5a6676"))
        canv.drawString(29 * mm, 9.6 * mm, f"ADLab · {ds.AUTHOR['name']} · {ds.AUTHOR['affiliation']}")
        canv.drawString(29 * mm, 6.4 * mm, f"{ds.AUTHOR['website']} · {ds.AUTHOR['youtube']}")
        canv.drawRightString(A4[0] - 20 * mm, 8 * mm, str(doc.page))
        canv.restoreState()

    doc = SimpleDocTemplate(str(out), pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm, topMargin=16 * mm,
                            bottomMargin=20 * mm, title=lines[0][2:] if lines else "", author=f"{ds.AUTHOR['name']} (ADLab)")
    doc.build(flow, onFirstPage=deco, onLaterPages=deco)
    return True


def build_manual(pkg: Path, vals: dict, figs: list, results: dict) -> dict:
    """Fill the en / ko / fr templates with `vals`, write Markdown and PDF to doc/manual, check that the three
    languages carry identical code blocks."""
    out = pkg / "doc" / "manual"
    out.mkdir(parents=True, exist_ok=True)
    notes = {"en": "User guide", "ko": "사용 안내서", "fr": "Guide d'utilisation"}
    res = {"figures": figs, "languages": {}}
    blocks = {}
    for lang in LANGS:
        t = TEMPLATES / f"{lang}.md"
        if not t.exists():
            continue
        md = fill(t.read_text(encoding="utf-8"), vals)
        (out / f"user_guide_{lang}.md").write_text(md, encoding="utf-8")
        blocks[lang] = code_blocks(md)
        ok = render_pdf(md, out, out / f"user_guide_{lang}.pdf", lang, notes[lang])
        res["languages"][lang] = {"md": f"user_guide_{lang}.md", "pdf": f"user_guide_{lang}.pdf" if ok else None,
                                  "code_blocks": len(blocks[lang])}
    ref = blocks.get("en")
    res["code_blocks_identical"] = all(b == ref for b in blocks.values()) if ref is not None else None
    (out / "walkthrough_results.json").write_text(json.dumps({k: v for k, v in results.items() if k != "log"},
                                                             indent=1), encoding="utf-8")
    (out / "guide_values.json").write_text(json.dumps(vals, indent=1, ensure_ascii=False), encoding="utf-8")
    return res


# ------------------------------------------------------------------ public edition (no ETRI-derived content)
PUBLIC_NOTE = {
    "en": "**Public edition.** Numbers, tables and result excerpts that come from the ETRI PDK are left out "
          "(shown as …). Build the package on your licensed ETRI PDK to get the full guide in `doc/manual/`. "
          "All source files of the example are printed in full; Appendix C says where to download them.",
    "ko": "**공개판입니다.** ETRI PDK에서 나온 수치, 표, 결과 발췌는 넣지 않았습니다(…로 표시). 사용 계약을 맺은 "
          "ETRI PDK로 패키지를 빌드하면 `doc/manual/`에 전체판이 만들어집니다. 예제 소스 파일은 모두 그대로 실려 있고, "
          "내려받는 곳은 부록 C에 있습니다.",
    "fr": "**Édition publique.** Les chiffres, tableaux et extraits de résultats issus du PDK ETRI sont omis "
          "(notés …). Construisez le paquet sur votre PDK ETRI sous licence pour obtenir le guide complet dans "
          "`doc/manual/`. Tous les fichiers sources de l'exemple sont reproduits en entier ; l'annexe C indique où les "
          "télécharger.",
}
PUBLIC_ROW = {"en": "filled in when you build the package", "ko": "패키지를 빌드하면 채워집니다",
              "fr": "rempli lors de la construction du paquet"}
PUBLIC_OUT = {"en": "(result excerpt: in the full guide built from your ETRI PDK)",
              "ko": "(결과 발췌: ETRI PDK로 빌드한 전체판에 있습니다)",
              "fr": "(extrait de résultat : dans le guide complet construit avec votre PDK ETRI)"}
PUBLIC_FIGURES = {"rtl_waveform.png", "cell_annotated.png", "delay_corners.png", "inv_delay.png", "mult8_layout.png",
                  "mult8_zoom.png", "gui_magic.png", "gui_klayout.png"}   # all figures (user decision 2026-12-02)
ROW_COLS = {"rows:cells": 3, "rows:sta_pre": 5, "rows:sta_post": 6, "rows:celllist": 3}
KEEP = {"pkg", "date", "pkgdir", "clock_ns", "clock_mhz", "vcd_edges", "vcd_result"}


def public_values(vals: dict, lang: str) -> dict:
    pv = {}
    for k, v in vals.items():
        if k in KEEP or k.startswith("v_") or (k.startswith("file:") and k != "file:inv_delay.sp"):
            pv[k] = v
        elif k.startswith("rows:"):
            n = ROW_COLS.get(k, 3)
            pv[k] = "| " + " | ".join([f"({PUBLIC_ROW[lang]})"] + ["…"] * (n - 1)) + " |"
        elif k.startswith("out:"):
            pv[k] = PUBLIC_OUT[lang]
        elif k == "file:inv_delay.sp":
            pv[k] = re.sub(r"\b\d+\.\d+(n|p)?\b", "…", v)
        else:
            pv[k] = "…"
    return pv


def build_public_manual(manual_dir: Path, out: Path, bad_text=()) -> dict:
    """PDFs for public release from the full guide's values: ETRI-derived numbers, tables, excerpts and
    left out (figures are kept); each PDF's text is scanned for `bad_text` patterns."""
    from pypdf import PdfReader
    vals = json.loads((manual_dir / "guide_values.json").read_text(encoding="utf-8"))
    out.mkdir(parents=True, exist_ok=True)
    fig = out / "figures"
    fig.mkdir(exist_ok=True)
    for f in PUBLIC_FIGURES:
        if (manual_dir / "figures" / f).exists():
            shutil.copy2(manual_dir / "figures" / f, fig / f)
    notes = {"en": "User guide (public edition)", "ko": "사용 안내서 (공개판)", "fr": "Guide d'utilisation (édition publique)"}
    res = {}
    for lang in LANGS:
        md = fill((TEMPLATES / f"{lang}.md").read_text(encoding="utf-8"), public_values(vals, lang))
        lines = md.splitlines()
        lines = [ln for ln in lines if not (ln.startswith("![") and not any(f in ln for f in PUBLIC_FIGURES))]
        lines[3:3] = ["", PUBLIC_NOTE[lang]]
        md = "\n".join(lines) + "\n"
        pdf = out / f"ADLab_ETRI05_OpenFlow_user_guide_{lang}_public.pdf"
        render_pdf(md, out, pdf, lang, notes[lang])
        text = "\n".join(pg.extract_text() or "" for pg in PdfReader(str(pdf)).pages)
        hits = [pat for pat in bad_text if re.search(pat, text, re.M)]
        res[lang] = {"pdf": pdf.name, "leak_hits": hits}
    return res, vals
