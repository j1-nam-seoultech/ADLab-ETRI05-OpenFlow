# ETRI 0.5 µm 12-track standard cells with open-source tools — user guide

{{pkg}} · {{date}}

This guide walks one small design, a 4-bit counter, through the open-source tools the package supports:
RTL simulation, synthesis, gate-level simulation and static timing with Yosys and OpenSTA, transistor-level
simulation of a cell with ngspice, layout DRC and extraction with magic, LVS with netgen, and layout views
in KLayout. Every command below was run on the package while this guide was built, and every number in it
comes from that run. The commands and files are in `examples/counter4/`; `run.sh` there runs them all.

## 1. What you need

| Tool | Used for | Checked with |
|---|---|---|
| Yosys | RTL and gate-level simulation, synthesis | {{v_yosys}} |
| OpenSTA (`sta`) | static timing | {{v_sta}} |
| ngspice | transistor-level simulation of cells | {{v_ngspice}} |
| magic 8.3 | layout, DRC, extraction | {{v_magic}} |
| netgen 1.5 | LVS | netgen 1.5 |
| KLayout Python module (`pip install klayout`) | layout pictures | {{v_klayout}} |
| Python 3 | small helper scripts | Python 3.9 or later |

The tools are found on `PATH`. To use other installs, set `YOSYS`, `STA`, `NGSPICE`, `MAGIC`, `NETGEN`
or `PYTHON` before running `run.sh`.

Unpack the package and go to the example:

```bash
unzip ETRI05_12T_openflow_v1.0.zip
cd ETRI05_12T_openflow_v1.0/examples/counter4
```

The package folders used here:

| Folder | Content |
|---|---|
| `lib/` | Liberty timing: the ETRI TT original and 25 PVT corners |
| `lef/`, `gds/` | abstract and full layout of the 38 cells |
| `verilog/` | functional models of the cells |
| `spice/` | ngspice netlists (schematic, ETRI PEX), corner models, cell testbenches |
| `magic/`, `netgen/` | magic technology file and cells, netgen LVS setup |
| `def/`, `openroad/` | a placed-and-routed example, wire RC settings for OpenROAD |
| `doc/` | databook and one datasheet per cell |

## 2. The design

`counter4.v` counts up when `en` is high, clears on `rst_n` low and raises `carry` at 15:

```verilog
{{file:counter4.v}}
```

`tb_counter4.v` drives it. Yosys simulates only synthesizable code, so the stimulus is a small circuit
rather than an `initial` block: it holds `en` low for one cycle (cycle 6).

```verilog
{{file:tb_counter4.v}}
```

## 3. RTL simulation (Yosys)

Yosys `sim` toggles the clock, holds the reset for the first cycle and writes a VCD waveform:

```bash
yosys -q -p "read_verilog counter4.v tb_counter4.v; prep -top tb_counter4; sim -clock clk -resetn rst_n -n 24 -vcd rtl.vcd"
```

Open `rtl.vcd` in any waveform viewer (for example GTKWave). The counter stops for one cycle while `en` is
low and `carry` is high while `q` = 15:

![RTL simulation of counter4](figures/rtl_waveform.png)

An event-driven simulator such as Icarus Verilog can run a classic testbench with `initial` blocks
instead; it was not available on the build machine, so it is not shown here.

## 4. Synthesis (Yosys)

`synth.tcl` maps the design onto the ETRI cells. `dfflibmap` picks flip-flops from the Liberty file, `abc`
the logic gates, `hilomap` the tie cells:

```tcl
{{file:synth.tcl}}
```

```bash
LIB=../../lib/NSPL_0p5um_Digital_CMOS_2P3M_5V_V1p1_12T_std_tt.lib yosys -c synth.tcl > synth.log
```

Result ({{ncells}} cells, {{area}} µm²):

| Cell | Count | Area (µm²) |
|---|---|---|
{{rows:cells}}

The flip-flops are DFFSRX1 because the counter has an asynchronous reset; their set inputs are tied high
with TIEHIX1. The netlist is written to `counter4.yosys.v`.

## 5. Gate-level simulation (Yosys)

The synthesized netlist is simulated with the same stimulus. `read_liberty` turns every cell's Liberty
function into a simulation model:

```text
{{file:gate_sim.ys}}
```

```bash
yosys -q -s gate_sim.ys
python3 vcd_compare.py rtl.vcd gate.vcd q carry
```

`vcd_compare.py` compares both waveforms at every rising clock edge: {{vcd_edges}} edges, {{vcd_result}}.

## 6. Static timing (OpenSTA)

`counter4.sdc` sets a 20 ns clock, 2 ns input and output delays, a 0.5 ns input transition and a 0.05 pF
load on the outputs:

```tcl
{{file:counter4.sdc}}
```

`sta.tcl` reads one Liberty corner (`LIB`), the netlist and the constraints, reports the worst paths and
then the flip-flop-to-flip-flop paths alone:

```tcl
{{file:sta.tcl}}
```

```bash
for c in tt ss_4p50v_85c ff_5p50v_m40c; do
  LIB=../../lib/NSPL_0p5um_Digital_CMOS_2P3M_5V_V1p1_12T_std_$c.lib sta -no_splash -exit sta.tcl > sta_$c.rpt
done
```

| Corner | Worst setup (ns) | Worst hold / removal (ns) | Flip-flop setup (ns) | Flip-flop hold (ns) |
|---|---|---|---|---|
{{rows:sta}}

