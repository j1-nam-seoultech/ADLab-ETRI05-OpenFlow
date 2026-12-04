"""User-guide example: an 8 x 8 multiplier taken from RTL to a routed, checked layout.

write_example()   examples/mult8/: sources, step scripts (OpenROAD pnr.tcl, def2gds.py, def2spef.py, ...), run.sh
run_example()     runs run.sh in the package as a user would and parses every result
figures()         figures for the guide (waveforms, layouts with layer names, GUI screenshots, delay curves)
excerpts()        short, real excerpts of the result files that the guide explains line by line
values()          every number / excerpt the templates need
"""
from __future__ import annotations

import json
import os
import re
import shutil
from pathlib import Path

from ofp_common import TOOLS, run

EX = "mult8"
TOP = "mult8"
CLOCK_NS = 50

FILES = {
    "mult8.v": """// 8 x 8 unsigned multiplier with registered inputs and output
// a, b are captured on a rising clock edge; p = a * b appears one clock later.
module mult8 (input clk, input rst_n, input [7:0] a, input [7:0] b, output reg [15:0] p);
  reg [7:0] ra, rb;
  always @(posedge clk or negedge rst_n)
    if (!rst_n) begin
      ra <= 8'd0; rb <= 8'd0; p <= 16'd0;
    end else begin
      ra <= a; rb <= b;
      p  <= ra * rb;
    end
endmodule
""",
    "tb_mult8.v": """// Self-checking stimulus for Yosys "sim": a 16-bit LFSR drives a and b; a reference product,
// delayed like the design, is compared with p every cycle. err counts mismatches.
module tb_mult8 (input clk, input rst_n, output [7:0] a, output [7:0] b, output [15:0] p,
                 output [15:0] expect, output ok, output [7:0] err);
  reg [15:0] lfsr;
  reg [15:0] e1, e2;
  reg [1:0] valid;
  reg [7:0] nerr;
  wire fb = lfsr[15] ^ lfsr[13] ^ lfsr[12] ^ lfsr[10];
  assign a = lfsr[7:0];
  assign b = lfsr[15:8];
  always @(posedge clk or negedge rst_n)
    if (!rst_n) begin
      lfsr <= 16'hACE1; e1 <= 16'd0; e2 <= 16'd0; valid <= 2'd0; nerr <= 8'd0;
    end else begin
      lfsr <= {lfsr[14:0], fb};
      e1 <= a * b;
      e2 <= e1;
      valid <= {valid[0], 1'b1};
      if (valid[1] && p != e2) nerr <= nerr + 8'd1;
    end
  assign expect = e2;
  assign ok = valid[1] && (nerr == 8'd0);
  assign err = nerr;
  mult8 dut (.clk(clk), .rst_n(rst_n), .a(a), .b(b), .p(p));
endmodule
""",
    "mult8.sdc": """# 50 ns clock (20 MHz); inputs arrive 5 ns after the clock, outputs are needed 5 ns before the next one
create_clock -name clk -period 50 [get_ports clk]
set_input_delay  5 -clock clk [get_ports {a[*] b[*] rst_n}]
set_output_delay 5 -clock clk [get_ports {p[*]}]
set_input_transition 0.5 [all_inputs]
set_load 0.05 [all_outputs]
""",
    "synth.tcl": """# Yosys: map mult8 onto the ETRI 12T cells (LIB = Liberty file)
yosys -import
set LIB $::env(LIB)
read_verilog mult8.v
synth -top mult8 -flatten
dfflibmap -liberty $LIB
abc -liberty $LIB -D 50000
opt_clean
hilomap -singleton -hicell TIEHIX1 Y -locell TIELOX1 Y
setundef -zero
splitnets
opt_clean -purge
stat -liberty $LIB
write_verilog -noattr -noexpr mult8.yosys.v
""",
    "gate_sim.ys": """# Yosys: simulate the synthesized gate netlist; cell behaviour comes from the Liberty functions
read_liberty -ignore_miss_func ../../lib/NSPL_0p5um_Digital_CMOS_2P3M_5V_V1p1_12T_std_tt.lib
read_verilog mult8.yosys.v tb_mult8.v
hierarchy -top tb_mult8
proc
flatten
sim -clock clk -resetn rst_n -n 40 -vcd gate.vcd
""",
    "sta.tcl": """# OpenSTA: one Liberty corner (LIB), a netlist (NETLIST) and, after layout, wire parasitics (SPEF)
read_liberty $::env(LIB)
read_verilog $::env(NETLIST)
link_design mult8
read_sdc mult8.sdc
# after layout: wire parasitics, and the clock arrives through the clock tree (propagated, not ideal)
if {[info exists ::env(SPEF)] && $::env(SPEF) ne ""} {
  read_spef $::env(SPEF)
  set_propagated_clock [all_clocks]
}
# 1) the critical flip-flop-to-flip-flop path (the multiplier itself)
report_checks -path_delay max -from [all_registers -clock_pins] -to [all_registers -data_pins] -fields {slew cap fanout} -digits 3
# 2) worst path of every path group (incl. inputs, outputs and the asynchronous reset), setup and hold
report_checks -path_delay max -digits 3
report_checks -path_delay min -digits 3
puts "worst setup slack [format %.3f [worst_slack -max]]"
puts "worst hold slack [format %.3f [worst_slack -min]]"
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
    "magic_nand2.tcl": """# magic (batch): DRC and extraction of the NAND2X1 cell with the package technology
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
    "magic_block.tcl": """# magic (batch): read the routed mult8 GDS, run DRC on the whole block, extract it for LVS
gds read mult8.gds
load mult8
select top cell
drc check
drc catchup
puts "DRC errors: [drc listall count total]"
extract all
ext2spice lvs
ext2spice -o mult8_ext.spice
quit -noprompt
""",
    "verilog2spice.py": r'''#!/usr/bin/env python3
"""Write a structural Verilog netlist of standard cells as a SPICE netlist with VDD / VSS connected,
using the cell pin order of the package SPICE library (for LVS: the Verilog netlist has no power pins).
usage: python3 verilog2spice.py <netlist.v> <cells.spice> <top> > out.spice"""
import re
import sys

vfile, lib, top = sys.argv[1:4]
order = {}
for line in open(lib, encoding="utf-8", errors="replace"):
    t = line.split()
    if t and t[0].lower() == ".subckt":
        order[t[1]] = t[2:]
text = re.sub(r"//.*", "", open(vfile, encoding="utf-8").read())
mod = re.search(r"module\s+" + re.escape(top) + r"\s*\((.*?)\);(.*?)endmodule", text, re.S)
body = mod.group(2)
widths = {}
for kind, rng, names in re.findall(r"\b(input|output|inout)\s*(\[\s*\d+\s*:\s*\d+\s*\])?\s*([^;]+);", body):
    for n in names.replace(" ", "").split(","):
        if rng:
            hi, lo = map(int, re.findall(r"\d+", rng))
            widths[n] = [f"{n}[{i}]" for i in range(min(hi, lo), max(hi, lo) + 1)]
        else:
            widths[n] = [n]
ports = [b for n in [x.strip() for x in mod.group(1).split(",")] for b in widths.get(n, [n])]


def net(n):
    n = n.strip()
    return n[1:].strip() if n.startswith("\\") else n


print(f"* {top}: from {vfile}, power pins VDD / VSS added")
print(f".subckt {top} {' '.join(ports)} VDD VSS")
for cell, inst, conns in re.findall(r"^\s*(\w+)\s+(\\?\S+)\s*\((.*?)\);", body, re.S | re.M):
    if cell not in order:
        continue
    pins = dict((p, net(n)) for p, n in re.findall(r"\.(\w+)\s*\(\s*([^()]*?)\s*\)", conns))
    pins.setdefault("VDD", "VDD")
    pins.setdefault("VSS", "VSS")
    print(f"X{net(inst)} " + " ".join(pins.get(p, "NC_" + p) for p in order[cell]) + f" {cell}")
print(".ends")
''',
    "pnr.tcl": r'''# OpenROAD: floorplan, power grid, placement, clock tree, routing for mult8 (run: openroad -no_init -exit pnr.tcl)
set P ../..
set L $P/lib/NSPL_0p5um_Digital_CMOS_2P3M_5V_V1p1_12T_std
set_thread_count 4

# read: OpenROAD copies of the LEFs (see the guide, 8.3), three timing corners, netlist, constraints, wire RC
read_lef $P/openroad/etri05_tech_openroad.lef
read_lef $P/openroad/etri05_std_openroad.lef
define_corners tt ss ff
read_liberty -corner tt ${L}_tt.lib
read_liberty -corner ss ${L}_ss_4p50v_85c.lib
read_liberty -corner ff ${L}_ff_5p50v_m40c.lib
read_verilog mult8.yosys.v
link_design mult8
read_sdc mult8.sdc
source $P/openroad/etri05_rc_corners.tcl

# floorplan: rows of the 'core' site, routing tracks, I/O pins on the boundary
initialize_floorplan -utilization 55 -aspect_ratio 1.0 -core_space 24 -site core
make_tracks
place_pins -hor_layers MET3 -ver_layers MET2

# power: MET1 rails on the cell rows, a MET2/MET3 ring, horizontal MET3 straps across the ring
add_global_connection -net VDD -pin_pattern {^VDD$} -power
add_global_connection -net VSS -pin_pattern {^VSS$} -ground
set_voltage_domain -name CORE -power VDD -ground VSS
define_pdn_grid -name core -voltage_domains CORE
add_pdn_ring -grid core -layers {MET3 MET2} -widths {6 6} -spacings {3 3} -core_offsets {4 4}
add_pdn_stripe -grid core -layer MET1 -width 2 -followpins -extend_to_core_ring
add_pdn_stripe -grid core -layer MET3 -width 6 -pitch 120 -offset 60 -extend_to_core_ring
add_pdn_connect -grid core -layers {MET1 MET2}
add_pdn_connect -grid core -layers {MET2 MET3}
pdngen

# placement and electrical repair (slew, load, fanout)
global_placement -density 0.6
estimate_parasitics -placement
repair_design
detailed_placement

# clock tree, then hold repair at all three corners. Newer OpenROAD takes the range of its buffer
# characterization from Liberty max_transition only (else error CTS-0107); the ETRI Liberty has none, so pass
# the largest input transition and the max_capacitance of the root buffer from the TT Liberty (in s and F)
if {[info commands configure_cts_characterization] ne ""} {
  set f [open ${L}_tt.lib]; set t [read $f]; close $f
  regexp -indices {cell\s*\(\s*"?CLKBUFX4"?\s*\)} $t b
  set c [string range $t [lindex $b 1] [string first "\n  cell(" $t [lindex $b 1]]]
  set s 0; set cap 0
  foreach {- i} [regexp -all -inline {index_1\s*\(\s*"([^"]*)"} $c] { foreach v [split $i ,] { set s [expr {max($s, $v)}] } }
  foreach {- v} [regexp -all -inline {max_capacitance\s*:\s*([\d.eE+-]+)} $c] { set cap [expr {max($cap, $v)}] }
  configure_cts_characterization -max_slew [expr {$s * 1e-9}] -max_cap [expr {$cap * 1e-12}]
}
clock_tree_synthesis -root_buf CLKBUFX4 -buf_list {CLKBUFX1 CLKBUFX2 CLKBUFX4}
set_propagated_clock [all_clocks]
estimate_parasitics -placement
repair_timing -hold
detailed_placement
filler_placement {FILLX4 FILLX3 FILLX2 FILLX1}
check_placement

# routing on MET2 (vertical) and MET3 (horizontal); MET1 stays inside the cells
set_routing_layers -signal MET2-MET3 -clock MET2-MET3
global_route
detailed_route -output_drc route_drc.rpt -bottom_routing_layer MET2 -top_routing_layer MET3 -verbose 1

# results
estimate_parasitics -global_routing
foreach c {tt ss ff} {
  puts "corner $c: worst setup slack [format %.3f [worst_slack -max -corner $c]], worst hold slack [format %.3f [worst_slack -min -corner $c]]"
}
puts "route violations [llength [regexp -all -inline {violation type} [read [open route_drc.rpt]]]]"
write_def mult8.def
write_verilog mult8_pnr.v
''',
    "def2gds.py": r'''#!/usr/bin/env python3
"""Write the routed DEF as GDS with the KLayout Python module (pip install klayout): routing and vias from the
DEF, cell layouts from the package GDS, layer numbers from the package layer map.
usage: python3 def2gds.py <block.def> <tech.lef> <cells.lef> <cells.gds> <layermap> <top> <out.gds>"""
import re
import sys
import klayout.db as db

dfile, tlef, clef, cgds, lmap, top, out = sys.argv[1:8]
nums = {}
for line in open(lmap, encoding="utf-8", errors="replace"):
    t = line.split()
    if len(t) >= 4 and t[1] == "drawing":
        nums[t[0]] = (int(t[2]), int(t[3]))
# KLayout LEF/DEF map file: every purpose of a routing or cut layer (wires, special wires, pins, vias)
# goes to that layer's drawing layer, pin names to its text layer; obstructions and outlines are not written
mapfile = out + ".map"
with open(mapfile, "w") as f:
    for name in ("MET1", "VIA1", "MET2", "VIA2", "MET3"):
        ln, dt = nums[name]
        f.write(f"{name} NET,SPNET,PIN,LEFPIN,VIA,FILL {ln} {dt}\n")
    for name in ("MET1", "MET2", "MET3"):          # pin names on the text layers magic reads as ports
        if name + "TXT" in nums:
            f.write(f"NAME {name}/PIN {nums[name + 'TXT'][0]} {nums[name + 'TXT'][1]}\n")
opt = db.LoadLayoutOptions()
cfg = opt.lefdef_config
cfg.lef_files = [tlef, clef]
cfg.macro_layout_files = [cgds]
cfg.map_file = mapfile
cfg.create_other_layers = False
cfg.produce_obstructions = False
cfg.produce_blockages = False
cfg.produce_cell_outlines = False
cfg.produce_labels = True
cfg.produce_pin_names = True
cfg.produce_net_names = False
cfg.read_lef_with_def = False
cfg.macro_resolution_mode = 2          # always take the cell layout from the GDS
ly = db.Layout()
ly.read(dfile, opt)
blk = ly.top_cells()[0]
blk.name = top
# power nets have no DEF pin: label VDD and VSS on the middle of their first MET2/MET3 power wire
dtext = open(dfile, encoding="utf-8").read()
unit = float(re.search(r"UNITS DISTANCE MICRONS (\d+)", dtext).group(1))
spec = re.search(r"\nSPECIALNETS.*?\nEND SPECIALNETS", dtext, re.S)
for name, body in re.findall(r"\n\s*- (\S+) .*?\+ USE (?:POWER|GROUND)(.*?)(?=\n\s*- |\Z)", spec.group(0) if spec else "", re.S):
    m = re.search(r"(MET[23]) \d+ \+ SHAPE \w+ \( (-?\d+) (-?\d+) \) \( (\*|-?\d+) (\*|-?\d+) \)", body)
    if m and m.group(1) + "TXT" in nums:
        x1, y1 = int(m.group(2)), int(m.group(3))
        x2 = x1 if m.group(4) == "*" else int(m.group(4))
        y2 = y1 if m.group(5) == "*" else int(m.group(5))
        li = ly.layer(*nums[m.group(1) + "TXT"])
        blk.shapes(li).insert(db.DText(name, db.DTrans(db.DVector((x1 + x2) / 2 / unit, (y1 + y2) / 2 / unit))))
ly.write(out)
print(f"{out}: {ly.cells()} cells, top {blk.name}, bbox {blk.dbbox()}")
''',
    "def2spef.py": r'''#!/usr/bin/env python3
"""Wire parasitics of a routed DEF as SPEF, from the per-layer RC of an OpenROAD RC file.

Every routed segment of a signal net becomes a resistor (R per um x length) with its capacitance (C per um x
length) split half to each end; every via is a resistor (R per cut).  Cell pins are joined to the via that
lands inside them, block ports to the wire that touches them.  Pin capacitance stays in the Liberty
(*DESIGN_FLOW PIN_CAP NONE).

usage: python3 def2spef.py <block.def> <cells.lef> <etri05_rc_<corner>.tcl> <out.spef>
"""
import re
import sys
from collections import defaultdict

dfile, lef, rcfile, out = sys.argv[1:5]

# ---- per-layer RC (kohm/um, pF/um; vias kohm per cut) from set_layer_rc lines
rc = {}
for m in re.finditer(r"set_layer_rc -(layer|via) (\w+) -resistance ([\d.eE+-]+)(?: -capacitance ([\d.eE+-]+))?",
                     open(rcfile, encoding="utf-8").read()):
    rc[m.group(2)] = (float(m.group(3)) * 1000.0, float(m.group(4) or 0.0))      # ohm, pF

# ---- cell pins (MET1 rectangles, direction) and sizes from the cell LEF
cells = {}
text = open(lef, encoding="utf-8", errors="replace").read()
for m in re.finditer(r"\nMACRO (\w+)(.*?)\nEND \1", text, re.S):
    body = m.group(2)
    size = re.search(r"SIZE ([\d.]+) BY ([\d.]+)", body)
    pins = {}
    for p in re.finditer(r"\n\s*PIN (\w+)(.*?)\n\s*END \1", body, re.S):
        d = re.search(r"DIRECTION (\w+)", p.group(2))
        rects = [tuple(float(v) for v in r) for r in
                 re.findall(r"RECT ([-\d.]+) ([-\d.]+) ([-\d.]+) ([-\d.]+)", p.group(2))]
        pins[p.group(1)] = (d.group(1) if d else "INOUT", rects)
    cells[m.group(1)] = (float(size.group(1)), float(size.group(2)), pins)

dtext = open(dfile, encoding="utf-8").read()
unit = float(re.search(r"UNITS DISTANCE MICRONS (\d+)", dtext).group(1))
design = re.search(r"\nDESIGN (\S+)", dtext).group(1)
comps = {}
for m in re.finditer(r"\n\s*- (\S+) (\w+) .*?\+ (?:PLACED|FIXED) \( (-?\d+) (-?\d+) \) (\w+)",
                     re.search(r"\nCOMPONENTS.*?\nEND COMPONENTS", dtext, re.S).group(0)):
    comps[m.group(1)] = (m.group(2), int(m.group(3)) / unit, int(m.group(4)) / unit, m.group(5))
ports = {}
for m in re.finditer(r"\n\s*- (\S+) \+ NET \S+ \+ DIRECTION (\w+).*?\+ LAYER (\w+) .*?\+ (?:PLACED|FIXED) "
                     r"\( (-?\d+) (-?\d+) \)", re.search(r"\nPINS.*?\nEND PINS", dtext, re.S).group(0), re.S):
    ports[m.group(1)] = (m.group(2), m.group(3), int(m.group(4)) / unit, int(m.group(5)) / unit)


def pin_rects(inst, pin):
    cell, x, y, orient = comps[inst]
    w, h, pins = cells[cell]
    out_r = []
    for x1, y1, x2, y2 in pins[pin][1]:
        xs = (x1, x2) if orient in ("N", "FS") else (w - x2, w - x1)
        ys = (y1, y2) if orient in ("N", "FN") else (h - y2, h - y1)
        out_r.append((x + xs[0], y + ys[0], x + xs[1], y + ys[1]))
    return out_r


def esc(name):
    return name if "\\" in name or name in ports else name.replace("[", "\\[").replace("]", "\\]")


via_layers = {"VIA1": ("MET1", "MET2"), "VIA2": ("MET2", "MET3")}
lines = ['*SPEF "IEEE 1481-1998"', f'*DESIGN "{design}"', '*DATE "def2spef"', '*VENDOR "ADLab ETRI05 OpenFlow"',
         f'*PROGRAM "def2spef.py ({rcfile.split("/")[-1]})"', '*VERSION "1"', '*DESIGN_FLOW "PIN_CAP NONE"',
         '*DIVIDER /', '*DELIMITER :', '*BUS_DELIMITER [ ]', '*T_UNIT 1 NS', '*C_UNIT 1 PF', '*R_UNIT 1 OHM',
         '*L_UNIT 1 HENRY', '', '*PORTS']
for name, (direction, _l, _x, _y) in ports.items():
    if name not in ("VDD", "VSS"):
        lines.append(f"{name} {direction[0]}")
nets_txt = re.search(r"\nNETS.*?\nEND NETS", dtext, re.S).group(0)
n_nets, ties, total_c = 0, 0, 0.0
for m in re.finditer(r"\n\s*- (\S+)((?: \( [^)]* \))*)(.*?);", nets_txt, re.S):
    net, conns, route = m.group(1), m.group(2), m.group(3)
    if "+ USE POWER" in route or "+ USE GROUND" in route:
        continue
    terms = re.findall(r"\( (\S+) (\S+) \)", conns)
    if len(terms) < 2:
        continue
    segs, vias = [], []
    for stmt in re.split(r"\+ ROUTED |\n\s*NEW ", route)[1:]:
        lay = stmt.split()[0]
        pts, last = [], None
        for x, y in re.findall(r"\( (\S+) (\S+)(?: \S+)? \)", stmt):
            px = last[0] if x == "*" else int(x) / unit
            py = last[1] if y == "*" else int(y) / unit
            last = (px, py)
            pts.append(last)
        if "RECT" in stmt:
            continue
        for a, b in zip(pts, pts[1:]):
            segs.append((lay, a, b))
        v = re.search(r"\) (\w+)\s*$", stmt.strip())
        if v and pts:
            cut = "VIA1" if "VIA1" in v.group(1) else "VIA2" if "VIA2" in v.group(1) else None
            if cut:
                vias.append((cut, pts[-1]))
    # nodes: (layer, x, y); split segments at every point that lies on them
    points = defaultdict(set)
    for lay, a, b in segs:
        points[lay] |= {a, b}
    for cut, p in vias:
        for lay in via_layers[cut]:
            points[lay].add(p)
    edges = []      # (node a, node b, R ohm, C pF)
    for lay, a, b in segs:
        on = [p for p in points[lay] if min(a[0], b[0]) - 1e-6 <= p[0] <= max(a[0], b[0]) + 1e-6
              and min(a[1], b[1]) - 1e-6 <= p[1] <= max(a[1], b[1]) + 1e-6]
        on.sort(key=lambda p: abs(p[0] - a[0]) + abs(p[1] - a[1]))
        r_um, c_um = rc.get(lay, (0.0, 0.0))
        for p, q in zip(on, on[1:]):
            length = abs(q[0] - p[0]) + abs(q[1] - p[1])
            if length > 0:
                edges.append(((lay,) + p, (lay,) + q, r_um * length, c_um * length))
    for cut, p in vias:
        lo, hi = via_layers[cut]
        edges.append(((lo,) + p, (hi,) + p, rc.get(cut, (0.0, 0.0))[0], 0.0))
    nodes = {e[0] for e in edges} | {e[1] for e in edges}
    # terminals
    names, joins = {}, []
    conn = []
    for inst, pin in terms:
        if inst == "PIN":
            direction, lay, x, y = ports[pin]
            cand = [nd for nd in nodes if nd[0] == lay] or list(nodes)
            node = min(cand, key=lambda nd: abs(nd[1] - x) + abs(nd[2] - y)) if cand else None
            conn.append((f"*P {esc(pin)} {'I' if direction == 'INPUT' else 'O'}", esc(pin), node))
            continue
        cell = comps[inst][0]
        direction = cells[cell][2][pin][0]
        rects = pin_rects(inst, pin)
        inside = [nd for nd in nodes if nd[0] == "MET1" and any(
            r[0] - 1e-6 <= nd[1] <= r[2] + 1e-6 and r[1] - 1e-6 <= nd[2] <= r[3] + 1e-6 for r in rects)]
        if inside:
            node = inside[0]
        else:        # no via inside the pin: tie to the nearest wire point (counted)
            cx = sum((r[0] + r[2]) / 2 for r in rects) / len(rects)
            cy = sum((r[1] + r[3]) / 2 for r in rects) / len(rects)
            node = min(nodes, key=lambda nd: abs(nd[1] - cx) + abs(nd[2] - cy)) if nodes else None
            ties += 1
        term = f"{esc(inst)}:{pin}"
        conn.append((f"*I {term} {'O' if direction == 'OUTPUT' else 'I'}", term, node))
    for _t, term, node in conn:
        if node is None:
            continue
        if node in names:
            joins.append((names[node], term))
        else:
            names[node] = term
    ids = {}

    def label(nd):
        if nd in names:
            return names[nd]
        ids.setdefault(nd, len(ids) + 1)
        return f"{esc(net)}:{ids[nd]}"

    caps = defaultdict(float)
    for a, b, _r, c in edges:
        caps[a] += c / 2
        caps[b] += c / 2
    cnet = sum(caps.values())
    total_c += cnet
    n_nets += 1
    lines += ["", f"*D_NET {esc(net)} {cnet:.6g}", "*CONN"] + [t for t, _n, _nd in conn] + ["*CAP"]
    lines += [f"{i} {label(nd)} {c:.6g}" for i, (nd, c) in enumerate(((nd, c) for nd, c in sorted(caps.items()) if c > 0), 1)]
    lines.append("*RES")
    res = [(label(a), label(b), r) for a, b, r, _c in edges] + [(a, b, 0.0) for a, b in joins]
    lines += [f"{i} {a} {b} {r:.6g}" for i, (a, b, r) in enumerate(res, 1)]
    lines.append("*END")
open(out, "w", encoding="utf-8").write("\n".join(lines) + "\n")
print(f"{out}: {n_nets} nets, total wire C {total_c:.3f} pF, pins without a via inside: {ties}")
''',
    "netgen_block.tcl": """# netgen: layout netlist of the routed block vs the routed gate netlist (cells from the package SPICE)
# mult8_pnr.spice is mult8_pnr.v with the power pins connected (verilog2spice.py); the filler cells in it have
# no devices and are flattened away by netgen
set lay [readnet spice mult8_ext.spice]
set sch [readnet spice ../../spice/etri05_12t.spice]
readnet spice mult8_pnr.spice $sch
# logically interchangeable inputs: some cells draw their series stacks in another order than the
# schematic, so netgen may pair A with B inside the cell; declaring the inputs permutable keeps the block level
# comparison consistent
foreach {cell groups} {NAND2X1 {{A B}} NOR2X1 {{A B}} AND2X1 {{A B}} OR2X1 {{A B}} XOR2X1 {{A B}} XNOR2X1 {{A B}}
                       NAND3X1 {{A B C}} NOR3X1 {{A B C}} AOI21X1 {{A B}} OAI21X1 {{A B}}
                       AOI22X1 {{A B} {C D}} OAI22X1 {{A B} {C D}}} {
  foreach g $groups {
    foreach p [lrange $g 1 end] {
      foreach f [list $lay $sch] { catch {permute "$cell $f" [lindex $g 0] $p} }
    }
  }
}
lvs "$lay mult8" "$sch mult8" ../../netgen/etri05_setup.tcl lvs_block.out
""",
}

