#!/bin/bash
# Copy the guide example into a package built by ADLab ETRI05 OpenFlow and run it there:
#   ./install.sh /path/to/ETRI05_12T_openflow_v<ver>      ->  <package>/examples/mult8/run.sh
# The files are kept in folders here for reading; run.sh expects them side by side in examples/mult8/.
set -e
PKG=${1:?usage: ./install.sh <package folder>}
SRC="$(cd "$(dirname "$0")" && pwd)"
DST="$PKG/examples/mult8"
LIB=$(ls "$PKG"/lib/*_std_tt.lib | head -1)
mkdir -p "$DST"
find "$SRC" -mindepth 2 -type f ! -name '*.md' -exec cp {} "$DST"/ \;
cp "$SRC/run.sh" "$DST"/ && chmod +x "$DST/run.sh"
# INVX1 testbench: input slew and load at the middle of the INVX1 cell_rise table of the TT Liberty
${PYTHON:-python3} - "$LIB" "$DST/inv_delay.sp.in" "$DST/inv_delay.sp" <<'PY'
import re, sys
lib, tpl, out = sys.argv[1:4]
t = open(lib, encoding="utf-8", errors="replace").read()
c = t[t.index("cell(INVX1)"):]
c = c[c.index("cell_rise"):]
i1 = [float(v) for v in re.search(r'index_1\s*\(\s*"([^"]+)"', c).group(1).split(",")]
i2 = [float(v) for v in re.search(r'index_2\s*\(\s*"([^"]+)"', c).group(1).split(",")]
slew, load = i1[len(i1) // 2], i2[len(i2) // 2]
s = open(tpl).read().replace("{SLEW}", f"{slew:g}").replace("{LOAD}", f"{load:g}").replace("{RAMP}", f"{slew / 0.6:.5g}")
open(out, "w").write(s)
PY
rm -f "$DST/inv_delay.sp.in"
echo "installed in $DST: cd $DST && ./run.sh"
