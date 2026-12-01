#!/usr/bin/env python3
"""Characterize 25-PVT k-factors in ngspice and write the corner Liberty files.

  python3 build_corners.py --pdk /path/to/ETRI_500nm --spice <package>/spice --out <package>/lib

Normally called by build_package.py.  The raw ngspice results are cached in
<build>/corner_cache/ngspice_kfactors.json with the hashes of their inputs (ETRI-derived data:
keep the cache out of any public repository); a rebuild re-uses it when nothing changed.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import ofp_common  # noqa: E402
from ofp_common import PROJECT, SRC, sha256  # noqa: E402
from ofp_liberty import parse_liberty  # noqa: E402

import ofp_constraints  # noqa: E402
import ofp_corners  # noqa: E402

CACHE = PROJECT / "build" / "corner_cache" / "ngspice_kfactors.json"


def set_cache(path: Path):
    global CACHE
    CACHE = Path(path)


def input_hashes(spice: Path) -> dict:
    files = [SRC["lib_tt"], spice / "models" / "05cmos_mosfet_corner.lib",
             *sorted((spice / "pex").glob("*.pex.spice"))]
    h = {f.name: sha256(f) for f in files}
    h["method"] = ofp_corners.METHOD_VERSION
    h["corners"] = ",".join(ofp_corners.PVT)
    h["constraints"] = (f"pushout{ofp_constraints.PUSHOUT}-n{ofp_constraints.N}-l{ofp_constraints.LEVELS}-"
                        f"p{''.join(map(str, ofp_constraints.CORNER_POINTS))}")
    return h


def pex_pins(pex: Path) -> dict:
    pins = {}
    for f in pex.glob("*.pex.spice"):
        c = f.name.split(".")[0]
        m = re.search(rf"^\.subckt\s+{c}\s+(.*)$", f.read_text(encoding="utf-8"), re.M | re.I)
        if m:
            pins[c] = m.group(1).split()
    return pins


def load_cache(spice: Path):
    if not CACHE.exists():
        return None
    data = json.loads(CACHE.read_text(encoding="utf-8"))
    if data.get("inputs") != input_hashes(spice):
        return None
    arcs = {tuple(k.split("§")[:3]) + (int(k.split("§")[3]), k.split("§")[4]): tuple(v)
            for k, v in data["arcs"].items()}
    capleak = {tuple(k.split("§")): v for k, v in data["capleak"].items()}
    data["chosen"] = {tuple(k.split("§")): v for k, v in data["chosen"].items()}
    data["constraints"] = {tuple(k.split("§")): v for k, v in data["constraints"].items()}
    return arcs, capleak, data


def characterize(spice: Path, work: Path, jobs: int):
    lib = parse_liberty(SRC["lib_tt"])
    pins = pex_pins(spice / "pex")
    model = spice / "models" / "05cmos_mosfet_corner.lib"
    t0 = time.time()
    arcs, chosen, n = ofp_corners.characterize(lib, spice / "pex", pins, model, work / "arcs", jobs=jobs)
    t1 = time.time()
    capleak = ofp_corners.pin_caps_and_leakage(lib, spice / "pex", pins, model, work / "cap", jobs=jobs)
    t2 = time.time()
    cons, ncons = ofp_constraints.measure(lib, spice / "pex", pins, model, work / "constraints", jobs=jobs)
    t3 = time.time()
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    data = {"inputs": input_hashes(spice), "corners": ofp_corners.CORNERS, "arc_netlist_groups": n,
            "seconds": {"arcs": round(t1 - t0), "cap_leak": round(t2 - t1), "constraints": round(t3 - t2)},
            "constraint_searches": ncons,
            "arcs": {"§".join(map(str, k)): v for k, v in arcs.items()},
            "capleak": {"§".join(k): v for k, v in capleak.items()},
            "chosen": {"§".join(k): v for k, v in chosen.items()},
            "constraints": {"§".join(k): v for k, v in cons.items()}}
    CACHE.write_text(json.dumps(data), encoding="utf-8")
    data["chosen"] = chosen
    data["constraints"] = cons
    return arcs, capleak, data


def ensure_added(spice: Path, work: Path, jobs: int, data: dict) -> int:
    """Measure the added D-falling setup/hold tables if the cache does not have them yet; update the cache."""
    lib = parse_liberty(SRC["lib_tt"])
    cons = data.setdefault("constraints", {})
    need = {(c, p, r, t, k) for c, p, r, t, k, _ in ofp_constraints.plan(lib, added_only=True)}
    if all(k + (ofp_corners.REF,) in cons for k in need):
        return 0
    pins = pex_pins(spice / "pex")
    model = spice / "models" / "05cmos_mosfet_corner.lib"
    t0 = time.time()
    new, n = ofp_constraints.measure(lib, spice / "pex", pins, model, work / "constraints_added", jobs=jobs,
                                     added_only=True)
    cons.update(new)
    data["constraint_searches"] = (data.get("constraint_searches") or 0) + n
    data.setdefault("seconds", {})["constraints_added"] = round(time.time() - t0)
    raw = json.loads(CACHE.read_text(encoding="utf-8"))
    raw["constraints"].update({"§".join(k): v for k, v in new.items()})
    raw["constraint_searches"] = data["constraint_searches"]
    raw["seconds"] = data["seconds"]
    CACHE.write_text(json.dumps(raw), encoding="utf-8")
    return n


def write_libs(arcs, capleak, out_dir: Path, chosen=None, constraints=None) -> dict:
    lib = parse_liberty(SRC["lib_tt"])
    rat = ofp_corners.ratio_tables(arcs, chosen)
    xform = ofp_constraints.transforms(constraints or {}, ofp_corners.SMALL_NS)
    added = ofp_constraints.absolute_tables(constraints or {}, lib)
    stats = {}
    for corner in ofp_corners.PVT:
        name = ofp_corners.NAME[corner]
        dst = out_dir / SRC["lib_tt"].name.replace("_tt.lib", f"_{name}.lib")
        stats[corner] = {"file": dst.name, **ofp_corners.write_corner_lib(SRC["lib_tt"], dst, corner, lib, rat,
                                                                           capleak, name, xform, added)}
    return stats


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pdk", help="ETRI_500nm PDK folder (default: $ETRI_PDK)")
    ap.add_argument("--spice", default=str(PROJECT / "build" / f"{ofp_common.PKG_NAME}_v{ofp_common.PKG_VERSION}" / "spice"))
    ap.add_argument("--out", default=str(PROJECT / "build" / f"{ofp_common.PKG_NAME}_v{ofp_common.PKG_VERSION}" / "lib"))
    ap.add_argument("--work", default=str(PROJECT / "build" / "_corners_work"))
    ap.add_argument("--jobs", type=int, default=44)
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()
    ofp_common.configure(a.pdk)
    spice = Path(a.spice)
    cached = None if a.force else load_cache(spice)
    if cached is None:
        arcs, capleak, data = characterize(spice, Path(a.work), a.jobs)
    else:
        arcs, capleak, data = cached
    ensure_added(spice, Path(a.work), a.jobs, data)
    print(json.dumps(write_libs(arcs, capleak, Path(a.out), data.get("chosen"), data.get("constraints")), indent=1),
          data.get("seconds"))


if __name__ == "__main__":
    main()
