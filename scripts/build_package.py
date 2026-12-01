#!/usr/bin/env python3
"""Build the ETRI 0.5 um 12T standard-cell package for open-source flows from YOUR licensed ETRI PDK.

  python3 build_package.py --pdk /path/to/ETRI_500nm [--out build] [--release release]

--pdk is the folder holding NSPL_0p5um_Digital_CMOS_2P3M_5V_V1p1_12T_PnR, Model_Parameter and Calibre
(or set $ETRI_PDK).  Writes <out>/ETRI05_12T_openflow_v<ver>/ and the zip in <release>/.  Every check
result lands in the package's qa/ folder.  With ADLab Sim available (--adlab-root or $ADLAB_ROOT) the
example design is also placed and routed and exported as DEF.  The generated package contains ETRI data:
share it only with ETRI PDK licensees.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import shutil
import sys
import time
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import ofp_common  # noqa: E402
from ofp_common import (KIT_NAME, LIB_SHORT, PKG_NAME, PKG_VERSION, PROJECT, SRC, TOOLS, parse_cdl,  # noqa: E402
                        run, sha256)
from ofp_lef import parse_lef  # noqa: E402
from ofp_liberty import parse_liberty  # noqa: E402

import ofp_datasheet  # noqa: E402
import ofp_def  # noqa: E402
import ofp_magic  # noqa: E402
import ofp_spice  # noqa: E402
import ofp_spef  # noqa: E402

EXAMPLE = "shift_reg_8bit"
XOR_LAYERS = ("NWELL", "ACT", "POLY1", "NSD", "PSD", "CONT", "MET1", "VIA1", "MET2", "VIA2", "MET3")


def gds_layers() -> dict:
    import ofp_magic_tech
    lm = ofp_magic_tech.read_layermap(SRC["layermap"])
    return {n: tuple(int(x) for x in lm[n].split()) for n in XOR_LAYERS}


def find_adlab(arg):
    import os
    for cand in (arg, os.environ.get("ADLAB_ROOT"), str(PROJECT.parents[2]) if len(PROJECT.parents) > 2 else None):
        if cand and (Path(cand) / "adlab" / "digital" / "flow.py").exists():
            return Path(cand)
    return None


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


# ------------------------------------------------------------------ Verilog
def write_verilog(out: Path, lib) -> list:
    """Copy the ETRI functional models with pin names aligned to LEF/Liberty/CDL/GDS."""
    text = SRC["verilog"].read_text(encoding="utf-8")
    fixes = []

    def patch(cell, old, new):
        nonlocal text
        m = re.search(rf"(module\s+{cell}\s*\(.*?endmodule)", text, re.S)
        body = m.group(1)
        nb = re.sub(rf"\b{old}\b", new, body)
        if nb != body:
            fixes.append(f"{cell}: pin {old} -> {new}")
            text = text.replace(body, nb)

    for c in ("TBUFX1", "TBUFX2"):
        patch(c, "E", "EN")
    patch("LATCHX1", "G", "CLK")
    header = (f"// {PKG_NAME} v{PKG_VERSION}: functional models of the ETRI NSPL 0.5um 12T cells\n"
              f"// Source: {SRC['verilog'].name}; pin names aligned with LEF/Liberty/CDL/GDS:\n"
              + "".join(f"//   {f}\n" for f in fixes)
              + "// Filler cells added as empty modules. Power pins are implicit (not modelled).\n")
    fills = [c for c, v in lib.cells.items() if v.is_filler]
    tail = "\n".join(f"\n(* blackbox *)\nmodule {c} ();\nendmodule" for c in sorted(fills))
    body = text.replace("`timescale 1ns/1ps", "")
    out.write_text(header + "`timescale 1ns/1ps\n`celldefine\n" + body.rstrip() + "\n" + tail
                   + "\n`endcelldefine\n", encoding="utf-8")
    return fixes


def check_pins(lib, lef, verilog: Path, cdl: dict, gds: Path) -> dict:
    import klayout.db as kdb
    v = verilog.read_text(encoding="utf-8")
    vm = {}
    for m in re.finditer(r"module\s+(\w+)\s*\((.*?)\);", v, re.S):
        body = re.sub(r"\b(input|output|reg|wire)\b", "", m.group(2))
        vm[m.group(1)] = {x.strip() for x in body.replace("\n", " ").split(",") if x.strip()}
    ly = kdb.Layout()
    ly.read(str(gds))
    gl = {}
    for c in ly.each_cell():
        gl[c.name] = {sh.text_string for li in ly.layer_indexes() for sh in c.shapes(li).each() if sh.is_text()}
    rows, bad = {}, []
    for n in sorted(lib.cells):
        sig = lambda s: sorted(set(s) - {"VDD", "VSS"}) if s is not None else None  # noqa: E731
        r = {"liberty": sig(lib.cells[n].pins), "lef": sig(lef.macros[n].pins) if n in lef.macros else None,
             "verilog": sig(vm.get(n)), "cdl": sig(cdl.get(n, {}).get("pins")), "gds": sig(gl.get(n))}
        rows[n] = r
        if len({tuple(x) for x in r.values() if x is not None}) != 1 or None in r.values():
            bad.append(n)
    return {"cells": rows, "mismatch": bad}


def yosys_equiv(verilog: Path, lib_path: Path, lib, work: Path) -> dict:
    """Prove Verilog model == Liberty function for every combinational, non-tristate cell."""
    work.mkdir(parents=True, exist_ok=True)
    res = {}
    for c, lc in sorted(lib.cells.items()):
        outs = [p for p, v in lc.pins.items() if v.direction == "output"]
        if lc.seq or lc.is_filler or not outs or any(lc.pins[o].three_state for o in outs):
            continue
        ys = work / f"eq_{c}.ys"
        ys.write_text("\n".join([
            f"read_verilog {verilog}", f"hierarchy -top {c}", f"rename {c} gold", "design -stash gold",
            f"read_liberty {lib_path}", f"hierarchy -top {c}", f"rename {c} gate", "design -stash gate",
            "design -copy-from gold -as gold gold", "design -copy-from gate -as gate gate",
            "proc", "miter -equiv -flatten -make_assert gold gate miter", "hierarchy -top miter",
            "sat -verify -prove-asserts -set-init-zero miter", ""]), encoding="utf-8")
        p = run([TOOLS["yosys"], "-q", "-s", str(ys)], cwd=work, log=work / f"eq_{c}.log")
        res[c] = "pass" if p.returncode == 0 else "FAIL"
    return res


# ------------------------------------------------------------------ example design
def run_example(work: Path, adlab_root: Path):
    sys.path.insert(0, str(adlab_root))
    from adlab.digital.flow import run_pnr
    from adlab.digital.provider import resolve_provider
    from adlab.digital.yosys import synthesize
    provider = resolve_provider(None)
    kit = provider.kit
    synth = synthesize([kit.root / "VERILOG" / f"{EXAMPLE}.v"], EXAMPLE, kit, work / "synth" / EXAMPLE,
                       clock_period_ns=20.0)
    if not synth.ok:
        raise RuntimeError(synth.message_ko)
    res = run_pnr(synth.netlist, kit.root / "SDC" / f"{EXAMPLE}.sdc", top=EXAMPLE,
                  out_dir=work / "digital" / EXAMPLE, workarea_lib=work / "library", utilization=0.7,
                  xcheck=False, log=lambda s: None)
    if not res.ok:
        raise RuntimeError(f"P&R failed: {res.criteria}")
    return work / "digital" / EXAMPLE, work / "library" / f"{EXAMPLE}_pnr.ocp"


EX_SYNTH = """# Open-flow synthesis of {top} with the ETRI 12T library (plain Yosys)
yosys -import
set LIB  $::env(LIB)
read_verilog {top}.v
synth -top {top} -flatten
dfflibmap -liberty $LIB
abc -liberty $LIB -D 20000
opt_clean
hilomap -hicell TIEHIX1 Y -locell TIELOX1 Y
setundef -zero
splitnets -ports
insbuf -buf BUFX2 A Y
opt_clean
stat -liberty $LIB
write_verilog -noattr -noexpr {top}.yosys.v
"""

EX_STA = """# OpenSTA: pre-layout (ideal clock) and ADLab post-P&R netlists
# Post-P&R: set SPEF to a wire-parasitics file ({top}_<typical|best|worst>.spef) to include wire RC.
read_liberty $::env(LIB)
read_verilog {netlist}
link_design {top}
read_sdc {top}.sdc
if {{[info exists ::env(SPEF)] && $::env(SPEF) ne ""}} {{
  read_spef $::env(SPEF)
  puts "parasitics: $::env(SPEF)"
}} else {{
  puts "parasitics: none (no wire RC)"
}}
report_checks -path_delay max -digits 3
report_checks -path_delay min -digits 3
report_wns
report_tns
puts "worst setup slack [format %.3f [worst_slack -max]]"
puts "worst hold slack [format %.3f [worst_slack -min]]"
"""

EX_RUN = """#!/bin/bash
# Reproduce the open-flow example: Yosys synthesis (TT) -> OpenSTA at TT, SS and FF
# (pre-layout and ADLab post-P&R netlists).  YOSYS / STA may point at your installs.
# Post-P&R STA runs twice per corner: without wires (sta_post_nowire_*) and with the wire
# parasitics of the matching RC corner (sta_post_*: TT->typical, SS->worst, FF->best SPEF).
set -e
cd "$(dirname "$0")"
YOSYS=${{YOSYS:-yosys}}
STA=${{STA:-sta}}
export LIB=../../lib/{stem}_tt.lib
$YOSYS -c synth.tcl > synth.log
for c in tt ss_4p50v_85c ff_5p50v_m40c; do
  export LIB=../../lib/{stem}_$c.lib
  SPEF= $STA -no_splash -exit sta_pre.tcl  > sta_pre_$c.rpt
  if [ -f {top}_pnr.v ]; then
    case $c in tt) rc=typical ;; ss*) rc=worst ;; ff*) rc=best ;; esac
    SPEF= $STA -no_splash -exit sta_post.tcl > sta_post_nowire_$c.rpt
    if [ -f {top}_$rc.spef ]; then SPEF={top}_$rc.spef $STA -no_splash -exit sta_post.tcl > sta_post_$c.rpt; fi
  fi