All slacks are positive. The worst hold numbers come from the reset pin, and so does the worst setup
wherever it is smaller than the flip-flop setup: `rst_n` is an asynchronous input with a 2 ns input delay,
so OpenSTA checks its release against the clock (recovery and {{min_check}} checks of DFFSRX1). The
flip-flop-to-flip-flop hold paths have much more margin. At SS the cells are slower and the removal time is
longer, so the removal slack is smallest there.

This is a pre-layout analysis: wires are ideal. For post-layout timing, read wire parasitics with
`read_spef` after `read_sdc`; `examples/shift_reg_8bit/` does this with SPEF files for the typical, best and
worst RC corners. To use another of the 25 PVT corners, change the file name; the names are
`<process>_<voltage>v_<temperature>c` with process tt, ss, ff, sf or fs, voltage 4p50, 5p00 or 5p50 and
temperature m40, 27 or 85.

## 7. Cell simulation (ngspice)

`inv_delay.sp` simulates INVX1 from its ETRI extracted netlist with the ETRI TT model, at {{inv_slew}} ns input
slew and {{inv_load}} pF load — a point of the Liberty table:

```spice
{{file:inv_delay.sp}}
```

```bash
ngspice -b inv_delay.sp > inv_delay.log
```

| | ngspice (ns) | Liberty TT (ns) | Difference |
|---|---|---|---|
| Fall delay (tpHL) | {{tphl}} | {{lib_fall}} | {{d_fall}} |
| Rise delay (tpLH) | {{tplh}} | {{lib_rise}} | {{d_rise}} |

![INVX1 input and output in ngspice](figures/inv_delay.png)

The ETRI models are HSPICE cards with ACM=2. ngspice has no ACM, so the schematic netlist
`spice/etri05_12t.spice` carries the junction areas and perimeters explicitly; the PEX netlists already
contain the junction capacitances. `spice/tb/` has a functional testbench for every cell, for example:

```bash
cd ../../spice/tb && ngspice -b tb_NAND2X1_pex.sp
```

## 8. Layout DRC and extraction (magic)

`magic_nand2.tcl` loads NAND2X1 with the package technology, runs DRC and extracts a SPICE netlist:

```tcl
{{file:magic_nand2.tcl}}
```

```bash
magic -dnull -noconsole -rcfile ../../magic/etri05.magicrc magic_nand2.tcl > magic.log
```

DRC errors: {{drc}}. The extracted netlist is `NAND2X1.spice`. To work interactively, start
`magic -rcfile ../../magic/etri05.magicrc NAND2X1`. The magic DRC implements a subset of the ETRI rules
(width, spacing, enclosure); sign-off DRC uses the ETRI Calibre deck.

![NAND2X1 layout (KLayout view of the package GDS)](figures/nand2x1.png)

## 9. LVS (netgen)

netgen compares the extracted netlist with the schematic netlist of the package:

```bash
netgen -batch lvs "NAND2X1.spice NAND2X1" "../../spice/etri05_12t.spice NAND2X1" ../../netgen/etri05_setup.tcl lvs.out
```

Result: {{lvs_text}}. Five cells (NOR2X1, AOI21X1, OAI21X1, OAI22X1, TBUFX2) differ from the schematic only
in the order of series transistors or in split gates; the ETRI Calibre deck accepts them with gate
recognition, netgen reports them.

## 10. Layout views (KLayout)

`klayout_view.py` uses the KLayout Python module to draw the NAND2X1 cell and the placed-and-routed example
of the package (`def/shift_reg_8bit.def` with the LEF files and the cell GDS):

```bash
python3 klayout_view.py
```

![Placed-and-routed example from DEF](figures/def_example.png)

To place and route your own design with OpenROAD, use the package LEF files and the wire RC settings in
`openroad/etri05_rc_<corner>.tcl` (from the ETRI metal-stack data, typical / best / worst). OpenROAD was
not available on the build machine; Appendix B lists the usual commands, which are not verified here.

## 11. Troubleshooting

| Problem | Remedy |
|---|---|
| E-mail rejects the zip | Gmail and others block `.lib` files even inside a zip. Share the zip through a file link instead. |
| `netgen` cannot load `libtcl` | Add the Tcl library folder to `LD_LIBRARY_PATH`. |
| `sta: command not found` | OpenSTA is often not packaged; build it from the OpenSTA sources and set `STA`. |
| magic cannot find the cells | Start magic with `-rcfile ../../magic/etri05.magicrc`; it loads the technology and adds `magic/mag` to the path. |
| ngspice warnings about `acm` | Expected: the cards are HSPICE ACM=2. Use `spice/etri05_12t.spice` or the PEX netlists as shown above. |
| Slack differs between two tools | Compare wire models first: ideal wires, SPEF, or layer RC. |

## Appendix A. Cells

| Cell | Function (Liberty) | Area (µm²) |
|---|---|---|
{{rows:celllist}}

## Appendix B. OpenROAD outline (not verified)

```tcl
read_lef ../../lef/NSPL_0p5um_Digital_CMOS_2P3M_5V_V1p1_12T_tech.lef
read_lef ../../lef/NSPL_0p5um_Digital_CMOS_2P3M_5V_V1p1_12T_std.lef
read_liberty ../../lib/NSPL_0p5um_Digital_CMOS_2P3M_5V_V1p1_12T_std_tt.lib
read_verilog counter4.yosys.v
link_design counter4
read_sdc counter4.sdc
source ../../openroad/etri05_rc_typical.tcl
initialize_floorplan -utilization 50 -site core
place_pins -hor_layers MET3 -ver_layers MET2
global_placement
detailed_placement
global_route
detailed_route
estimate_parasitics -global_routing
report_checks
```

The site (`core`) and the routing directions (MET2 vertical, MET3 horizontal) are taken from the tech LEF.
