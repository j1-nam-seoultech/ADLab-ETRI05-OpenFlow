# ETRI 0.5 µm 12-track standard cells with open-source tools — user guide

{{pkg}} · {{date}}

This guide takes one design — an 8 × 8 multiplier — from Verilog to a placed, routed and checked layout,
using the open-source tools the package supports. On the way it explains what each tool reads and writes,
how to read every result file, and what the layout looks like. Every command in this guide was run on the
package while the guide was built; every number, excerpt and picture comes from that run.

The flow, in the order of the chapters:

- **RTL simulation** (Yosys) — does the Verilog do what we want?
- **Synthesis** (Yosys) — turn the Verilog into ETRI standard cells
- **Gate-level simulation** (Yosys) — does the cell netlist still behave the same?
- **Static timing** (OpenSTA) — is it fast enough, before and after layout, at several corners?
- **Place and route** (OpenROAD) — put the cells in rows, build the clock tree and draw the wires
- **DRC** (magic) — are the drawing rules respected?
- **LVS** (netgen) — does the layout implement exactly the netlist?
- **Cell simulation** (ngspice) — what does one cell do at transistor level?
- **Layout views** (KLayout, magic) — looking at cells and blocks

All files are in `examples/mult8/`. `run.sh` there runs the whole flow.

## 1. Before you start

### 1.1 Tools

| Tool | Used for | Checked with |
|---|---|---|
| Yosys | RTL and gate-level simulation, synthesis | {{v_yosys}} |
| OpenSTA (`sta`) | static timing analysis | {{v_sta}} |
| ngspice | transistor-level simulation | {{v_ngspice}} |
| magic 8.3 | layout viewer/editor, DRC, extraction | {{v_magic}} |
| netgen 1.5 | LVS (netlist comparison) | netgen 1.5 |
| KLayout (application and Python module, `pip install klayout`) | layout viewer, pictures | {{v_klayout}} |
| Python 3 | helper scripts | Python 3.9 or later |
| OpenROAD | floorplan, placement, clock tree, routing (Chapter 8) | {{v_openroad}} |

The tools are found on `PATH`. To use other installs, set `YOSYS`, `STA`, `NGSPICE`, `MAGIC`, `NETGEN`,
`OPENROAD` or `PYTHON` before running `run.sh`.

OpenROAD is rarely packaged by Linux distributions. A prebuilt binary is available from the `litex-hub`
conda channel and installs into a folder of your own, without administrator rights:

```bash
conda create -y -p ~/tools/openroad-env -c litex-hub -c conda-forge openroad
export OPENROAD=~/tools/openroad-env/bin/openroad
```

Without OpenROAD, `run.sh` skips the place-and-route step and uses the routed layout that comes with the
package (`mult8.def`, `mult8.gds`, …), so every later chapter still works.

### 1.2 Unpack and run everything

```bash
unzip {{pkgdir}}.zip
cd {{pkgdir}}/examples/mult8
./run.sh
```

`run.sh` prints one line per step; the complete output is in Appendix B. Each chapter below runs one step
by hand so that you can see the files and change them.

### 1.3 What is in the package

| Folder | Content |
|---|---|
| `lib/` | Liberty timing models: the ETRI TT original and 25 PVT corners |
| `lef/` | abstract layout (size, pins, blockages) of the 38 cells and the routing layers |
| `gds/` | full mask layout of the cells and the GDS layer map |
| `verilog/` | functional models of the cells |
| `spice/` | ngspice netlists (schematic and ETRI extracted), corner models, one testbench per cell |
| `magic/`, `netgen/` | magic technology file and cells, netgen LVS setup |
| `klayout/` | `etri05.lyp`: KLayout layer names and colours |
| `def/`, `openroad/` | a second routed example (DEF), wire RC settings for OpenROAD |
| `examples/` | this guide's multiplier (`mult8/`) and a shift register with corner sweeps (`shift_reg_8bit/`) |
| `doc/` | this guide, the databook and one datasheet per cell |

### 1.4 Five ideas you will meet

**Standard cells and rows.** Every logic gate is a pre-drawn layout of the same height (a *row*). Cells are
placed side by side in rows; the power rails at the top (VDD) and bottom (VSS) of each cell join into
continuous lines, and rows are flipped every other time so that neighbouring rows share a rail.

