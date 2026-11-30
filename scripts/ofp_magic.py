"""magic + netgen views: technology file, .mag cells, per-cell DRC, extraction and LVS."""
from __future__ import annotations

import json
import os
import re
import shutil
from pathlib import Path

from ofp_common import PROJECT, SRC, TOOLS, run

TECH_TEMPLATE = PROJECT / "src" / "magic" / "etri05.tech.in"
if not TECH_TEMPLATE.exists():                       # repository layout
    TECH_TEMPLATE = Path(__file__).resolve().parent / "templates" / "etri05.tech.in"

MAGICRC = """# magic startup for the ETRI 0.5um 12T open-flow package
# usage:  magic -rcfile <pkg>/magic/etri05.magicrc
set PKG [file dirname [file normalize [info script]]]
tech load $PKG/etri05.tech
addpath $PKG/mag
drc style drc
snap internal
"""

NETGEN_SETUP = """# netgen LVS setup for ETRI NSPL 0.5um (SPICE models nmos4 / pmos4)
# usage: netgen -batch lvs "layout.spice CELL" "etri05_12t.spice CELL" etri05_setup.tcl out.txt
foreach dev {nmos4 pmos4} {
  foreach c {1 2} {
    catch {permute "-circuit$c $dev" drain source}
    catch {property "-circuit$c $dev" parallel enable}
    catch {property "-circuit$c $dev" tolerance {w 0.01} {l 0.01}}
    catch {property "-circuit$c $dev" delete as ad ps pd nrs nrd}
  }
}
"""


def _env():
    env = dict(os.environ)
    tcl = os.environ.get("OFP_TCL_LIB", "")     # extra Tcl library folder for netgen, if needed
    if tcl and Path(tcl).is_dir():
        env["LD_LIBRARY_PATH"] = tcl + ":" + env.get("LD_LIBRARY_PATH", "")
    return env


def install(out: Path):
    out.mkdir(parents=True, exist_ok=True)
    import ofp_magic_tech
    ofp_magic_tech.fill(TECH_TEMPLATE, SRC["layermap"], SRC["drc_deck"], out / "etri05.tech")
    (out / "etri05.magicrc").write_text(MAGICRC, encoding="utf-8")
    (out.parent / "netgen").mkdir(parents=True, exist_ok=True)
    (out.parent / "netgen" / "etri05_setup.tcl").write_text(NETGEN_SETUP, encoding="utf-8")


def build_cells(out: Path, gds: Path, cells, work: Path, lef_tech: Path, lef_std: Path):
    """Write mag/<cell>.mag, run DRC and extraction for each cell. Returns {cell: drc_count}."""
    mag = out / "mag"
    mag.mkdir(parents=True, exist_ok=True)
    work.mkdir(parents=True, exist_ok=True)
    tcl = [f"tech load {out / 'etri05.tech'}", "drc style drc",
           "gds readonly false", f"gds read {gds}"]
    for c in cells:
        tcl += [f"load {c}", "select top cell", "drc check", "drc catchup",
                f"puts \"RESULT {c} drc=[drc listall count total]\"",
                f"foreach e [drc listall why] {{puts \"WHY {c} $e\"}}",
                f"save {mag / c}"]
    # sanity: a deliberately narrow MET1 wire must be flagged (proves DRC is live)
    tcl += ["cellname create drc_probe", "load drc_probe",
            f"box 0 0 {_probe_w()} {_probe_w() * 20}", "paint m1",
            "select top cell", "drc check", "drc catchup", "puts \"RESULT drc_probe drc=[drc listall count total]\"",
            # LEF import of the package LEF files
            "cellname create lef_probe", "load lef_probe", f"lef read {lef_tech}", f"lef read {lef_std}",
            "puts \"RESULT lef_read ok\"", "quit -noprompt"]
    script = work / "build_mag.tcl"
    script.write_text("\n".join(tcl) + "\n", encoding="utf-8")
    proc = run([TOOLS["magic"], "-dnull", "-noconsole", str(script)], cwd=work, timeout=1800,
               env=_env(), log=work / "build_mag.log")
    drc = {m.group(1): int(m.group(2)) for m in re.finditer(r"^RESULT (\S+) drc=(\d+)", proc.stdout, re.M)}
    drc["_lef_read_ok"] = int("RESULT lef_read ok" in proc.stdout)
    drc["_lef_errors"] = len(re.findall(r"LEF read.*\(Error\)", proc.stdout))
    # extraction: one fresh magic run that loads the saved .mag views
    ext = [f"tech load {out / 'etri05.tech'}", f"addpath {mag}", f"extract path {work}", "ext2spice lvs"]
    for c in cells:
        ext += [f"load {c}", "extract all", f"ext2spice -p {work} -o {work / (c + '.spice')}"]
    ext.append("quit -noprompt")
    (work / "extract.tcl").write_text("\n".join(ext) + "\n", encoding="utf-8")
    run([TOOLS["magic"], "-dnull", "-noconsole", str(work / "extract.tcl")], cwd=work, timeout=1800,
        env=_env(), log=work / "extract.log")
    return drc


def _probe_w() -> int:
    """MET1 wire narrower than the minimum width (internal units of 10 nm)."""
    import ofp_magic_tech
    return max(1, ofp_magic_tech.rule_nm(SRC["drc_deck"], "8.MET1.W") // 20)


def lvs_cells(cells, work: Path, ref_spice: Path, setup: Path):
    res = {}
    for c in cells:
        lay = work / f"{c}.spice"
        out = work / f"{c}.lvs.txt"
        if not lay.exists():
            res[c] = "no-extraction"
            continue
        run([TOOLS["netgen"], "-batch", "lvs", f"{lay} {c}", f"{ref_spice} {c}", str(setup), str(out)],
            cwd=work, timeout=300, env=_env(), log=work / f"{c}.netgen.log")
        text = out.read_text(encoding="utf-8", errors="replace") if out.exists() else ""
        if "Circuits match uniquely" in text and "Property errors were found" not in text:
            res[c] = "match"
        elif "Circuits match uniquely" in text:
            res[c] = "match (property errors)"
        else:
            res[c] = "MISMATCH"
    return res


def device_count(spice: Path) -> int:
    if not spice.exists():
        return 0
    return sum(1 for l in spice.read_text().splitlines() if re.match(r"^[Mm]\S*\s", l))


def summarize(work: Path, drc: dict, lvs: dict, out_json: Path):
    data = {"drc": drc, "lvs": lvs}
    out_json.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return data