RUN_SH = """#!/bin/bash
# User-guide walk-through for the 8 x 8 multiplier: every step of the guide, in order.
# Tools from PATH, or YOSYS / STA / NGSPICE / MAGIC / NETGEN / OPENROAD / PYTHON.
set -e
cd "$(dirname "$0")"
YOSYS=${YOSYS:-yosys}; STA=${STA:-sta}; NGSPICE=${NGSPICE:-ngspice}
MAGIC=${MAGIC:-magic}; NETGEN=${NETGEN:-netgen}; OPENROAD=${OPENROAD:-openroad}; PYTHON=${PYTHON:-python3}
G=../../gds/NSPL_0p5um_Digital_CMOS_2P3M_5V_V1p1_12T_std
L=../../lib/NSPL_0p5um_Digital_CMOS_2P3M_5V_V1p1_12T_std
RC=../../magic/etri05.magicrc
echo "== 1 RTL simulation (Yosys sim)"
$YOSYS -q -p "read_verilog mult8.v tb_mult8.v; prep -top tb_mult8; sim -clock clk -resetn rst_n -n 40 -vcd rtl.vcd"
echo "== 2 synthesis (Yosys)"
LIB=${L}_tt.lib $YOSYS -c synth.tcl > synth.log
grep -E "Chip area|cells$" synth.log | tail -2
echo "== 3 gate-level simulation (Yosys sim)"
$YOSYS -q -s gate_sim.ys
$PYTHON vcd_compare.py rtl.vcd gate.vcd p ok err
echo "== 4 static timing before layout (OpenSTA): TT, SS, FF"
for c in tt ss_4p50v_85c ff_5p50v_m40c; do
  LIB=${L}_$c.lib NETLIST=mult8.yosys.v SPEF= $STA -no_splash -exit sta.tcl > sta_pre_$c.rpt
  echo "$c $(grep -E '^(worst|reg-to-reg)' sta_pre_$c.rpt | tr '\\n' ' ')"
done
echo "== 5 cell simulation (ngspice)"
$NGSPICE -b inv_delay.sp > inv_delay.log 2>&1
grep -E "^tp(hl|lh)" inv_delay.log | sort -u
echo "== 6 cell DRC and extraction (magic)"
$MAGIC -dnull -noconsole -rcfile $RC magic_nand2.tcl > magic_nand2.log 2>&1
grep "DRC errors" magic_nand2.log
echo "== 7 cell LVS (netgen)"
$NETGEN -batch lvs "NAND2X1.spice NAND2X1" "../../spice/etri05_12t.spice NAND2X1" ../../netgen/etri05_setup.tcl lvs_nand2.out > netgen_nand2.log 2>&1
grep "Circuits match" lvs_nand2.out | tail -1
echo "== 8 place and route (OpenROAD)"
if command -v "$OPENROAD" > /dev/null 2>&1 && [ -f ../../openroad/etri05_rc_corners.tcl ]; then
  $OPENROAD -no_init -exit pnr.tcl > pnr.log 2>&1
  grep -E "^(corner|route violations)" pnr.log
  $PYTHON def2gds.py mult8.def ../../openroad/etri05_tech_openroad.lef ../../openroad/etri05_std_openroad.lef \\
    $G.gds $G.layermap mult8 mult8.gds
  for c in typical best worst; do
    $PYTHON def2spef.py mult8.def ../../openroad/etri05_std_openroad.lef ../../openroad/etri05_rc_$c.tcl mult8_$c.spef
  done
else
  echo "OpenROAD (set OPENROAD) or openroad/etri05_rc_corners.tcl not found: using the routed layout that comes with the package"
fi
if [ -f mult8.gds ]; then
  echo "== 9 block DRC and extraction (magic)"
  $MAGIC -dnull -noconsole -rcfile $RC magic_block.tcl > magic_block.log 2>&1
  grep "DRC errors" magic_block.log
  echo "== 10 block LVS (netgen)"
  $PYTHON verilog2spice.py mult8_pnr.v ../../spice/etri05_12t.spice mult8 > mult8_pnr.spice
  $NETGEN -batch source netgen_block.tcl > netgen_block.log 2>&1
  grep -E "Circuits match|Netlists do not match|Final result" lvs_block.out | tail -2
  echo "== 11 static timing after layout with wire parasitics (OpenSTA)"
  for p in "tt typical" "ss_4p50v_85c worst" "ff_5p50v_m40c best"; do
    set -- $p
    LIB=${L}_$1.lib NETLIST=mult8_pnr.v SPEF=mult8_$2.spef $STA -no_splash -exit sta.tcl > sta_post_$1.rpt
    echo "$1/$2 $(grep -E '^(worst|reg-to-reg)' sta_post_$1.rpt | tr '\\n' ' ')"
  done
fi
echo "== 12 layout pictures (KLayout Python module)"
$PYTHON klayout_view.py || echo "KLayout Python module not found: pip install klayout"
"""