**Liberty and PVT corners.** A Liberty file describes, for each cell, its logic function, the
capacitance of its inputs and tables of delay versus input transition time and output load. The values
depend on the process (P: slow / typical / fast transistors), the supply voltage (V) and the temperature
(T). Each combination is a *corner*; the package has the ETRI TT corner and 25 more.

**Setup, hold and slack.** A flip-flop needs its data input stable some time before the clock edge
(*setup*) and some time after it (*hold*). The *slack* is the margin: positive means the requirement is met.
Setup is checked with the slowest corner, hold with the fastest.

**Parasitics.** After layout, every wire adds resistance and capacitance. They are written to a SPEF file
and read by the timing tool to update the delays.

**DRC and LVS.** DRC (design rule check) verifies the geometry against the process rules (widths,
spacings, enclosures). LVS (layout versus schematic) extracts the transistors and connections from the
layout and compares them with the netlist.

## 2. The library at a glance

### 2.1 A cell's layout

![NAND2X1: outline, row height, power rails and pins](figures/cell_annotated.png)

The picture shows NAND2X1 from the package GDS with the KLayout layer file. The pink rectangle is the cell
outline from the LEF (the *abutment box*): 36 µm high for every cell, and a multiple of the 3.2 µm site wide.
The PMOS transistors sit in the n-well at the top, the NMOS transistors at the bottom; the two vertical red
lines are the gates (POLY1). Inputs A and B and output Y are MET1 pins in the middle of the cell, where the
router reaches them through VIA1 from MET2.

### 2.2 Layers

| Layer | GDS layer/datatype | Use |
|---|---|---|
| NWELL | {{gds:NWELL}} | n-well (body of the PMOS) |
| ACT | {{gds:ACT}} | active area (source, drain, channel) |
| POLY1 | {{gds:POLY1}} | gate polysilicon |
| NSD / PSD | {{gds:NSD}} / {{gds:PSD}} | n+ / p+ implant |
| CONT | {{gds:CONT}} | contact from active or poly to MET1 |
| MET1 | {{gds:MET1}} | metal 1: cell wiring, pins, power rails |
| VIA1 | {{gds:VIA1}} | via MET1–MET2 |
| MET2 | {{gds:MET2}} | metal 2: vertical routing |
| VIA2 | {{gds:VIA2}} | via MET2–MET3 |
| MET3 | {{gds:MET3}} | metal 3: horizontal routing |
| MET1TXT / MET2TXT / MET3TXT | {{gds:MET1TXT}} / {{gds:MET2TXT}} / {{gds:MET3TXT}} | pin and net labels |

Open any GDS with these names and colours: `klayout -l ../../klayout/etri05.lyp <file.gds>`.

### 2.3 The LEF view of a cell

Place-and-route tools do not need the transistors, only the outline, the pins and the obstructions. That is
the LEF:

```text
{{out:lef}}
```

`SIZE 9.6 BY 36` is the outline in µm, `SITE core` the placement grid, `SYMMETRY X Y` allows flipping. Each
`PIN` gives its direction and the rectangles (`RECT x1 y1 x2 y2`, µm) where the router may connect on the
named layer.

### 2.4 The Liberty view of a cell

Timing tools read the Liberty. This is the rise delay table of INVX1's output in the ETRI TT file:

```text
{{out:liberty}}
```

`index_1` is the input transition time (ns), `index_2` the output load (pF); `values` has one row per input
transition and one column per load, in ns. A tool interpolates between the points. The same table exists
for the fall delay and for the output transition times. The picture shows the middle row of this table and
of the same table at the slow and fast corners:

![INVX1 delay versus load at three corners](figures/delay_corners.png)

### 2.5 Choosing a corner

The 25 corner files are named `…_std_<process>_<voltage>v_<temperature>c.lib` with process tt, ss, ff,
sf or fs, voltage 4p50, 5p00 or 5p50 and temperature m40, 27 or 85. For a quick check use three:

| Purpose | Corner | Why |
|---|---|---|
| nominal | `tt` (ETRI original, 5.0 V, 25 °C) | typical silicon |
| setup (is it fast enough?) | `ss_4p50v_85c` | slow transistors, low voltage, hot |
| hold (is anything too fast?) | `ff_5p50v_m40c` | fast transistors, high voltage, cold |

## 3. The example design

`mult8.v` multiplies two 8-bit numbers. Inputs and output are registered: `a` and `b` are captured on a
clock edge, and the product `p` appears on the next one. Between the input and output registers is pure
logic — this is the path whose speed we will measure.

```verilog
{{file:mult8.v}}
```

`tb_mult8.v` drives and checks it. Yosys simulates only synthesizable code, so the test is itself a small
circuit: a 16-bit LFSR produces a new pseudo-random `a` and `b` every cycle, a reference product is delayed
like the design, and `err` counts every cycle where `p` differs. `ok` goes high once the first result is
valid and stays high while there is no error.

```verilog
{{file:tb_mult8.v}}
```

## 4. RTL simulation (Yosys)

```bash
yosys -q -p "read_verilog mult8.v tb_mult8.v; prep -top tb_mult8; sim -clock clk -resetn rst_n -n 40 -vcd rtl.vcd"
```

`prep` elaborates the design, `sim` toggles `clk`, holds `rst_n` low for the first cycle, runs 40 cycles and
writes all signals to `rtl.vcd` (open it with any VCD viewer, for example GTKWave). The first cycles:

![RTL simulation: a and b change every cycle, p follows two clock edges later, err stays 0](figures/rtl_waveform.png)

Read it from left to right: after reset, `a` = 225 and `b` = 172; two clock edges later `p` = 38700 =
225 × 172. `ok` rises when the first product is valid and `err` stays 0: the RTL is correct.

## 5. Synthesis (Yosys)

`synth.tcl` turns the Verilog into a netlist of ETRI cells:

```tcl
{{file:synth.tcl}}
```

Line by line: `synth` optimizes the logic generically (the `*` becomes adders); `dfflibmap` replaces the
flip-flops with library flip-flops; `abc` maps the logic onto the library gates using their timing
(`-D` is the target delay in ps); `hilomap -singleton` creates one TIEHIX1 for constant ones; `splitnets`
and `opt_clean -purge` leave a clean netlist that every tool reads; `stat` prints the cell count and area.

```bash
LIB=../../lib/NSPL_0p5um_Digital_CMOS_2P3M_5V_V1p1_12T_std_tt.lib yosys -c synth.tcl > synth.log
```

Result: {{ncells}} cells, {{area}} µm² of cell area ({{area_mm2}} mm²):

| Cell | Count | Area (µm²) |
|---|---|---|
{{rows:cells}}

The {{nff}} flip-flops are DFFSRX1 because the registers have an asynchronous reset; their unused set
inputs are tied high by the single TIEHIX1. The XOR/XNOR gates are the sum bits of the adders, the
NAND/NOR/AOI/OAI gates the carries and partial products. The netlist is `mult8.yosys.v`.

## 6. Gate-level simulation (Yosys)

```text
{{file:gate_sim.ys}}
```

```bash
yosys -q -s gate_sim.ys
python3 vcd_compare.py rtl.vcd gate.vcd p ok err
```

`read_liberty` turns the logic function of every cell in the Liberty file into a simulation model, so the
netlist runs with the same stimulus. `vcd_compare.py` compares the two waveforms at every rising clock edge:
{{vcd_edges}} edges, {{vcd_result}}.

## 7. Static timing before layout (OpenSTA)

### 7.1 Constraints

`mult8.sdc` tells the timing tool what "fast enough" means:

```tcl
{{file:mult8.sdc}}
```

A {{clock_ns}} ns clock ({{clock_mhz}} MHz). Inputs arrive 5 ns after a clock edge, outputs must be ready
5 ns before the next one, inputs switch in 0.5 ns and each output drives 0.05 pF.

### 7.2 The timing script

```tcl
{{file:sta.tcl}}
```

It reads one Liberty corner (`LIB`), a netlist (`NETLIST`) and the constraints, and — after layout — the
wire parasitics (`SPEF`). It reports the critical flip-flop-to-flip-flop path first, then the worst path of
every group, and prints the worst slacks.

