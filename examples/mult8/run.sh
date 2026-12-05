#!/bin/bash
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
  echo "$c $(grep -E '^(worst|reg-to-reg)' sta_pre_$c.rpt | tr '\n' ' ')"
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
  # post-route repair: the OpenROAD router can leave a same-net VIA2 on or next to a pin-access VIA1, or a narrow
  # same-net MET2/MET3 notch (the foundry deck forbids both, the router's own check misses them); stops the run if
  # one is left. mult8_route.def = router output
  cp mult8.def mult8_route.def
  $PYTHON fix_via_stack.py mult8_route.def mult8.def ../../openroad/etri05_tech_openroad.lef \
    ../../openroad/etri05_std_openroad.lef $G.gds $G.layermap mult8
  $PYTHON def2gds.py mult8.def ../../openroad/etri05_tech_openroad.lef ../../openroad/etri05_std_openroad.lef \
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
    echo "$1/$2 $(grep -E '^(worst|reg-to-reg)' sta_post_$1.rpt | tr '\n' ' ')"
  done
fi
echo "== 12 layout pictures (KLayout Python module)"
$PYTHON klayout_view.py || echo "KLayout Python module not found: pip install klayout"