KLAYOUT_VIEW = '''#!/usr/bin/env python3
"""PNG views with the KLayout Python module (pip install klayout) and the package layer file
klayout/etri05.lyp: the NAND2X1 cell, and the routed mult8 block if mult8.gds is here."""
import glob
import os
import klayout.db as db
import klayout.lay as lay

pkg = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
lyp = os.path.join(pkg, "klayout", "etri05.lyp")


def view(gds, cell, out, w, h, box=None):
    v = lay.LayoutView()
    v.set_config("background-color", "#ffffff")
    v.set_config("grid-visible", "false")
    v.load_layout(gds, True)
    if os.path.exists(lyp):
        v.load_layer_props(lyp)
    cv = v.active_cellview()
    cv.cell = cv.layout().cell(cell)
    v.max_hier()
    if box:
        v.zoom_box(db.DBox(*box))
    else:
        v.zoom_fit()
    v.save_image(out, w, h)
    print("wrote", out)


view(glob.glob(os.path.join(pkg, "gds", "*.gds"))[0], "NAND2X1", "nand2x1.png", 600, 900)
if os.path.exists("mult8.gds"):
    view("mult8.gds", "mult8", "mult8_layout.png", 1100, 1000)
'''


def write_example(pkg: Path, lib, vcd_compare_src: str) -> Path:
    ex = pkg / "examples" / EX
    if ex.exists():
        shutil.rmtree(ex)
    ex.mkdir(parents=True)
    t = lib.cells["INVX1"].pins["Y"].timing[0].tables["cell_rise"]
    slew, load = t.index1[len(t.index1) // 2], t.index2[len(t.index2) // 2]
    for name, text in FILES.items():
        if name == "inv_delay.sp":
            text = (text.replace("{SLEW}", f"{slew:g}").replace("{LOAD}", f"{load:g}")
                    .replace("{RAMP}", f"{slew / 0.6:.5g}"))
        (ex / name).write_text(text, encoding="utf-8")
    (ex / "vcd_compare.py").write_text(vcd_compare_src, encoding="utf-8")
    (ex / "klayout_view.py").write_text(KLAYOUT_VIEW, encoding="utf-8")
    (ex / "run.sh").write_text(RUN_SH, encoding="utf-8")
    (ex / "run.sh").chmod(0o755)
    return ex


def synthesize(ex: Path, lib_tt: Path) -> None:
    run([TOOLS["yosys"], "-c", "synth.tcl"], cwd=ex, env=dict(os.environ, LIB=str(lib_tt)),
        log=ex / "synth.log")


# ------------------------------------------------------------------ run and parse
def run_example(ex: Path, python: str) -> dict:
    env = dict(os.environ, YOSYS=TOOLS["yosys"], STA=TOOLS["sta"], NGSPICE=TOOLS["ngspice"], MAGIC=TOOLS["magic"],
               NETGEN=TOOLS["netgen"], OPENROAD=TOOLS["openroad"], PYTHON=python)
    tcl = os.environ.get("OFP_TCL_LIB")
    if tcl:
        env["LD_LIBRARY_PATH"] = tcl + (":" + env["LD_LIBRARY_PATH"] if env.get("LD_LIBRARY_PATH") else "")
    p = run(["bash", "run.sh"], cwd=ex, env=env, timeout=7200, log=ex / "run.log")
    out = p.stdout
    r = {"returncode": p.returncode}
    syn = (ex / "synth.log").read_text(encoding="utf-8", errors="replace") if (ex / "synth.log").exists() else ""
    r["cells"] = [(c, int(n), float(a)) for n, a, c in re.findall(r"^\s+(\d+)\s+([0-9.]+)\s+([A-Z0-9]+X\d)\s*$", syn, re.M)]
    m = re.search(r"Chip area for module .*?:\s*([0-9.]+)", syn)
    r["area_um2"] = float(m.group(1)) if m else None
    m = re.search(r"compared (\d+) clock edges.*?: (\w+)", out)
    r["vcd"] = {"edges": int(m.group(1)), "result": m.group(2)} if m else None
    for tag in ("pre", "post"):
        r[f"sta_{tag}"] = {}
        for c in ("tt", "ss_4p50v_85c", "ff_5p50v_m40c"):
            f = ex / f"sta_{tag}_{c}.rpt"
            if f.exists():
                t = f.read_text(encoding="utf-8", errors="replace")
                g = lambda pat: (lambda m: float(m.group(1)) if m else None)(re.search(pat, t))  # noqa: E731
                r[f"sta_{tag}"][c] = {"setup": g(r"worst setup slack (-?[0-9.]+)"),
                                      "hold": g(r"worst hold slack (-?[0-9.]+)"),
                                      "r2r_setup": g(r"reg-to-reg setup slack (-?[0-9.]+)"),
                                      "r2r_hold": g(r"reg-to-reg hold slack (-?[0-9.]+)")}
    m1 = re.search(r"^tphl\s*=\s*([-+0-9.eE]+)", out, re.M)
    m2 = re.search(r"^tplh\s*=\s*([-+0-9.eE]+)", out, re.M)
    r["inv"] = {"tphl_ns": float(m1.group(1)) * 1e9 if m1 else None, "tplh_ns": float(m2.group(1)) * 1e9 if m2 else None}
    drc = re.findall(r"DRC errors: (\d+)", out)
    r["drc_cell"] = int(drc[0]) if drc else None
    r["drc_block"] = int(drc[1]) if len(drc) > 1 else None
    r["lvs_cell"] = "match" if (ex / "lvs_nand2.out").exists() and "Circuits match uniquely" in (ex / "lvs_nand2.out").read_text(errors="replace") else None
    lb = ex / "lvs_block.out"
    r["lvs_block"] = None
    if lb.exists():
        t = lb.read_text(errors="replace")
        r["lvs_block"] = "match" if re.search(r"Circuits match uniquely", t) else (
            "match (with property errors)" if "Circuits match" in t else "MISMATCH")
    r["log"] = out
    return r


# ------------------------------------------------------------------ figures
def _font(size, bold=False):
    from PIL import ImageFont
    name = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
    for d in ("/usr/share/fonts/dejavu", "/usr/share/fonts/truetype/dejavu"):
        if Path(d, name).exists():
            return ImageFont.truetype(str(Path(d, name)), size)
    return ImageFont.load_default()


def _render(gds: Path, cell: str, lyp: Path, out: Path, w: int, h: int, box=None):
    import klayout.db as kdb
    import klayout.lay as klay
    v = klay.LayoutView()
    v.set_config("background-color", "#ffffff")
    v.set_config("grid-visible", "false")
    v.set_config("text-visible", "false")
    v.load_layout(str(gds), True)
    if lyp.exists():
        v.load_layer_props(str(lyp))
    cv = v.active_cellview()
    cv.cell = cv.layout().cell(cell)
    v.max_hier()
    if box:
        v.zoom_box(kdb.DBox(*box))
    else:
        v.zoom_fit()
    vb = v.box()
    v.save_image(str(out), w, h)
    return (vb.left, vb.bottom, vb.right, vb.top)


def annotated_cell(gds: Path, lyp: Path, lef, out: Path, cell="NAND2X1"):
    """Cell layout with its outline, row height, width, power rails and pin names marked."""
    from PIL import Image, ImageDraw
    mac = lef.macros[cell]
    W, H = 1000, 1050
    m = 8.0
    box = (-m * 0.9, -m * 0.5, mac.width + m * 1.9, mac.height + m * 0.5)
    vb = _render(gds, cell, lyp, out, W, H, box)
    img = Image.open(out).convert("RGB")
    d = ImageDraw.Draw(img)
    X = lambda x: (x - vb[0]) / (vb[2] - vb[0]) * W  # noqa: E731
    Y = lambda y: H - (y - vb[1]) / (vb[3] - vb[1]) * H  # noqa: E731
    ink, acc = "#1d2733", "#c2185b"
    f, fb = _font(22), _font(24, True)
    d.rectangle([X(0), Y(mac.height), X(mac.width), Y(0)], outline=acc, width=3)
    # height arrow on the left, width arrow at the bottom
    xa = X(0) - 45
    d.line([(xa, Y(0)), (xa, Y(mac.height))], fill=acc, width=3)
    for yy in (Y(0), Y(mac.height)):
        d.line([(xa - 12, yy), (xa + 12, yy)], fill=acc, width=3)
    d.text((xa - 10, Y(mac.height / 2)), f"{mac.height:g} µm", fill=acc, font=fb, anchor="rm")
    ya = Y(0) + 40
    d.line([(X(0), ya), (X(mac.width), ya)], fill=acc, width=3)
    for xx in (X(0), X(mac.width)):
        d.line([(xx, ya - 12), (xx, ya + 12)], fill=acc, width=3)
    d.text((X(mac.width / 2), ya + 14), f"{mac.width:g} µm", fill=acc, font=fb, anchor="mt")
    signal = []
    for name, pin in mac.pins.items():
        rects = [r for _ly, r in pin.shapes]
        if not rects:
            continue
        x0 = min(r[0] for r in rects); y0 = min(r[1] for r in rects)
        x1 = max(r[2] for r in rects); y1 = max(r[3] for r in rects)
        cx, cy = X((x0 + x1) / 2), Y((y0 + y1) / 2)
        if name in ("VDD", "VSS"):
            d.text((X(mac.width) + 20, cy), f"{name} rail (MET1)", fill=ink, font=f, anchor="lm")
        else:
            signal.append((cx, cy, name))
    signal.sort(key=lambda p: p[0])
    lx = X(mac.width) + 60
    for i, (cx, cy, name) in enumerate(signal):
        ly = Y(mac.height * 0.40) - 60 * (len(signal) - 1) / 2 + 60 * i
        d.ellipse([cx - 14, cy - 14, cx + 14, cy + 14], outline=acc, width=3)
        d.line([(cx + 14, cy), (lx - 8, ly)], fill=acc, width=2)
        d.text((lx, ly), f"pin {name}", fill=acc, font=fb, anchor="lm")
    img.save(out)


def delay_curves(libs: dict, out: Path, cell="INVX1", key="cell_rise"):
    """Delay vs load at the middle input slew for several corners (one line each)."""
    from PIL import Image, ImageDraw
    W, H, l, b, top = 1200, 660, 110, 80, 60
    img = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(img)
    f = _font(20)
    series = []
    for name, lib in libs.items():
        t = lib.cells[cell].pins["Y"].timing[0].tables[key]
        s = t.index1[len(t.index1) // 2]
        pts = [(ld, t.at(input_net_transition=s, total_output_net_capacitance=ld)) for ld in t.index2]
        series.append((name, pts))
    xmax = max(p[0] for _n, pts in series for p in pts)
    ymax = max(p[1] for _n, pts in series for p in pts) * 1.08
    X = lambda x: l + (W - l - 40) * x / xmax  # noqa: E731
    Y = lambda y: top + (H - top - b) * (1 - y / ymax)  # noqa: E731
    for k in range(6):
        yv = ymax * k / 5
        d.line([(l, Y(yv)), (W - 40, Y(yv))], fill="#e3e8ef")
        d.text((l - 12, Y(yv)), f"{yv:.1f}", fill="#5a6676", font=f, anchor="rm")
    for k in range(6):
        xv = xmax * k / 5
        d.text((X(xv), H - b + 12), f"{xv:.2f}", fill="#5a6676", font=f, anchor="mt")
    colors = ["#1f5fa8", "#c2185b", "#2e7d32", "#ef6c00", "#6a1b9a"]
    for i, (name, pts) in enumerate(series):
        c = colors[i % len(colors)]
        d.line([(X(x), Y(y)) for x, y in pts], fill=c, width=4)
        for x, y in pts:
            d.ellipse([X(x) - 5, Y(y) - 5, X(x) + 5, Y(y) + 5], fill=c)
        d.text((l + 30, top + 40 + 28 * i), name, fill=c, font=f)
    d.text((W / 2, H - 30), "output load (pF)", fill="#5a6676", font=f, anchor="mm")
    d.text((20, top - 25), f"{cell} {key.replace('_', ' ')} (ns)", fill="#5a6676", font=f)
    img.save(out)


def gui_shots(pkg: Path, ex: Path, fig: Path) -> list:
    """magic and KLayout windows on Xvfb (skipped without Xvfb / ImageMagick)."""
    import ofp_klayout
    made = []
    if not ofp_klayout.can_screenshot():
        return made
    env = dict(os.environ)
    tcl = os.environ.get("OFP_TCL_LIB")
    if tcl:
        env["LD_LIBRARY_PATH"] = tcl + (":" + env["LD_LIBRARY_PATH"] if env.get("LD_LIBRARY_PATH") else "")
    rc = pkg / "magic" / "etri05.magicrc"
    cmds = "load NAND2X1\nsee no boundary\nsee no comment\nselect clear\nexpand\nview\ndrc check\n"
    if ofp_klayout.gui_screenshot([TOOLS["magic"], "-noconsole", "-d", "X11", "-rcfile", str(rc)],
                                  fig / "gui_magic.png", 10, size=(1280, 900), env=env, stdin_text=cmds,
                                  crop=(960, 680, 100, 100)):
        made.append("gui_magic.png")
    kl = shutil.which("klayout") or os.environ.get("OFP_KLAYOUT")
    if kl and (ex / "mult8.gds").exists():
        rcfile = fig / ".klayoutrc"
        rcfile.write_text(ofp_klayout.KLAYOUT_RC, encoding="utf-8")
        if ofp_klayout.gui_screenshot([kl, "-nc", "-c", str(rcfile), "-geometry", "1400x900+0+0", "-l",
                                       str(pkg / "klayout" / "etri05.lyp"), str(ex / "mult8.gds")],
                                      fig / "gui_klayout.png", 14, size=(1400, 900)):
            made.append("gui_klayout.png")
        rcfile.unlink(missing_ok=True)
    return made


def figures(pkg: Path, ex: Path, fig: Path, lef, corner_libs: dict, waveform_png, spice_png) -> list:
    fig.mkdir(parents=True, exist_ok=True)
    lyp = pkg / "klayout" / "etri05.lyp"
    gds = next((pkg / "gds").glob("*.gds"))
    made = []
    if (ex / "rtl.vcd").exists():
        waveform_png(ex / "rtl.vcd", fig / "rtl_waveform.png", signals=("clk", "rst_n", "a", "b", "p", "ok", "err"),
                     t_end=130)
        made.append("rtl_waveform.png")
    annotated_cell(gds, lyp, lef, fig / "cell_annotated.png")
    made.append("cell_annotated.png")
    if corner_libs:
        delay_curves(corner_libs, fig / "delay_corners.png")
        made.append("delay_corners.png")
    if (ex / "inv_delay.dat").exists():
        spice_png(ex / "inv_delay.dat", fig / "inv_delay.png")
        made.append("inv_delay.png")
    if (ex / "mult8.gds").exists():
        vb = _render(ex / "mult8.gds", TOP, lyp, fig / "mult8_layout.png", 1100, 1000)
        made.append("mult8_layout.png")
        cx, cy = (vb[0] + vb[2]) / 2, (vb[1] + vb[3]) / 2
        _render(ex / "mult8.gds", TOP, lyp, fig / "mult8_zoom.png", 1100, 800,
                (cx - 45, cy - 18, cx + 45, cy + 48))
        made.append("mult8_zoom.png")
    made += gui_shots(pkg, ex, fig)
    return made


def _cut(text: str, start_pat: str, n: int, end_pat: "str | None" = None) -> str:
    lines = text.splitlines()
    i = next((k for k, ln in enumerate(lines) if re.search(start_pat, ln)), None)
    if i is None:
        return ""
    out = []
    for ln in lines[i:i + n]:
        out.append(ln.rstrip())
        if end_pat and re.search(end_pat, ln) and len(out) > 1:
            break
    return "\n".join(out)


def excerpts(pkg: Path, ex: Path) -> dict:
    """Short, real excerpts of result files (ETRI-derived where they quote the library or layout)."""
    rd = lambda p: p.read_text(encoding="utf-8", errors="replace") if p.exists() else ""  # noqa: E731
    lib = rd(next((pkg / "lib").glob("*_std_tt.lib")))
    i = lib.find("cell(INVX1)")
    inv = lib[i:]
    j = inv.find("cell_rise")
    lib_x = "\n".join(ln.rstrip() for ln in inv[j:].splitlines()[:9]) if j >= 0 else ""
    lef = rd(next((pkg / "lef").glob("*_std.lef")))
    lef_x = _cut(lef, r"^MACRO NAND2X1", 24)
    sta = rd(ex / "sta_post_tt.rpt")
    sta_x = _cut(sta, r"^Startpoint", 200, r"slack \(")
    sl = sta_x.splitlines()
    if len(sl) > 56:
        sta_x = "\n".join(sl[:30] + ["   ...   (" + str(len(sl) - 50) + " more lines)"] + sl[-20:])
    spef = rd(ex / "mult8_typical.spef")
    spef_lines = spef.splitlines()
    k = next((n for n, ln in enumerate(spef_lines) if ln.startswith("*D_NET")), 0)
    spef_x = "\n".join(spef_lines[:15] + ["..."] + spef_lines[k:k + 16])
    dfx = rd(ex / "mult8.def").splitlines()
    comp = next((n for n, ln in enumerate(dfx) if ln.startswith("COMPONENTS")), 0)
    nets = next((n for n, ln in enumerate(dfx) if ln.startswith("NETS")), 0)
    cells = [ln for ln in dfx[comp + 1:nets] if ln.strip().startswith("- ") and " FILL" not in ln][:3]
    fills = [ln for ln in dfx[comp + 1:nets] if " FILL" in ln][:1]
    def_x = "\n".join([ln for ln in dfx[:14] if ln.strip()] + ["..."] + dfx[comp:comp + 1] + cells + fills + ["..."]
                      + dfx[nets:nets + 8])
    lvs = rd(ex / "lvs_block.out")
    n0 = lvs.find("Circuit 1: mult8")
    lvs_x = ""
    if n0 >= 0:
        seg = lvs[n0:].splitlines()
        lvs_x = "\n".join(ln.rstrip() for ln in seg[:24]) + "\n...\n" + "\n".join(
            ln for ln in lvs.splitlines() if ln.startswith("Final result"))
    log = rd(ex / "pnr.log").splitlines()
    k = max((n for n, ln in enumerate(log) if ln.startswith("Total wire length =")), default=None)
    rep_x = "\n".join(log[k:k + 14] + ["..."] + [ln for ln in log if ln.startswith(("corner ", "route violations"))]) \
        if k is not None else ""
    ext = rd(ex / "NAND2X1.spice")
    v2s = "\n".join(rd(ex / "mult8_pnr.spice").splitlines()[:4])
    return {"out:liberty": lib_x, "out:lef": lef_x, "out:sta_path": sta_x, "out:spef": spef_x, "out:def": def_x,
            "out:lvs_block": lvs_x, "out:pnr_log": rep_x, "out:nand2_spice": ext.strip()[:1500],
            "out:pnr_spice": v2s, "out:run_log": rd(ex / "run.log").strip()}


def pnr_summary(ex: Path) -> dict:
    """Numbers of the OpenROAD run (pnr.tcl, pnr.log, DEF, SPEF, route_drc.rpt), language-neutral."""
    rd = lambda f: (ex / f).read_text(encoding="utf-8", errors="replace") if (ex / f).exists() else ""  # noqa: E731
    log, tcl, d = rd("pnr.log"), rd("pnr.tcl"), rd("mult8.def")
    g = lambda pat, t: (lambda m: m.group(1) if m else "?")(re.search(pat, t, re.M))  # noqa: E731
    out = {"or_util": g(r"-utilization (\d+)", tcl), "or_core_space": g(r"-core_space (\d+)", tcl)}
    m = re.search(r"DIEAREA \( (-?\d+) (-?\d+) \) \( (\d+) (\d+) \)", d)
    unit = float(g(r"UNITS DISTANCE MICRONS (\d+)", d) if "UNITS" in d else 1000)
    out["die_w"], out["die_h"] = ((f"{(int(m.group(3)) - int(m.group(1))) / unit:g}",
                                   f"{(int(m.group(4)) - int(m.group(2))) / unit:g}") if m else ("?", "?"))
    out["rows"] = str(len(re.findall(r"^ROW ", d, re.M)))
    out["components"] = g(r"^COMPONENTS (\d+)", d)
    nets = d[d.find("\nNETS "):d.find("\nEND NETS")]
    out["nets"] = str(len(re.findall(r"\+ USE (?:SIGNAL|CLOCK)\b", nets)))
    comps = re.findall(r"^\s*- (\S+) (\w+) ", d[d.find("\nCOMPONENTS"):d.find("\nEND COMPONENTS")], re.M)
    out["or_clkbuf"] = str(sum(1 for i, c in comps if c.startswith("CLKBUF")))
    out["or_repair"] = str(sum(1 for i, c in comps if not c.startswith(("CLKBUF", "FILL")) and not i.startswith("_")))
    out["or_fill"] = str(sum(1 for i, c in comps if c.startswith("FILL")))
    wl = re.findall(r"^Total wire length = ([\d.]+) um", log, re.M)
    out["wire_len_mm"] = f"{float(wl[-1]) / 1000:.1f}" if wl else "?"
    out["or_drt"] = g(r"^route violations (\d+)", log)
    for c in ("tt", "ss", "ff"):
        m = re.search(rf"^corner {c}: worst setup slack (-?[\d.]+), worst hold slack (-?[\d.]+)", log, re.M)
        out[f"or_setup_{c}"], out[f"or_hold_{c}"] = (m.group(1), m.group(2)) if m else ("?", "?")
    out["or_setup"], out["or_hold"] = out["or_setup_tt"], out["or_hold_tt"]
    caps = {}
    for c in ("typical", "best", "worst"):
        t = rd(f"mult8_{c}.spef")
        caps[c] = sum(float(v) for v in re.findall(r"^\*D_NET \S+ ([\d.eE+-]+)", t, re.M))
    out["wire_c_pf"] = f"{caps['typical']:.2f}" if caps.get("typical") else "?"
    return out


CORNER_NAMES = {"tt": "TT 5.0 V 25 °C (ETRI)", "ss_4p50v_85c": "SS 4.5 V 85 °C", "ff_5p50v_m40c": "FF 5.5 V −40 °C"}
RC_OF = {"tt": "typical", "ss_4p50v_85c": "worst", "ff_5p50v_m40c": "best"}


def values(r: dict, lib, pkg: Path, ex: Path, pkg_label: str, date: str, versions: dict, pnr: dict) -> dict:
    from ofp_common import cell_sort_key
    t = lib.cells["INVX1"].pins["Y"].timing[0].tables
    slew = t["cell_rise"].index1[len(t["cell_rise"].index1) // 2]
    load = t["cell_rise"].index2[len(t["cell_rise"].index2) // 2]
    li = {k: t[k].at(input_net_transition=slew, total_output_net_capacitance=load) for k in ("cell_fall", "cell_rise")}
    pct = lambda a, b: f"{100 * (a - b) / b:+.1f} %".replace("-", "−")  # noqa: E731
    v = {"pkg": pkg_label, "date": date, "pkgdir": pkg.name, **versions, "clock_ns": str(CLOCK_NS),
         "clock_mhz": f"{1000 / CLOCK_NS:g}",
         "ncells": str(sum(n for _c, n, _a in r["cells"])), "area": f"{r['area_um2']:.1f}",
         "area_mm2": f"{r['area_um2'] / 1e6:.3f}",
         "nff": str(sum(n for c, n, _a in r["cells"] if c.startswith(("DFF", "LATCH")))),
         "vcd_edges": str(r["vcd"]["edges"]), "vcd_result": f"`{r['vcd']['result']}`",
         "inv_slew": f"{slew:g}", "inv_load": f"{load:g}",
         "tphl": f"{r['inv']['tphl_ns']:.3f}", "tplh": f"{r['inv']['tplh_ns']:.3f}",
         "lib_fall": f"{li['cell_fall']:.3f}", "lib_rise": f"{li['cell_rise']:.3f}",
         "d_fall": pct(r["inv"]["tphl_ns"], li["cell_fall"]), "d_rise": pct(r["inv"]["tplh_ns"], li["cell_rise"]),
         "drc_cell": str(r["drc_cell"]), "drc_block": str(r["drc_block"]),
         "lvs_cell": "`Circuits match uniquely`" if r["lvs_cell"] == "match" else "`MISMATCH`",
         "lvs_block": "`Circuits match uniquely`" if r["lvs_block"] == "match" else f"`{r['lvs_block']}`"}
    v.update(pnr)
    v["rows:cells"] = "\n".join(f"| {c} | {n} | {a:.1f} |" for c, n, a in r["cells"])
    for tag in ("pre", "post"):
        rows = []
        for c, s in r.get(f"sta_{tag}", {}).items():
            rc = f" / {RC_OF[c]}" if tag == "post" else ""
            cpf = ""
            if tag == "post":
                sp = ex / f"mult8_{RC_OF[c]}.spef"
                t = sp.read_text(encoding="utf-8", errors="replace") if sp.exists() else ""
                cpf = f" {sum(float(x) for x in re.findall(r'^[*]D_NET [^ ]+ ([0-9.eE+-]+)', t, re.M)):.2f} |"
            rows.append(f"| {CORNER_NAMES[c]}{rc} | {s['r2r_setup']:.3f} | {s['r2r_hold']:.3f} | {s['setup']:.3f} | "
                        f"{s['hold']:.3f} |{cpf}")
        v[f"rows:sta_{tag}"] = "\n".join(rows)
    pre, post = r.get("sta_pre", {}).get("tt"), r.get("sta_post", {}).get("tt")
    v["wire_cost"] = f"{pre['r2r_setup'] - post['r2r_setup']:.2f}" if pre and post else "?"
    ss = r.get("sta_post", {}).get("ss_4p50v_85c")
    v["fmax_ss"] = f"{1000 / (CLOCK_NS - ss['r2r_setup']):.1f}" if ss else "?"
    rows = []
    for c in sorted(lib.cells, key=cell_sort_key):
        lc = lib.cells[c]
        outs = [f"{p} = {pt.function}" for p, pt in lc.pins.items() if pt.direction == "output" and (pt.function or lc.seq)]
        rows.append(f"| {c} | {'; '.join(outs).replace('|', '+') or '—'} | {lc.area:.1f} |")
    v["rows:celllist"] = "\n".join(rows)
    lm = {}
    import ofp_common
    for line in ofp_common.SRC["layermap"].read_text(encoding="utf-8", errors="replace").splitlines():
        tk = line.split()
        if len(tk) >= 4 and tk[2].isdigit():
            lm.setdefault(tk[0], f"{tk[2]}/{tk[3]}")
    for n in ("NWELL", "ACT", "POLY1", "NSD", "PSD", "CONT", "MET1", "VIA1", "MET2", "VIA2", "MET3", "MET1TXT",
              "MET2TXT", "MET3TXT"):
        v[f"gds:{n}"] = lm.get(n, "?")
    for name in FILES:
        v[f"file:{name}"] = (ex / name).read_text(encoding="utf-8").rstrip("\n")
    v.update(excerpts(pkg, ex))
    return v