```bash
for c in tt ss_4p50v_85c ff_5p50v_m40c; do
  LIB=../../lib/NSPL_0p5um_Digital_CMOS_2P3M_5V_V1p1_12T_std_$c.lib NETLIST=mult8.yosys.v SPEF= \
    sta -no_splash -exit sta.tcl > sta_pre_$c.rpt
done
```

| Corner | Flip-flop setup slack (ns) | Flip-flop hold slack (ns) | Worst setup (ns) | Worst hold (ns) |
|---|---|---|---|---|
{{rows:sta_pre}}

All slacks are positive at the three corners: the multiplier works at {{clock_mhz}} MHz even with slow
silicon at 4.5 V and 85 °C. Wires are still ideal here; Chapter 11 adds them.

## 8. Place and route (OpenROAD)

### 8.1 What the step does

```bash
$OPENROAD -no_init -exit pnr.tcl > pnr.log
G=../../gds/NSPL_0p5um_Digital_CMOS_2P3M_5V_V1p1_12T_std
cp mult8.def mult8_route.def
python3 fix_via_stack.py mult8_route.def mult8.def ../../openroad/etri05_tech_openroad.lef \
  ../../openroad/etri05_std_openroad.lef $G.gds $G.layermap mult8
python3 def2gds.py mult8.def ../../openroad/etri05_tech_openroad.lef ../../openroad/etri05_std_openroad.lef \
  $G.gds $G.layermap mult8 mult8.gds
for c in typical best worst; do
  python3 def2spef.py mult8.def ../../openroad/etri05_std_openroad.lef ../../openroad/etri05_rc_$c.tcl mult8_$c.spef
done
```

`pnr.tcl` takes the synthesized netlist `mult8.yosys.v`; `fix_via_stack.py` repairs its DEF (8.5), and the two
other helper scripts turn the DEF into a GDS and into SPEF files. Together they write:

| File | Written by | Content |
|---|---|---|
| `mult8.def` | `pnr.tcl`, `fix_via_stack.py` | the placed and routed block: die, rows, every cell position, every wire and via (after the repair of 8.5) |
| `mult8_route.def` | `pnr.tcl` | the same block as the router wrote it, before the repair |
| `mult8_pnr.v` | `pnr.tcl` | the netlist after P&R: the synthesized cells, the clock-tree and hold buffers, and the fillers |
| `route_drc.rpt` | `pnr.tcl` | rule violations left by the detailed router (empty when there are none) |
| `pnr.log` | `pnr.tcl` | the OpenROAD log, ending with the slack at the three corners and the number of route violations |
| `mult8.gds` | `def2gds.py` | the full mask layout: cell layouts from the package GDS, wires, vias and pin names |
| `mult8_typical.spef`, `mult8_best.spef`, `mult8_worst.spef` | `def2spef.py` | wire R and C of every net at the three RC corners (Chapter 11) |

OpenROAD writes no GDS itself: `def2gds.py` (KLayout Python module) puts the cell layouts of the package GDS
under the placed instances and adds the routed wires and vias with the layer numbers of the layer map, the
pin names on the text layers and a VDD/VSS label on the power ring. `def2spef.py` turns every routed segment
into a resistor and a capacitance with the per-µm values of the RC file, and every via into a resistor.

On a desktop PC the whole step takes a few minutes; most of it is detailed routing.

### 8.2 The script, stage by stage

```tcl
{{file:pnr.tcl}}
```

- **Read.** The OpenROAD copies of the technology and cell LEFs (8.3), the Liberty files of three corners
  (TT, SS 4.5 V 85 °C, FF 5.5 V −40 °C, named `tt`, `ss`, `ff`), the netlist, the constraints and the wire RC
  of the three RC corners (`openroad/etri05_rc_corners.tcl`: typical RC with TT, worst with SS, best with FF).
  OpenROAD up to 26Q2 sets up the corners with `define_corners`; newer releases (26Q4) replaced it with
  `define_scene`, and the script uses whichever the installed OpenROAD has.
