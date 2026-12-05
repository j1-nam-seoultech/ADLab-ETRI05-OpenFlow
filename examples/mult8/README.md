# User-guide example: 8 × 8 multiplier

The source files of the example in the ADLab ETRI05 OpenFlow user guide (`doc/manual/` of the package),
sorted by flow step. Code only: the ETRI cell data and every result (GDS, DEF, SPEF, reports) come from your
own package build.

| Folder | Files | What |
|---|---|---|
| `rtl/` | `mult8.v`, `tb_mult8.v` | the design (8 x 8 multiplier, registered) and its self-checking testbench (guide ch. 3-4) |
| `constraints/` | `mult8.sdc` | clock and I/O timing constraints (ch. 7.1) |
| `synthesis/` | `synth.tcl` | Yosys synthesis onto the ETRI 12T cells (ch. 5) |
| `simulation/` | `gate_sim.ys`, `vcd_compare.py`, `inv_delay.sp.in` | gate-level simulation, waveform compare, INVX1 delay testbench template (ch. 6, 12) |
| `timing/` | `sta.tcl` | OpenSTA script, before and after layout (ch. 7, 11) |
| `pnr/` | `pnr.tcl`, `fix_via_stack.py`, `def2gds.py`, `def2spef.py` | OpenROAD place and route, post-route via/notch repair, DEF to GDS, DEF to SPEF (ch. 8, 11.1) |
| `verification/` | `magic_nand2.tcl`, `magic_block.tcl`, `verilog2spice.py`, `netgen_block.tcl` | magic DRC/extraction of a cell and of the block, netgen block LVS (ch. 9, 10) |
| `view/` | `klayout_view.py` | layout pictures with the KLayout Python module (ch. 13) |
| `.` | `run.sh`, `install.sh` | the whole flow in 12 steps; copy into a package |

## Run

```bash
./install.sh /path/to/ETRI05_12T_openflow_v1.3
cd /path/to/ETRI05_12T_openflow_v1.3/examples/mult8
./run.sh
```

`run.sh` expects the files side by side in `<package>/examples/mult8/` (the package build already puts them
there); `install.sh` copies them and fills the INVX1 testbench template (`inv_delay.sp.in`) with the input slew
and load of your TT Liberty. Tools: Yosys, OpenSTA, ngspice, magic, netgen, OpenROAD (optional), KLayout
Python module — see chapter 1 of the guide.
