"""Shared paths and helpers for the ETRI 12T open-flow package builder."""
from __future__ import annotations

import hashlib
import itertools
import os
import re
import shutil
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parent

# The ETRI PDK is NOT part of this code: point at your licensed copy with --pdk or $ETRI_PDK
# (the folder that holds NSPL_0p5um_Digital_CMOS_2P3M_5V_V1p1_12T_PnR, Model_Parameter, Calibre).
STEM = "NSPL_0p5um_Digital_CMOS_2P3M_5V_V1p1_12T"
KIT_NAME = f"{STEM}_PnR"
SRC: dict = {}
PDK: Path | None = None
KIT: Path | None = None


def _default_pdk():
    env = os.environ.get("ETRI_PDK")
    if env:
        return Path(env)
    for cand in (PROJECT.parents[2] / "PDK" / "ETRI_500nm" if len(PROJECT.parents) > 2 else None,):
        if cand and (cand / KIT_NAME).is_dir():
            return cand
    return None


def configure(pdk_root=None) -> Path:
    """Locate the ETRI files under pdk_root (or $ETRI_PDK). Raises if anything is missing."""
    global PDK, KIT
    root = Path(pdk_root) if pdk_root else _default_pdk()
    if root is None:
        raise SystemExit("ETRI PDK not given: use --pdk <ETRI_500nm folder> or set ETRI_PDK")
    root = root.resolve()
    kit = root / KIT_NAME
    models = root / "Model_Parameter"
    SRC.clear()
    SRC.update({
        "tech_lef": kit / "LEF" / f"{STEM}_tech.lef",
        "std_lef": kit / "LEF" / f"{STEM}_std.lef",
        "lib_tt": kit / "LIB" / f"{STEM}_std_tt.lib",
        "gds": kit / "GDS" / f"{STEM}_std.gds",
        "cdl": kit / "CDL" / f"{STEM}_std.cdl",
        "verilog": kit / "VERILOG" / f"{STEM}_std.v",
        "layermap": kit / "MAP" / f"{STEM}_std.layermap",
        "pex_dir": kit / "PEX",
        "sdc_dir": kit / "SDC",
        "rtl_dir": kit / "VERILOG",
        "model_corner": models / "05cmos_mosfet_corner.lib",
        "model_full": models / "05cmos_model_260210.lib",
        "drc_deck": root / "Calibre" / "DRC" / "NSPL_0p5um_Analog_CMOS_2P3M_5V_V1.1_DRC.cal",
        "lvs_deck": root / "Calibre" / "LVS" / "NSPL_0p5um_Analog_CMOS_2P3M_5V_V1.1_LVS.cal",
    })
    missing = [str(v) for v in SRC.values() if not v.exists()]
    if missing:
        raise SystemExit("ETRI PDK files not found:\n  " + "\n  ".join(missing))
    PDK, KIT = root, kit
    return root


def _tool(env, name):
    """$OFP_<TOOL> if set, else the program on PATH."""
    return os.environ.get(env) or shutil.which(name) or name


TOOLS = {
    "yosys": _tool("OFP_YOSYS", "yosys"),
    "magic": _tool("OFP_MAGIC", "magic"),
    "netgen": _tool("OFP_NETGEN", "netgen"),
    "ngspice": _tool("OFP_NGSPICE", "ngspice"),
    "sta": _tool("OFP_STA", "sta"),
    "openroad": _tool("OFP_OPENROAD", "openroad"),
}

PKG_NAME = "ETRI05_12T_openflow"
PKG_VERSION = "1.2"
LIB_SHORT = "etri05_12t"

# Cell families (for documentation ordering and descriptions)
DESCRIPTIONS = {
    "INV": "Inverter", "BUF": "Buffer", "CLKBUF": "Clock buffer",
    "AND2": "2-input AND", "OR2": "2-input OR", "NAND2": "2-input NAND", "NAND3": "3-input NAND",
    "NOR2": "2-input NOR", "NOR3": "3-input NOR", "XOR2": "2-input XOR", "XNOR2": "2-input XNOR",
    "AOI21": "AND-OR-Invert (2-1)", "AOI22": "AND-OR-Invert (2-2)",
    "OAI21": "OR-AND-Invert (2-1)", "OAI22": "OR-AND-Invert (2-2)",
    "MUX2": "2-to-1 inverting multiplexer", "HA": "Half adder", "FA": "Full adder",
    "TBUF": "Inverting tri-state buffer", "LATCH": "Positive-level D latch",
    "DFFPOS": "Positive-edge D flip-flop", "DFFNEG": "Negative-edge D flip-flop",
    "DFFSR": "Positive-edge D flip-flop with active-low set and reset",
    "TIEHI": "Tie-high (logic 1)", "TIELO": "Tie-low (logic 0)", "FILL": "Filler (no logic)",
}