- **Floorplan.** `initialize_floorplan` makes a square core for {{or_util}} % cell utilization out of rows of
  the `core` site (the cell height of the library), with {{or_core_space}} µm around it for the power ring.
  `make_tracks` lays the routing grid from the pitches in the tech LEF; `place_pins` spreads the 34 I/O pins
  over the boundary.
- **Power.** `pdngen` draws a MET2/MET3 ring around the core, MET1 rails along every row (on top of the
  cells' own VDD/VSS rails) running out to the ring, and horizontal MET3 straps across the core joined to the
  ring. There are no MET2 straps over the cells: their input pins are reached from MET2, and a MET2 strap would
  cover some of them.
- **Placement.** `global_placement` spreads the cells to shorten the wires, `repair_design` fixes slew and
  load limits with buffers, `detailed_placement` snaps every cell onto a legal site.
- **Clock tree.** `clock_tree_synthesis` builds a buffered tree from the `CLKBUFX*` cells so that every
  flip-flop sees the clock at nearly the same time. From here the clock is *propagated*: its real arrival
  time through the tree is used instead of an ideal edge.
- **Hold repair.** `repair_timing -hold` adds delay buffers where data arrives too early, at all three corners
  at once. The slow corner matters most here: its clock tree is slower, so a path from an input can be too
  fast for a flip-flop at SS even when it is fine at TT (the asynchronous reset `rst_n` is such a path).
- **Fillers.** `filler_placement` fills the empty sites with `FILLX*` so that the wells and rails are
  continuous.
- **Routing.** `global_route` assigns each net to a coarse grid; `detailed_route` draws the exact wires and
  vias on MET2 (vertical) and MET3 (horizontal). MET1 is left to the cells: the router reaches a pin with a
  VIA1 dropped onto the pin's MET1. The layer range is set once with `set_routing_layers`. OpenROAD 26Q2 and
  later take it from there and stop on the old `-bottom_routing_layer`/`-top_routing_layer` options of
  `detailed_route`; older releases still need those options (without them they also route on MET1), so the
  script passes them only to a `detailed_route` that accepts them.
- **Results.** The slacks are printed per corner (wires estimated from the global routes), then the DEF and
  the netlist are written.

### 8.3 Two LEF files made for OpenROAD

The detailed router (TritonRoute) needs three things the ETRI LEFs do not say in the form it expects. The
package therefore carries an OpenROAD copy of each LEF in `openroad/`; the originals in `lef/` are unchanged.
The numbers come from the ETRI LEF and the ETRI DRC rules, nothing is invented:

| File | Change | Why |
|---|---|---|
| `etri05_tech_openroad.lef` | the contact via rule on POLY1 is removed; one fixed via (`VIA1_C`, `VIA2_C`) is added per remaining via rule, built from the rule's own cut size and enclosures | TritonRoute routes only on metal layers and needs a single-cut via for each layer pair |
| `etri05_tech_openroad.lef` | VIA2 gets `SPACING 0.6 LAYER VIA1` (and the same with `SAMENET`) | ETRI rule 11.VIA2.S: VIA2 at least 0.6 µm from VIA1 and never stacked on it; the ETRI LEF does not carry this rule |
| `etri05_std_openroad.lef` | the cell blockages written as `LAYER VIA1 SPACING 0.6` (the contacts under MET1) become plain VIA1 blockages, each made 0.2 µm smaller on every side | ETRI rule 9.VIA1.S: VIA1 at least 0.6 µm from a contact. The router ignores the 0.6 written on the blockage and keeps its own 0.8 µm VIA1 spacing instead, which leaves some input pins without a legal via; 0.8 µm from the shrunk blockage is exactly 0.6 µm from the contact |

### 8.4 The result

| Item | Result |
|---|---|
| die | {{die_w}} µm × {{die_h}} µm, {{rows}} rows |
| placed components | {{components}}: {{ncells}} synthesized cells, {{or_clkbuf}} clock buffers, {{or_repair}} hold/repair buffers, {{or_fill}} fillers |
| signal nets | {{nets}}, routed on MET2 and MET3 |
| total routed wire | {{wire_len_mm}} mm, {{wire_c_pf}} pF (typical RC) |
| detailed-route violations | {{or_drt}} |
| slack in OpenROAD, TT (setup / hold) | {{or_setup_tt}} ns / {{or_hold_tt}} ns |
| slack in OpenROAD, SS (setup / hold) | {{or_setup_ss}} ns / {{or_hold_ss}} ns |
| slack in OpenROAD, FF (setup / hold) | {{or_setup_ff}} ns / {{or_hold_ff}} ns |

The end of `pnr.log` — the last detailed-routing pass and the summary lines printed by `pnr.tcl`:

```text
{{out:pnr_log}}
```

`Total wire length` is split per layer: all wiring is on MET2 and MET3; MET1 carries no wire, the router only
drops a VIA1 onto each pin. The up-via summary counts VIA1 (MET1 → MET2) and VIA2 (MET2 → MET3).
OpenROAD's slacks use wires estimated from the global routes; Chapter 11 recomputes them from the SPEF of the
exact routes with OpenSTA, which is the number to trust.

![The routed multiplier (mult8.gds, KLayout with the package layer file)](figures/mult8_layout.png)

The rows of cells run horizontally; the green active areas and red gates are the transistors, blue MET1 is
the cell wiring, magenta MET2 and teal MET3 are the signal wires; the MET2/MET3 ring and straps carry VDD and
VSS. A zoom into the middle:

![Zoom into the routed block](figures/mult8_zoom.png)

The DEF describes the same layout as text — die, rows, every placed cell and every routed wire:

```text
{{out:def}}
```

`DIEAREA` and coordinates are in 1/1000 µm. A `ROW` line gives its origin, orientation (N or FS, flipped)
and number of sites. Each component has its cell and position; each net lists its pins and the routed
segments (`MET2 ( x y ) ( * y2 )`: a vertical MET2 wire, `*` repeats the previous coordinate).

To look at the block in OpenROAD's own viewer: `$OPENROAD -gui`, then in its Tcl console
`read_lef …; read_def mult8.def` (the two LEF files of 8.3).

### 8.5 Repair after routing (`fix_via_stack.py`)

The OpenROAD detailed router can leave two kinds of error that its own report (`route_drc.rpt`) does not list
but the ETRI DRC rules forbid:

- a VIA2 that overlaps, or comes too close to, the VIA1 of the same net on a cell pin (rule 11.VIA2.S: VIA2 is
  never stacked on VIA1). It appears with OpenROAD 26Q2 and 26Q4 and, more rarely, with older releases;
- a notch narrower than the metal spacing inside the MET2 or MET3 of one net (seen with 26Q4: a short MET3 jog
  next to a VIA2).

`run.sh` therefore keeps the router's DEF as `mult8_route.def` and writes the repaired `mult8.def` with
`fix_via_stack.py` before the GDS and the SPEF files are made. The script builds the layout with `def2gds.py`,
moves the VIA2 (or the VIA1, which must stay on its pin) a short straight distance with a MET2/MET3 link back to
its old place, and fills each notch with a small patch. It keeps a change only if the layout around it gains no
spacing, notch or contact-clearance error and no short to another net. The rule values come from the OpenROAD
LEFs and the layer map. When there is nothing to repair, `mult8.def` is an exact copy of `mult8_route.def`; when
something cannot be repaired, the script stops `run.sh`. The repaired block is checked like any other in
Chapters 9 to 11, and the ETRI Calibre or Assura deck remains the final check.

## 9. DRC (magic)

### 9.1 One cell

```tcl
{{file:magic_nand2.tcl}}
```

```bash
magic -dnull -noconsole -rcfile ../../magic/etri05.magicrc magic_nand2.tcl > magic_nand2.log
```

DRC errors: {{drc_cell}}. `-dnull -noconsole` runs magic without a window; the rc file loads the package
technology and the cell library. To work with the window, start
`magic -rcfile ../../magic/etri05.magicrc NAND2X1` (type `see no boundary` to hide the outline layer):

![magic with NAND2X1: layer palette on the right, DRC status in the title bar](figures/gui_magic.png)

### 9.2 The whole block

```tcl
{{file:magic_block.tcl}}
```

```bash
magic -dnull -noconsole -rcfile ../../magic/etri05.magicrc magic_block.tcl > magic_block.log
```

DRC errors on the routed multiplier: {{drc_block}}. The same script extracts the block's transistors and
connections to `mult8_ext.spice` for LVS. The magic rules are a subset of the ETRI rules (widths, spacings,
enclosures); sign-off DRC uses the ETRI Calibre deck.

## 10. LVS (netgen)

### 10.1 One cell

```bash
netgen -batch lvs "NAND2X1.spice NAND2X1" "../../spice/etri05_12t.spice NAND2X1" ../../netgen/etri05_setup.tcl lvs_nand2.out
```

Result: {{lvs_cell}}. The layout netlist that magic extracted:

```spice
{{out:nand2_spice}}
```

Each `M` line is one transistor: drain, gate, source, body, model, width and length; `ad/as/pd/ps` are the
drain and source areas and perimeters measured from the layout. netgen matches these four transistors with
the schematic of NAND2X1.

### 10.2 The whole block

The netlist from P&R is Verilog without power pins, so it is first written as SPICE with VDD and VSS
connected:

```bash
python3 verilog2spice.py mult8_pnr.v ../../spice/etri05_12t.spice mult8 > mult8_pnr.spice
netgen -batch source netgen_block.tcl
```

```text
{{out:pnr_spice}}
```

```tcl
{{file:netgen_block.tcl}}
```

Two things are worth knowing. The filler cells are in the netlist but have no transistors; netgen flattens
them away ("Flattening unmatched subcell FILLX4 …" in the log is expected). And interchangeable inputs are
declared permutable: a few cells draw their series transistors in another order than the schematic, so netgen
may pair A with B inside the cell; this keeps the block comparison consistent. Result: {{lvs_block}}.

```text
{{out:lvs_block}}
```

The left column is the layout, the right the netlist: the same number of every cell, the same number of
devices and nets.

## 11. Wire parasitics and timing after layout

### 11.1 SPEF

```text
{{out:spef}}
```

The SPEF files come from `def2spef.py` (Chapter 8.1). The header gives the units (ns, pF, Ω). Each `*D_NET`
is one net with its total wire capacitance; `*CONN` lists the pins it connects (`*I` instance pins, `*P`
ports, with direction: `O` drives the net, `I` loads it), `*CAP` the capacitance at each node of the wire
tree and `*RES` the resistance between nodes (a wire segment or a via). Node names are `net:number`; a node
on a pin carries the pin's name. Pin capacitances are not in the file: they stay in the Liberty
(`PIN_CAP NONE`).

There is one file per RC corner of the ETRI metal stack (`openroad/etri05_rc_<corner>.tcl`): typical; best
(thicker metal, lower R, but higher above the substrate); worst (thinner metal, higher R, but closer to the
substrate). Because thickness and height move together, the capacitance changes much less between the
corners than the resistance does; the total wire C of the three files is in the table of 11.2.

### 11.2 Timing with the wires

```bash
for p in "tt typical" "ss_4p50v_85c worst" "ff_5p50v_m40c best"; do
  set -- $p
  LIB=../../lib/NSPL_0p5um_Digital_CMOS_2P3M_5V_V1p1_12T_std_$1.lib NETLIST=mult8_pnr.v SPEF=mult8_$2.spef \
    sta -no_splash -exit sta.tcl > sta_post_$1.rpt
done
```

| Corner / RC | Flip-flop setup slack (ns) | Flip-flop hold slack (ns) | Worst setup (ns) | Worst hold (ns) | Wire C (pF) |
|---|---|---|---|---|---|
{{rows:sta_post}}

The wires cost {{wire_cost}} ns of setup slack at TT. At the slow corner the multiplier would still run up to
about {{fmax_ss}} MHz. The critical path at TT, as OpenSTA reports it:

```text
{{out:sta_path}}
```

How to read it: each line is a pin on the path. `Cap` is the load the driving pin sees (cell inputs and wire,
pF), `Slew` the transition time there, `Delay` the time added by that cell or wire and `Time` the running
total. The path starts at a flip-flop's clock pin (`CLK` → `Q`), crosses the multiplier logic and ends at the
`D` pin of an output flip-flop. The second part gives the time the data is required: the next clock edge
minus the flip-flop's setup time. Slack = required − arrival.

## 12. A cell at transistor level (ngspice)

`inv_delay.sp` simulates INVX1 from its ETRI extracted netlist with the ETRI TT model, at one point of the
Liberty table ({{inv_slew}} ns input transition, {{inv_load}} pF load):

```spice
{{file:inv_delay.sp}}
```

```bash
ngspice -b inv_delay.sp > inv_delay.log
```

| | ngspice (ns) | Liberty TT (ns) | Difference |
|---|---|---|---|
| fall delay (tpHL) | {{tphl}} | {{lib_fall}} | {{d_fall}} |
| rise delay (tpLH) | {{tplh}} | {{lib_rise}} | {{d_rise}} |

![INVX1 input and output in ngspice](figures/inv_delay.png)

Delays are measured between the 50 % points of input and output, as in the Liberty file. The ETRI models are
HSPICE cards with ACM=2; ngspice has no ACM, so the schematic netlist `spice/etri05_12t.spice` gives the
junction areas and perimeters explicitly, and the extracted netlists already contain the junction
capacitances. `spice/tb/` has a functional testbench for every cell (`ngspice -b tb_NAND2X1_pex.sp`).

## 13. Looking at layouts (KLayout)

```bash
klayout -l ../../klayout/etri05.lyp mult8.gds
```

![KLayout with the routed multiplier: cell tree on the left, layer list with names on the right](figures/gui_klayout.png)

The layer list on the right comes from `etri05.lyp`: hide a layer by clicking it, show one alone with
right-click → "Show only selected". The cell tree on the left lists the library cells placed in the block.
`klayout_view.py` makes the pictures of this guide with the KLayout Python module (`python3 klayout_view.py`).

## 14. Troubleshooting

| Problem | Remedy |
|---|---|
| e-mail rejects the zip | Gmail and others block `.lib` files even inside a zip; share the zip as a file link |
| `netgen` cannot load `libtcl` | add the Tcl library folder to `LD_LIBRARY_PATH` |
| `sta: command not found` | OpenSTA is often not packaged; build it from source and set `STA` |
| OpenSTA reports a syntax error in a Yosys netlist | keep `splitnets` and `opt_clean -purge` before `write_verilog` (Chapter 5) |
| magic shows a black cell | the outline layer is drawn on top: `see no boundary` |
| magic cannot find a cell | start it with `-rcfile ../../magic/etri05.magicrc` |
| ngspice warns about `acm` | expected: the cards are HSPICE ACM=2; use the package netlists as shown |
| block LVS mismatch on decaps or on swapped inputs | use `netgen_block.tcl` as is (Chapter 10.2) |
| slack differs between two tools | compare the wire models first (none, SPEF, layer RC) |

## Appendix A. Cells

| Cell | Function (Liberty) | Area (µm²) |
|---|---|---|
{{rows:celllist}}

## Appendix B. Output of run.sh

```text
{{out:run_log}}
```

## Appendix C. Example files

Every source file of the example is printed in this guide. The same files, sorted by flow step, are in the
public repository under `examples/mult8/` and on every release as `ADLab_ETRI05_OpenFlow_guide_examples_v<version>.zip`
(https://github.com/j1-nam-seoultech/ADLab-ETRI05-OpenFlow/releases). In your package they are already side by side in `examples/mult8/`; `install.sh <package folder>`
copies the zip's files there (it fills the slew and load of `inv_delay.sp` from your TT Liberty).

| Folder | Files | Chapter |
|---|---|---|
| `rtl/` | `mult8.v`, `tb_mult8.v` | 3, 4 |
| `constraints/` | `mult8.sdc` | 7.1 |
| `synthesis/` | `synth.tcl` | 5 |
| `simulation/` | `gate_sim.ys`, `vcd_compare.py`, `inv_delay.sp` | 6, 12 |
| `timing/` | `sta.tcl` | 7, 11 |
| `pnr/` | `pnr.tcl`, `fix_via_stack.py`, `def2gds.py`, `def2spef.py` | 8 |
| `verification/` | `magic_nand2.tcl`, `magic_block.tcl`, `verilog2spice.py`, `netgen_block.tcl` | 9, 10 |
| `view/` | `klayout_view.py` | 13 |
| `.` | `run.sh`, `install.sh` | 1.2 |