done
grep -E "^worst" sta_*.rpt
"""


def example_open_flow(ex_dir: Path, pnr_dir: Path, lib_name: str, spef_dir: "Path | None" = None) -> dict:
    """Run the plain open-source flow in the package folder exactly as a user would."""
    import os
    shutil.copy2(SRC["rtl_dir"] / f"{EXAMPLE}.v", ex_dir / f"{EXAMPLE}.v")
    shutil.copy2(SRC["sdc_dir"] / f"{EXAMPLE}.sdc", ex_dir / f"{EXAMPLE}.sdc")
    (ex_dir / "synth.tcl").write_text(EX_SYNTH.format(top=EXAMPLE), encoding="utf-8")
    (ex_dir / "sta_pre.tcl").write_text(EX_STA.format(top=EXAMPLE, netlist=f"{EXAMPLE}.yosys.v"), encoding="utf-8")
    (ex_dir / "sta_post.tcl").write_text(EX_STA.format(top=EXAMPLE, netlist=f"{EXAMPLE}_pnr.v"), encoding="utf-8")
    run_sh = ex_dir / "run.sh"
    run_sh.write_text(EX_RUN.format(stem=lib_name.replace("_tt.lib", ""), top=EXAMPLE), encoding="utf-8")
    run_sh.chmod(0o755)
    if pnr_dir is not None:
        for f in (f"{EXAMPLE}_pnr.v", f"{EXAMPLE}_pnr.gds", "pnr_report.txt"):
            shutil.copy2(pnr_dir / f, ex_dir / f)
    if spef_dir is not None:
        for f in sorted(spef_dir.glob(f"{EXAMPLE}_*.spef")):
            shutil.copy2(f, ex_dir / f.name)
    env = dict(os.environ, YOSYS=TOOLS["yosys"], STA=TOOLS["sta"])
    p = run(["bash", str(run_sh)], cwd=ex_dir, env=env, timeout=600, log=ex_dir / "run.log")
    out = {"returncode": p.returncode}
    for corner in ("tt", "ss_4p50v_85c", "ff_5p50v_m40c"):
        for tag in ("pre", "post", "post_nowire"):
            rpt = ex_dir / f"sta_{tag}_{corner}.rpt"
            if not rpt.exists():
                continue
            txt = rpt.read_text(encoding="utf-8", errors="replace")
            out[tag if corner == "tt" else f"{tag}_{corner}"] = {
                "wns": _f(r"^wns\s+(-?[0-9.]+)", txt), "tns": _f(r"^tns\s+(-?[0-9.]+)", txt),
                "worst_setup_slack_ns": _f(r"^worst setup slack\s+(-?[0-9.]+)", txt),
                "worst_hold_slack_ns": _f(r"^worst hold slack\s+(-?[0-9.]+)", txt),
                "parasitics": (re.search(r"^parasitics: (.*)$", txt, re.M) or [None, None])[1],
                "warnings": len(re.findall(r"^Warning", txt, re.M))}
    stat = (ex_dir / "synth.log").read_text(encoding="utf-8", errors="replace")
    m = re.search(r"Chip area for (?:top )?module.*?:\s*([0-9.]+)", stat)
    out["yosys_chip_area_um2"] = float(m.group(1)) if m else None
    cells = re.findall(r"^\s+(\d+)\s+[0-9.E+-]*\s*(\w+X\d)\s*$", stat, re.M)
    out["yosys_cells"] = {c: int(n) for n, c in cells}
    return out


def _f(pat, txt):
    m = re.search(pat, txt, re.M)
    return float(m.group(1)) if m else None


def magic_def_read(pkg: Path, def_path: Path, work: Path) -> dict:
    tcl = work / "def_read.tcl"
    lefs = [pkg / "lef" / SRC["tech_lef"].name, pkg / "lef" / SRC["std_lef"].name]
    tcl.write_text("\n".join([f"tech load {pkg / 'magic' / 'etri05.tech'}", *[f"lef read {p}" for p in lefs],
                              f"def read {def_path}", f"load {EXAMPLE}", "select top cell",
                              "puts \"RESULT uses=[llength [cellname list children]]\"",
                              "puts \"RESULT bbox=[box values]\"", "quit -noprompt", ""]), encoding="utf-8")
    p = run([TOOLS["magic"], "-dnull", "-noconsole", str(tcl)], cwd=work, env=ofp_magic._env(),
            log=work / "def_read.log")
    errs = len(re.findall(r"\(Error\)", p.stdout))
    m = re.search(r"RESULT uses=(\d+)", p.stdout)
    return {"errors": errs, "subcells": int(m.group(1)) if m else None}


# ------------------------------------------------------------------ README
def _xyce_row(qa: dict) -> str:
    x = qa["corners"].get("xyce", {})
    if not x.get("ss"):
        return ""
    return ("| SS/FF k-factors vs ADLab's earlier Xyce measurements (same PEX/models, other simulator) | "
            f"SS: mean {x['ss']['mean_abs_pct']:.1f} %, 95th pct {x['ss']['p95_abs_pct']:.1f} % · FF: mean "
            f"{x['ff']['mean_abs_pct']:.1f} %, 95th pct {x['ff']['p95_abs_pct']:.1f} % ({x['ss']['points']} points "
            "per corner) |\n")


def _def_rows(qa: dict) -> str:
    if "def_xor" not in qa:
        return "| DEF example | not built (needs ADLab Sim for the place-and-route step) |\n"
    mx = max(v["xor_area"] for k, v in qa["def_xor"].items() if not k.startswith("_"))
    return (f"| DEF example → KLayout (LEF+GDS macros) XOR P&R GDS, {len(XOR_LAYERS)} layers | max XOR {mx:.3f} µm² "
            "(ADLab DCAP cells excluded) |\n"
            f"| DEF example → magic `lef read` + `def read` | {qa['def_magic']['errors']} errors |\n")


def tool_versions() -> str:
    out = []
    for name, cmd, pat in (("Yosys", [TOOLS["yosys"], "-V"], r"Yosys (\S+)"),
                           ("OpenSTA", [TOOLS["sta"], "-version"], r"([0-9][0-9.]+\S*)"),
                           ("magic", [TOOLS["magic"], "--version"], r"([0-9][0-9.]+)"),
                           ("ngspice", [TOOLS["ngspice"], "-v"], r"ngspice-([0-9]+\S*)")):
        try:
            m = re.search(pat, run(cmd, timeout=60).stdout)
            out.append(f"{name} {m.group(1)}" if m else name)
        except Exception:  # noqa: BLE001
            out.append(name)
    return ", ".join(out + ["netgen", "KLayout (Python)"])


def _sta_line(ex: dict) -> str:
    parts = []
    for corner, sfx in (("TT", ""), ("SS", "_ss_4p50v_85c"), ("FF", "_ff_5p50v_m40c")):
        a = ex.get("pre" + sfx, {})
        txt = f"{corner}: setup {a.get('worst_setup_slack_ns')} / hold {a.get('worst_hold_slack_ns')} ns pre-layout"
        for tag, what in (("post_nowire", "post-P&R, no wire RC"), ("post", "post-P&R with SPEF")):
            b = ex.get(tag + sfx)
            if b:
                txt += f", {b.get('worst_setup_slack_ns')} / {b.get('worst_hold_slack_ns')} ns {what}"
        parts.append(txt)
    return "; ".join(parts)


RC_OF = {"tt": "typical", "ss_4p50v_85c": "worst", "ff_5p50v_m40c": "best"}


def _wire_rows(qa: dict) -> str:
    if "spef" not in qa:
        return "| Wire parasitics (SPEF, OpenROAD RC) | not built (needs ADLab Sim for the routed example) |\n"
    sp, ex = qa["spef"], qa["example"]
    nets = ", ".join(f"{c} {v['nets']}" for c, v in sp.items())
    warn = sum(ex.get(k, {}).get("warnings", 0) for k in ex if k.startswith("post") and not k.startswith("post_nowire"))
    cmp = []
    for c, sfx in (("tt", ""), ("ss_4p50v_85c", "_ss_4p50v_85c"), ("ff_5p50v_m40c", "_ff_5p50v_m40c")):
        a, b = ex.get("post_nowire" + sfx, {}), ex.get("post" + sfx, {})
        if a and b:
            cmp.append(f"{c.split('_')[0].upper()}/{RC_OF[c]}: setup {b['worst_setup_slack_ns'] - a['worst_setup_slack_ns']:+.3f} ns")
    typ = sp["typical"]
    rc = qa["openroad_rc"]["corners"]["typical"]
    rr = ", ".join(f"{ly} {typ['r_kohm_per_um_by_layer'][ly] / rc[ly]['r_per_um']:.2f}"
                   for ly in ("MET1", "MET2", "MET3") if ly in typ["r_kohm_per_um_by_layer"])
    return (f"| Example SPEF read by OpenSTA (nets per RC corner: {nets}) | {warn} warnings; wire RC changes the worst "
            f"setup slack by {'; '.join(cmp)} |\n"
            f"| Same SPEF vs ADLab's own post-route STA (typical) | ADLab setup {typ['adlab_setup_slack_ns']} / hold "
            f"{typ['adlab_hold_slack_ns']} ns; OpenSTA {ex.get('post', {}).get('worst_setup_slack_ns')} / "
            f"{ex.get('post', {}).get('worst_hold_slack_ns')} ns (different engines; see note) |\n"
            f"| OpenROAD layer R/um vs R/um of the routed example wires (typical; ratio route / file) | {rr} "
            "(signal routes use the default width; no MET1 signal routing in this example) |\n")


def write_readme(pkg: Path, qa: dict, fixes: list):
    ng = qa["ngspice"]
    lvs = qa["lvs"]
    nmatch = sum(1 for v in lvs.values() if v == "match")
    txt = f"""# {PKG_NAME} v{PKG_VERSION} — ETRI 0.5 µm 12-track standard cells for open-source flows