ORDER = ["INV", "BUF", "CLKBUF", "NAND2", "NAND3", "NOR2", "NOR3", "AND2", "OR2", "XOR2", "XNOR2",
         "AOI21", "AOI22", "OAI21", "OAI22", "MUX2", "HA", "FA", "TBUF", "LATCH", "DFFPOS",
         "DFFNEG", "DFFSR", "TIEHI", "TIELO", "FILL"]


def family(cell: str) -> str:
    m = re.match(r"([A-Z0-9]+?)X(\d+)$", cell)
    return m.group(1) if m else cell


def drive(cell: str) -> str:
    m = re.match(r".*X(\d+)$", cell)
    return m.group(1) if m else "-"


def describe(cell: str) -> str:
    return DESCRIPTIONS.get(family(cell), cell)


def cell_sort_key(cell: str):
    fam = family(cell)
    return (ORDER.index(fam) if fam in ORDER else 99, int(drive(cell)) if drive(cell).isdigit() else 0)


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def run(cmd, cwd=None, timeout=600, env=None, log: Path | None = None) -> subprocess.CompletedProcess:
    proc = subprocess.run(cmd, cwd=cwd, timeout=timeout, env=env, text=True,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if log is not None:
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text(proc.stdout, encoding="utf-8")
    return proc


# ---------------------------------------------------------------- boolean functions
def lib_expr_to_py(expr: str) -> str:
    """Liberty function string -> Python boolean expression on 0/1 ints."""
    e = expr.strip().strip('"')
    e = e.replace("!", " not ").replace("&", " and ").replace("*", " and ")
    e = e.replace("|", " or ").replace("+", " or ")
    e = re.sub(r"\^", " ^ ", e)
    # juxtaposition (A B) is not used by this library
    return e


def eval_lib(expr: str, values: dict) -> int:
    py = lib_expr_to_py(expr)
    env = {k: bool(v) for k, v in values.items()}
    # xor on bools works; make sure 'not' binds as in Liberty ('!' highest precedence)
    return int(bool(eval(py, {"__builtins__": {}}, env)))  # noqa: S307 - trusted library text


def vectors(pins):
    for bits in itertools.product((0, 1), repeat=len(pins)):
        yield dict(zip(pins, bits))


# ---------------------------------------------------------------- CDL
def parse_cdl(path: Path) -> dict:
    """Return {cell: {"pins": [...], "devices": [(name, d, g, s, b, model, W_um, L_um, m)]}}."""
    cells, cur = {}, None
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("*"):
            continue
        up = line.upper()
        if up.startswith(".SUBCKT"):
            tok = line.split()
            cur = tok[1]
            cells[cur] = {"pins": tok[2:], "devices": []}
        elif up.startswith(".ENDS"):
            cur = None
        elif cur and up.startswith("M"):
            tok = line.split()
            params = {}
            for t in tok[6:]:
                if "=" in t:
                    k, v = t.split("=", 1)
                    params[k.lower()] = v
            cells[cur]["devices"].append((tok[0], tok[1], tok[2], tok[3], tok[4], tok[5],
                                          si(params.get("w", "0")) * 1e6, si(params.get("l", "0")) * 1e6,
                                          int(float(params.get("m", "1")))))
    return cells


_SI = {"t": 1e12, "g": 1e9, "meg": 1e6, "k": 1e3, "m": 1e-3, "u": 1e-6, "n": 1e-9, "p": 1e-12, "f": 1e-15}


def si(text: str) -> float:
    t = text.strip().lower()
    m = re.match(r"^([-+0-9.e]+)(meg|[tgkmunpf])?", t)
    if not m:
        raise ValueError(text)
    return float(m.group(1)) * (_SI[m.group(2)] if m.group(2) else 1.0)
