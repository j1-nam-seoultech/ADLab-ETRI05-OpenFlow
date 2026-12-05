<p align="left"><img src="src/assets/adlab_lab_logo.png" alt="AD Lab" width="420"></p>

# ADLab ETRI05 OpenFlow

Turns the **ETRI NSPL 0.5 µm 2P3M 5 V 12-track standard-cell kit** into a package that open-source
flows can use — Yosys, OpenSTA, magic, netgen, ngspice, KLayout and OpenROAD — and writes a PDF datasheet for
every cell and a user guide (English, Korean, French).

**This repository contains no ETRI data.** It holds the builder only. You run it on your own, licensed copy
of the ETRI PDK; everything it produces is derived from that PDK and may be shared only with other ETRI PDK
licensees.

**Author:** Prof. isn't it, Dept. of Electronic Engineering, SeoulTech — AD Lab (Advanced beyond circuit Design Lab.)
· Website: [ad-lab-seoultech.jexone-nam.chatgpt.site](https://ad-lab-seoultech.jexone-nam.chatgpt.site)
· YouTube: [www.youtube.com/@jaewonnam-z2y](https://www.youtube.com/@jaewonnam-z2y)

## What you get

Running the builder on the ETRI PDK writes `build/ETRI05_12T_openflow_v1.3/` and a zip of it:

| Folder | Content |
|---|---|
| `lef/` `lib/` `gds/` | the ETRI LEF, TT Liberty and GDS, plus **25 PVT Liberty files** (TT/SS/FF/SF/FS × 4.5–5.5 V × −40–85 °C) derived by this tool |
| `spice/` | ngspice netlists (schematic with ACM=2 junction geometry made explicit, ETRI PEX copies), ETRI model cards, a functional testbench per cell |
| `verilog/` | functional models with pin names aligned to the other views |
| `magic/` `netgen/` | a magic technology file filled from your ETRI layer map and DRC deck, `.mag` cells, an LVS setup |
| `def/` | a placed-and-routed example design (only with ADLab Sim, see below) |
| `openroad/` | OpenROAD copies of the ETRI LEFs (fixed vias, VIA2–VIA1 and VIA1–contact spacing from the ETRI DRC rules); `set_layer_rc` wire RC per corner (typical/best/worst, and all three for a multi-corner run) from the ETRI Design Rule electrical targets (RC only with ADLab Sim) |
| `examples/mult8/` | the user-guide example, an 8 × 8 multiplier, `run.sh` in 12 steps: RTL and gate simulation, Yosys synthesis, OpenSTA at TT/SS/FF, **OpenROAD place and route**, GDS (KLayout), magic DRC, netgen LVS, SPEF and post-layout STA; ADLab Sim is not needed |
| `examples/` (other) | Yosys synthesis → OpenSTA at TT/SS/FF; with ADLab Sim also post-route STA with wire parasitics |
| `doc/` | databook PDF, one datasheet PDF per cell (function, truth table, pins, timing, TT/SS/FF delays, layout, transistors, checks) and the user guide in `doc/manual/` (en/ko/fr) |
| `qa/` | every check result |

## Requirements

- the ETRI PDK folder (`ETRI_500nm`) with `NSPL_0p5um_Digital_CMOS_2P3M_5V_V1p1_12T_PnR`,
  `Model_Parameter` and `Calibre`
- Python ≥ 3.10 with `pip install -r requirements.txt` (KLayout Python module, reportlab, pypdf, Pillow)
- on `PATH` (or via `OFP_YOSYS`, `OFP_STA`, `OFP_MAGIC`, `OFP_NETGEN`, `OFP_NGSPICE`, `OFP_OPENROAD`):
  Yosys, OpenSTA (`sta`), magic 8.3, netgen 1.5, ngspice, OpenROAD (a prebuilt binary installs without
  admin rights: `conda create -y -p $HOME/tools/openroad-env -c litex-hub -c conda-forge openroad`). The
  example flow is tested with OpenROAD from 2022 (`f12e2f474`) and 2024 (`2.0-12381`) to 26Q2 (`26Q2-1164`) and
  26Q4 (`26Q4-2853`); `pnr.tcl` adapts to the version, and `fix_via_stack.py` repairs the VIA2-on-VIA1 stacks
  and narrow same-net notches that the detailed router leaves without reporting them
- optional: ADLab Sim (AD Lab's design environment, `--adlab-root`) to place and route the example and
  export DEF; without it that step is skipped

## Run

```bash
python3 scripts/build_package.py --pdk /path/to/ETRI_500nm --jobs 44
```

The first run takes about an hour with `--jobs 44` (the 25-PVT characterization runs several hundred thousand short ngspice
simulations in parallel); it is cached in `build/corner_cache/` and later runs take a few minutes. Results: `build/ETRI05_12T_openflow_v1.3/README.md`.

## What the builder checks

- pin names agree across LEF, Liberty, Verilog, CDL and GDS (the Verilog models are corrected where the
  kit's Verilog used different enable/clock pin names);
- Verilog model ≡ Liberty function for every combinational cell (Yosys SAT miter);
- every logic cell is simulated in ngspice on three netlists — schematic, ETRI PEX, magic extraction — and
  every output is compared with the Liberty function;
- magic DRC (a subset of the ETRI Calibre rules) on every cell, with a deliberate-violation probe;
- magic extraction vs schematic with netgen (cells that differ only by series-stack input order or split
  gates are reported as such; the ETRI Calibre deck accepts them with gate recognition);
- with ADLab Sim: the example DEF read back in KLayout and XORed with the routed GDS, and read in magic;
- PVT Liberty: the ngspice TT reference reproduces the ETRI TT tables (delays and timing checks); SS ≥ TT ≥ FF
  at every V/T; all 25 files read by OpenSTA and Yosys; example STA over the 25 corners.

## How the PVT Liberty files are made

The kit ships TT (5.0 V, 25 °C) only. For every point of every delay/transition table the ETRI PEX netlist of
the cell is simulated in ngspice with the ETRI corner models, at the TT reference and at each of 25 PVT points;
the corner value is the ETRI TT value × ngspice(corner)/ngspice(TT) (an additive difference where the simulated
value is under 0.3 ns). The simulation follows the ETRI tables (the side-input state that ETRI used, the output
pin capacitance included in the three-state load index). Setup, hold, recovery and removal are measured the
same way (10 % clock-to-Q push-out for setup/recovery), which reproduces the ETRI TT values at TT. Three-state
enable/disable and the DFFSR non-sequential checks use one factor per cell, internal power scales with
(V/5 V)², leakage stays at TT. These are engineering estimates, not foundry sign-off data. The full
characterization takes about an hour on 44 cores and is cached in `build/corner_cache/`.

## Layout of this repository

| Path | Content |
|---|---|
| `scripts/build_package.py` | entry point |
| `scripts/ofp_*.py`, `build_corners.py`, `check_corners.py` | ngspice views and checks, magic/netgen, DEF and SPEF export, OpenROAD wire RC, corner characterization, datasheets |
| `scripts/ofp_liberty.py`, `ofp_lef.py` | Liberty / LEF readers (from ADLab Sim) |
| `examples/mult8/` | the user-guide example sources by flow step (`rtl/ constraints/ synthesis/ simulation/ timing/ pnr/ verification/ view/`, `run.sh`, `install.sh`); also as `ADLab_ETRI05_OpenFlow_guide_examples_v<ver>.zip` on each release |
| `src/magic/etri05.tech.in` | magic technology **template** — no process numbers; filled from your PDK |
| `src/assets/` | AD Lab logos |

## Licence

GPL-3.0 (see `LICENSE`) for the code in this repository. The ETRI PDK and everything generated from it
remain under the ETRI PDK licence.