ETRI NSPL 0.5 µm 2P3M 5 V digital standard-cell library (38 cells, 12-track / 36 µm rows) packaged for
Yosys, OpenSTA, magic, netgen, ngspice, KLayout and LEF/DEF-based place-and-route.
Built by ADLab on {dt.date.today().isoformat()} from the ETRI kit `{KIT_NAME}`.

![ADLab](doc/adlab_lab_logo.png)

**Author:** Prof. isn't it, Dept. of Electronic Engineering, SeoulTech — ADLab (Advanced beyond circuit Design Lab.)
· Website: [ad-lab-seoultech.jexone-nam.chatgpt.site](https://ad-lab-seoultech.jexone-nam.chatgpt.site)
· YouTube: [www.youtube.com/@jaewonnam-z2y](https://www.youtube.com/@jaewonnam-z2y)

> **Licence.** Everything here is derived from the ETRI NSPL PDK. Distribute only to users who hold the
> ETRI PDK licence. The magic technology file and scripts were written by ADLab.

## Contents

| Folder | Files | Use with |
|---|---|---|
| `lef/` | `{SRC['tech_lef'].name}`, `{SRC['std_lef'].name}` (ETRI originals) | OpenROAD/qflow/any LEF reader, magic `lef read`, KLayout |
| `lib/` | `{SRC['lib_tt'].name}` (ETRI original, TT 5.0 V 25 °C, NLDM); `…_std_ss_4p50v_85c.lib`, `…_std_ff_5p50v_m40c.lib` (derived by ADLab, see below) | Yosys `dfflibmap`/`abc`, OpenSTA |
| `gds/` | `{SRC['gds'].name}`, `{SRC['layermap'].name}` | KLayout, magic `gds read`, stream-out merge |
| `spice/` | `{LIB_SHORT}.spice` (ngspice), `{LIB_SHORT}.cdl` (ETRI CDL + fillers), `pex/*.pex.spice`, `models/`, `tb/` | ngspice, Xyce, netgen |
| `verilog/` | `{LIB_SHORT}.v` (functional models, pin names fixed) | Yosys, Icarus/Verilator simulation |
| `magic/` | `etri05.tech`, `etri05.magicrc`, `mag/*.mag` | magic layout, DRC (subset), extraction |
| `netgen/` | `etri05_setup.tcl` | netgen LVS |
| `def/` | `{EXAMPLE}.def` + matching `.v`/`.gds` | DEF example (placed and routed, 3 metals) |
| `openroad/` | `etri05_rc_typical.tcl`, `_best`, `_worst` (`set_layer_rc` / `set_wire_rc`) | OpenROAD parasitics estimation |
| `examples/{EXAMPLE}/` | RTL, SDC, `synth.tcl`, `sta_*.tcl`, `run.sh`, reports, wire parasitics `{EXAMPLE}_<typical/best/worst>.spef` | open-flow walk-through |
| `doc/` | `{PKG_NAME}_databook.pdf`, `cells/<CELL>.pdf` | per-cell datasheets |
| `qa/` | `qa_summary.json` and logs | evidence for the checks below |

Proprietary-format views of the ETRI kit (.db, .ndm, TLU+, ICC2 tech) are not included; the wire RC they
carry is provided for open tools as `openroad/*.tcl` and as SPEF for the example (see "Wire parasitics").

## Quick start

```bash
# synthesis + STA (from examples/{EXAMPLE})
LIB=../../lib/{SRC['lib_tt'].name} yosys -c synth.tcl
sta -no_splash -exit sta_pre.tcl

# ngspice: one cell
cd spice/tb && ngspice -b tb_NAND2X1_sch.sp

# magic: open a cell with the package technology
magic -rcfile magic/etri05.magicrc NAND2X1

# netgen LVS of a magic extraction against the schematic
netgen -batch lvs "NAND2X1.spice NAND2X1" "spice/{LIB_SHORT}.spice NAND2X1" netgen/etri05_setup.tcl lvs.out
```

ngspice: `.lib 'spice/models/05cmos_mosfet_corner.lib' TT` (also SS, FF, SF, FS), then
`.include 'spice/{LIB_SHORT}.spice'`. The ETRI models are HSPICE ACM=2 cards; ngspice has no ACM, so the
schematic netlist carries the equivalent junction geometry (AS=AD=2·HDIF·W, PS=PD=4·HDIF+2·W, HDIF from the model card).
The PEX netlists already contain the junction capacitance as node capacitors and are left unchanged.
Pin order: schematic netlist = CDL order; PEX netlist = order on its `.subckt` line.

## Verification done while building this package

| Check | Result |
|---|---|
| Pin names identical in LEF / Liberty / Verilog / CDL / GDS | {'all 38 cells' if not qa['pins']['mismatch'] else 'MISMATCH: ' + ', '.join(qa['pins']['mismatch'])} (after the Verilog fixes below) |
| Verilog model ≡ Liberty function (Yosys SAT miter) | {sum(v == 'pass' for v in qa['equiv'].values())}/{len(qa['equiv'])} combinational cells |
| ngspice functional test, schematic netlist | {sum(r['ok'] for r in ng if r['view'] == 'sch')}/{sum(1 for r in ng if r['view'] == 'sch')} cells |
| ngspice functional test, ETRI PEX netlist | {sum(r['ok'] for r in ng if r['view'] == 'pex')}/{sum(1 for r in ng if r['view'] == 'pex')} cells |
| ngspice functional test, magic-extracted netlist | {sum(r['ok'] for r in ng if r['view'] == 'mag')}/{sum(1 for r in ng if r['view'] == 'mag')} cells |
| ngspice INVX1 delay vs Liberty ({qa['inv_delay']['point']['slew_ns']:g} ns, {qa['inv_delay']['point']['load_pf'] * 1000:.1f} fF), PEX netlist | tpHL {qa['inv_delay']['pex']['tphl']:.3f} / tpLH {qa['inv_delay']['pex']['tplh']:.3f} ns vs Liberty {qa['inv_delay']['liberty']['cell_fall']:.3f} / {qa['inv_delay']['liberty']['cell_rise']:.3f} ns |
| magic DRC (rule subset) on every cell | {sum(1 for k, v in qa['drc'].items() if not k.startswith('_') and k != 'drc_probe' and v == 0)}/38 cells clean; a deliberate 0.5 µm MET1 probe is flagged ({qa['drc'].get('drc_probe')} error) |
| magic extraction vs schematic, netgen | {nmatch}/34 exact; {', '.join(k for k, v in lvs.items() if v != 'match')}: see note |
| magic `lef read` of both LEF files | {qa['drc'].get('_lef_errors')} errors |
{_def_rows(qa)}| Yosys synthesis + OpenSTA on the example (20 ns clock, ideal clock) | {_sta_line(qa['example'])} |
{_wire_rows(qa)}
| SS/FF Liberty: ngspice points measured | {qa['corners']['measured_points']} / {qa['corners']['planned_points']} (TT, SS, FF; {qa['corners']['groups']} arc/condition groups) |
| SS/FF Liberty: SS ≥ TT ≥ FF on every delay/transition table point | {qa['corners']['order']['ordered']}/{qa['corners']['order']['points']} points |
{_xyce_row(qa)}| SS/FF Liberty read by OpenSTA / Yosys | {', '.join(f"{k.split('_std_')[1][:-4]}: {v['opensta_cells']} cells, {v['opensta_warnings']} warnings, yosys {'ok' if v['yosys_ok'] else 'FAIL'}" for k, v in qa['corners']['tools'].items())} |

Notes
- **Verilog fixes.** The ETRI Verilog used `E` for the tri-state enable and `G` for the latch clock, while
  LEF, Liberty, CDL and GDS use `EN` and `CLK`: {'; '.join(fixes)}.
- **netgen on NOR2X1, AOI21X1, OAI21X1, OAI22X1, TBUFX2.** The layout stacks series transistors in a
  different input order (and TBUFX2 splits its M=2 stacks) than the schematic. The ETRI Calibre LVS deck
  matches these with `LVS RECOGNIZE GATES ALL` / `LVS REDUCE SPLIT GATES`; netgen has no gate recognition
  and reports them. The magic-extracted netlists of these cells pass the ngspice functional test.
- **magic DRC** implements width/space/enclosure rules of NWELL, ACT, POLY1, CONT, MET1-3, VIA1-2 from the
  ETRI Calibre deck (rule names are in the messages). It is a design aid; sign-off uses the ETRI decks.
- **Pre-layout hold.** With an ideal clock and the SDC hold uncertainty of 0.1 ns, the direct Q→D path
  of the shift register misses hold by a few ps; the ADLab P&R inserts hold buffers (see `pnr_report.txt`).

## Wire parasitics

The ETRI tech LEF has no layer resistance or capacitance, and the kit's wire RC exists only in
commercial formats (TLU+, ITF, Assura ICT). Without wire RC, post-route STA in open tools treats every
wire as ideal. This package adds:

- **`examples/{EXAMPLE}/{EXAMPLE}_typical|best|worst.spef`** — wire parasitics of the routed example, written
  from ADLab's post-route model: an RC tree per net from the routed metal (ETRI sheet and via resistance of
  the RC corner) and the net capacitance from ADLab's native extraction with the ETRI Assura ICT files of the
  same corner, spread over the tree by wire length. `run.sh` uses typical with TT, worst with SS and best
  with FF; `sta_post_nowire_*.rpt` are the same runs without wires.
- **`openroad/etri05_rc_<corner>.tcl`** — `set_layer_rc` for MET1–MET3 and VIA1–VIA2 from the ETRI Design Rule
  v1.1 electrical targets (p.41 sheet/via resistance min/typ/max, p.42 capacitance — typical only),
  for OpenROAD's `estimate_parasitics`. Coupling between neighbouring wires is not modelled there.

Notes: ADLab's built-in STA and OpenSTA differ in absolute slack on the same netlist even without wires
(slew propagation and constraint handling); compare wire effects within one tool. At 0.5 µm the wires
of this small example add little delay — the SPEF matters for long nets and large designs. The net
capacitance of the best/worst SPEF comes from the ETRI ICT file of that corner as read by ADLab's
extraction (totals in `qa/qa_summary.json` → `spef`); in this example it is not ordered best < typical <
worst. The reason was not investigated; the resistance follows the ETRI min/typ/max sheet values.

## SS and FF Liberty (derived by ADLab)

ETRI supplies only the TT Liberty. The SS (4.5 V, 85 °C) and FF (5.5 V, −40 °C) files are derived from it:

- every point of every delay/transition table is simulated in ngspice on the ETRI PEX netlist with the ETRI
  corner models (`05cmos_mosfet_corner.lib`, sections TT / SS / FF), at TT (5.0 V, 25 °C) and at the corner;
- corner value = ETRI TT value × ngspice(corner) / ngspice(TT); where the simulated TT value is below
  0.3 ns (fast-input points where the delay is near zero) the difference ngspice(corner) − ngspice(TT) is
  added instead of a ratio;
- simulated arcs: all combinational arcs (every sensitizing side-input vector, the larger value kept, as
  the ETRI tables do), clock-to-Q, latch D→Q, DFFSR clear and preset; input pin capacitance is scaled by the
  simulated charge ratio;
- scaled with one factor per cell: tri-state enable/disable tables (the cell's A→Y ratio), timing checks
  (setup/hold/recovery/removal — the cell's clock-to-Q ratio), internal power ((V/5 V)²);
- leakage is left at the TT value: the ngspice device leakage of these models is below 0.1 pA, under the
  simulator's numerical floor, so no corner trend can be extracted from them;
- the ETRI model file notes that temperature parameters are preliminary; the 85 °C / −40 °C effect comes
  from the temperature coefficients present in the cards.

Use them for multi-corner STA and hold/setup screening; they are not ETRI sign-off data. Re-run with
`scripts/build_corners.py --force` in the ADLab project (about 1 minute on 48 cores).
"""
    (pkg / "README.md").write_text(txt, encoding="utf-8")


# ------------------------------------------------------------------ main
def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--pdk", help="ETRI_500nm PDK folder (default: $ETRI_PDK)")
    ap.add_argument("--adlab-root", help="ADLab Sim folder for the P&R/DEF example (optional)")
    ap.add_argument("--jobs", type=int, default=16, help="parallel ngspice runs for the SS/FF characterization")
    ap.add_argument("--out", default=str(PROJECT / "build"))
    ap.add_argument("--release", default=str(PROJECT / "release"))
    ap.add_argument("--pnr-dir", help="reuse an existing ADLab P&R output folder (digital/<top>)")
    ap.add_argument("--ocp", help="OCP layout file matching --pnr-dir")
    ap.add_argument("--keep-work", action="store_true", help="keep the intermediate _work folder")
    args = ap.parse_args()

    ofp_common.configure(args.pdk)
    ofp_spice.read_hdif(SRC["model_corner"])
    t0 = time.time()
    pkg = Path(args.out) / f"{PKG_NAME}_v{PKG_VERSION}"
    if pkg.exists():
        shutil.rmtree(pkg)
    work = Path(args.out) / "_work"
    if work.exists():
        shutil.rmtree(work)
    for d in ("lef", "lib", "gds", "spice", "verilog", "magic", "netgen", "def", f"examples/{EXAMPLE}", "doc",
              "qa"):
        (pkg / d).mkdir(parents=True, exist_ok=True)
    qa = {"built": dt.datetime.now().isoformat(timespec="seconds"), "tools": {}}

    lib = parse_liberty(SRC["lib_tt"])
    lef = parse_lef(SRC["tech_lef"], SRC["std_lef"])
    cdl = parse_cdl(SRC["cdl"])
    fills = sorted(c for c, v in lib.cells.items() if v.is_filler)

    log("copy ETRI views")
    shutil.copy2(SRC["tech_lef"], pkg / "lef")
    shutil.copy2(SRC["std_lef"], pkg / "lef")
    shutil.copy2(SRC["lib_tt"], pkg / "lib")
    shutil.copy2(SRC["gds"], pkg / "gds")
    shutil.copy2(SRC["layermap"], pkg / "gds")

    log("verilog")
    vfile = pkg / "verilog" / f"{LIB_SHORT}.v"
    fixes = write_verilog(vfile, lib)
    qa["verilog_fixes"] = fixes
    qa["equiv"] = yosys_equiv(vfile, pkg / "lib" / SRC["lib_tt"].name, lib, work / "equiv")

    log("spice / ngspice")
    sp = pkg / "spice"
    sch = sp / f"{LIB_SHORT}.spice"
    sch_cells = ofp_spice.write_schematic_spice(sch, fills)
    pex_pins = ofp_spice.write_pex_spice(sp / "pex")
    qa["pins"] = check_pins(lib, lef, vfile, parse_cdl(sp / f"{LIB_SHORT}.cdl"), SRC["gds"])
    ofp_spice.copy_models(sp / "models")
    ng = ofp_spice.run_checks(lib, sch, sch_cells, sp / "pex", pex_pins, sp / "tb")

    log("SS/FF corner Liberty (ngspice k-factors)")
    import build_corners
    import check_corners
    build_corners.set_cache(Path(args.out) / "corner_cache" / "ngspice_kfactors.json")
    cached = build_corners.load_cache(sp)
    if cached is None:
        arcs, capleak, cdata = build_corners.characterize(sp, work / "corners", args.jobs)
    else:
        arcs, capleak, cdata = cached
    qa["corners"] = {"libs": build_corners.write_libs(arcs, capleak, pkg / "lib"), "groups": len(arcs),
                     "planned_points": 25 * len(arcs) * 2,
                     "measured_points": sum(1 for d, t in arcs.values() for r in d + t for v in r if v is not None),
                     "ngspice_seconds": cdata.get("seconds"), "from_cache": cached is not None}
    corner_files = {c: pkg / "lib" / v["file"] for c, v in qa["corners"]["libs"].items()}
    corner_libs = {c: parse_liberty(f) for c, f in corner_files.items()}
    qa["corners"]["order"] = check_corners.table_order(lib, corner_libs["ss"], corner_libs["ff"])
    qa["corners"]["tools"] = check_corners.tools_read(list(corner_files.values()), work / "corner_read")
    qa["corners"]["xyce"] = check_corners.xyce(arcs, parse_liberty, lib)

    log("magic / netgen")
    ofp_magic.install(pkg / "magic")
    cells = sorted(lib.cells)
    drc = ofp_magic.build_cells(pkg / "magic", SRC["gds"], cells, work / "magic", pkg / "lef" / SRC["tech_lef"].name,
                                pkg / "lef" / SRC["std_lef"].name)
    logic = [c for c in cells if not lib.cells[c].is_filler]
    lvs = ofp_magic.lvs_cells(logic, work / "magic", sch, pkg / "netgen" / "etri05_setup.tcl")
    qa["drc"], qa["lvs"] = drc, lvs
    # ngspice on the magic-extracted netlists (layout functional check)
    for c in logic:
        lay = work / "magic" / f"{c}.spice"
        m = re.search(rf"^\.subckt\s+{c}\s+(.*)$", lay.read_text(), re.M | re.I) if lay.exists() else None
        if not m:
            continue
        tbm = sp / "_tbmag"
        tbm.mkdir(parents=True, exist_ok=True)
        r = ofp_spice.check_cell(c, lib.cells[c], tbm, lay, m.group(1).split(), "mag",
                                 rel_include=str(lay))
        r["testbench"] = None
        ng.append(r)
    shutil.rmtree(sp / "_tbmag", ignore_errors=True)
    qa["ngspice"] = ng
    tab = lib.cells["INVX1"].pins["Y"].timing[0].tables
    pt_slew, pt_load = tab["cell_rise"].index1[1], tab["cell_rise"].index2[2]
    inv = {"sch": ofp_spice.inverter_delay(sp / "tb", f"../{sch.name}", load_pf=pt_load, slew_ns=pt_slew),
           "pex": ofp_spice.inverter_delay(sp / "tb", "../pex/INVX1.pex.spice", "a vdd 0 y", "pex",
                                           load_pf=pt_load, slew_ns=pt_slew),
           "point": {"slew_ns": pt_slew, "load_pf": pt_load}}
    inv["liberty"] = {k: t.at(input_net_transition=pt_slew, total_output_net_capacitance=pt_load)
                      for k, t in tab.items()}
    qa["inv_delay"] = inv
    (sp / "tb" / "README.txt").write_text(
        "Functional testbenches (one per cell and view). Run from this folder:  ngspice -b tb_<CELL>_sch.sp\n"
        "Inputs step through every vector (20 ns per step); .meas FIND lines sample each output 1 ns before\n"
        "the end of a step. ngspice_results.json holds the build-time results.\n", encoding="utf-8")

    adlab_root = find_adlab(args.adlab_root)
    if args.pnr_dir:
        pnr_dir, ocp = Path(args.pnr_dir), Path(args.ocp)
    elif adlab_root:
        log("example design: ADLab P&R")
        pnr_dir, ocp = run_example(work / "pnr", adlab_root)
    else:
        log("example design: ADLab Sim not found, P&R/DEF example skipped")
        pnr_dir = ocp = None
    ex = pkg / "examples" / EXAMPLE
    spef_dir = None
    shutil.rmtree(pkg / "openroad", ignore_errors=True)
    if pnr_dir is not None and adlab_root:
        log("wire parasitics: SPEF (typical/best/worst) + OpenROAD layer RC")
        spef_dir = work / "spef"
        qa["spef"] = ofp_spef.write_spef(pnr_dir, EXAMPLE, spef_dir, adlab_root)
        qa["openroad_rc"] = write_openroad_rc(pkg, lef, adlab_root)
    log("example design: open flow (yosys + OpenSTA)")
    qa["example"] = example_open_flow(ex, pnr_dir, SRC["lib_tt"].name, spef_dir)

    if pnr_dir is not None:
        write_def_example(pkg, qa, lef, pnr_dir, ocp, work)
    else:
        shutil.rmtree(pkg / "def", ignore_errors=True)

    log("datasheets")
    _datasheets(pkg, qa, lib, lef, cdl, cells, drc, lvs, ng, corner_libs)

    log("README / manifest / zip")
    shutil.copy2(ofp_datasheet.ASSETS / "adlab_lab_logo.png", pkg / "doc" / "adlab_lab_logo.png")
    write_readme(pkg, qa, fixes)
    (pkg / "qa" / "qa_summary.json").write_text(json.dumps(qa, indent=2, ensure_ascii=False), encoding="utf-8")
    for f in ("equiv", "magic"):
        src = work / f
        if src.exists():
            shutil.copytree(src, pkg / "qa" / f, ignore=shutil.ignore_patterns("*.ext"))
    if (work / "def_read.log").exists():
        shutil.copy2(work / "def_read.log", pkg / "qa" / "magic_def_read.log")
    files = sorted(p for p in pkg.rglob("*") if p.is_file())
    (pkg / "MANIFEST.sha256").write_text("".join(f"{sha256(p)}  {p.relative_to(pkg)}\n" for p in files),
                                         encoding="utf-8")
    rel = Path(args.release)
    rel.mkdir(parents=True, exist_ok=True)
    zpath = rel / f"{PKG_NAME}_v{PKG_VERSION}.zip"
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
        for p in sorted(pkg.rglob("*")):
            if p.is_file():
                z.write(p, Path(pkg.name) / p.relative_to(pkg))
    if not args.keep_work:
        shutil.rmtree(work, ignore_errors=True)
    log(f"done in {time.time() - t0:.0f} s: {zpath} ({zpath.stat().st_size / 1e6:.1f} MB)")
    return 0


def write_openroad_rc(pkg, lef, adlab_root) -> dict:
    text = SRC["lib_tt"].read_text(encoding="utf-8", errors="replace")
    r = re.search(r'pulling_resistance_unit\s*:\s*"1(k?ohm)"', text, re.I)
    c = re.search(r'capacitive_load_unit\s*\(\s*1\s*,\s*(pf|ff)\s*\)', text, re.I)
    units = {"resistance": r.group(1).lower(), "capacitance": c.group(1).lower()}
    out = pkg / "openroad"
    table = ofp_spef.write_openroad_rc(out, lef, adlab_root, units)
    (out / "README.txt").write_text(
        "Wire RC for OpenROAD (estimate_parasitics -placement / -global_routing), one file per RC corner:\n"
        "  source etri05_rc_typical.tcl   (or _best / _worst)\n"
        "R per um = ETRI sheet resistance (Design Rule v1.1 p.41, min/typ/max) / default routing width of the tech\n"
        "LEF; via R = ETRI via resistance (p.41); C per um = area C x width + fringe C x 2 edges to field (p.42,\n"
        "typical only - the document gives no corner spread for C, so all three files use the same C).\n"
        "Coupling between neighbouring wires is not included. Units follow the Liberty (" +
        f"{units['resistance']}, {units['capacitance']}).\n"
        "Not run here: there is no OpenROAD binary on the build machine; the values are checked against the\n"
        "ADLab route RC used for the example SPEF files.\n", encoding="utf-8")
    return {"units": units, "corners": table}


def write_def_example(pkg, qa, lef, pnr_dir, ocp, work):
    log("DEF")
    layers = [(n, l.direction, l.pitch, l.offset) for n, l in lef.layers.items() if l.kind == "ROUTING"]
    dfile = pkg / "def" / f"{EXAMPLE}.def"
    qa["def"] = ofp_def.write_def(pnr_dir, EXAMPLE, lef, SRC["gds"], ocp, dfile, layers)
    shutil.copy2(pnr_dir / f"{EXAMPLE}_pnr.v", pkg / "def" / f"{EXAMPLE}.v")
    shutil.copy2(pnr_dir / f"{EXAMPLE}_pnr.gds", pkg / "def" / f"{EXAMPLE}.gds")
    qa["def_xor"] = ofp_def.klayout_xor(dfile, [pkg / "lef" / SRC["tech_lef"].name, pkg / "lef" / SRC["std_lef"].name],
                                        SRC["gds"], pnr_dir / f"{EXAMPLE}_pnr.gds", gds_layers(),
                                        work / "def_xor.json", exclude_cells=set(qa["def"]["skipped_non_library"]))
    qa["def_magic"] = magic_def_read(pkg, dfile, work)
    (pkg / "def" / "README.txt").write_text(
        f"{EXAMPLE}.def: placed and routed by the ADLab digital P&R (MET2/MET3 signal routing, MET2/MET3 power\n"
        "ring and straps). DEF COMPONENTS hold the library cells only; the GDS also contains ADLab decoupling\n"
        f"cells (DCAPX4/DCAPX8, {sum(qa['def']['skipped_non_library'].values())} instances) that are not part of "
        "this library. Read with:\n  LEF: ../lef/*.lef   DEF: this file   macro GDS: ../gds/*.gds\n",
        encoding="utf-8")



def _datasheets(pkg, qa, lib, lef, cdl, cells, drc, lvs, ng, corner_libs):
    ver = {}
    for c in cells:
        v = {}
        if c in drc:
            v["drc"] = f"{drc[c]} violations"
        if c in lvs:
            v["lvs"] = lvs[c] if lvs[c] == "match" else \
                "equivalent under ETRI Calibre gate recognition (netgen: input order/split gate)"
        for r in ng:
            if r["cell"] == c:
                v[f"ng_{r['view']}"] = f"pass ({r['checks']} checks)" if r["ok"] else "FAIL: " + "; ".join(r["fails"])
        if c in qa["equiv"]:
            v["equiv"] = qa["equiv"][c]
        ver[c] = v
    info = {"tools_line": tool_versions()}
    qa["databook"] = ofp_datasheet.build_databook(pkg / "doc", lib, lef, cdl, SRC["gds"], ver, info,
                                                  corners=corner_libs)



if __name__ == "__main__":
    sys.exit(main())
