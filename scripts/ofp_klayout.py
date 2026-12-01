"""KLayout layer properties from the ETRI layer map, and screenshots of the magic / KLayout GUIs on Xvfb.

write_lyp()      klayout/etri05.lyp: layer names and colours for the GDS layers of the layer map
gui_screenshot() starts a GUI program on a private Xvfb display, waits, captures the screen (ImageMagick
                 `import`), stops it.  Used for the user guide; skipped when Xvfb or import is missing.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import time
from pathlib import Path

# name -> (fill colour, frame colour, dither pattern index, transparent?)
STYLE = {
    "NWELL": ("#b4b4b4", "#808080", 5), "PWELL": ("#dcdcdc", "#a0a0a0", 5),
    "ACT": ("#34c759", "#1e8e3e", 2), "POLY1": ("#e5484d", "#b3242a", 3), "POLY2": ("#f5a524", "#c77d00", 3),
    "NSD": ("#9ad0f5", "#4a90c2", 9), "PSD": ("#f5c09a", "#c2804a", 9),
    "CONT": ("#202020", "#000000", 0), "MET1": ("#3b82f6", "#1d4ed8", 1), "VIA1": ("#111827", "#000000", 0),
    "MET2": ("#d946ef", "#a21caf", 4), "VIA2": ("#374151", "#111827", 0), "MET3": ("#14b8a6", "#0f766e", 6),
    "PAD": ("#fbbf24", "#b45309", 1),
    "MET1TXT": ("#1d4ed8", "#1d4ed8", 1), "MET2TXT": ("#a21caf", "#a21caf", 1), "MET3TXT": ("#0f766e", "#0f766e", 1),
    "POLY1TXT": ("#b3242a", "#b3242a", 1),
}
ORDER = ["NWELL", "PWELL", "ACT", "NSD", "PSD", "POLY1", "POLY2", "CONT", "MET1", "VIA1", "MET2", "VIA2", "MET3",
         "PAD", "POLY1TXT", "MET1TXT", "MET2TXT", "MET3TXT"]


def write_lyp(layermap: Path, out: Path) -> int:
    """KLayout .lyp for the layers named in ORDER that exist in the ETRI layer map."""
    lm = {}
    for line in layermap.read_text(encoding="utf-8", errors="replace").splitlines():
        t = line.split()
        if len(t) >= 4 and t[2].isdigit() and t[3].isdigit():
            lm.setdefault(t[0], (int(t[2]), int(t[3])))
    rows = []
    for name in ORDER:
        if name not in lm or name not in STYLE:
            continue
        fill, frame, dither = STYLE[name]
        ln, dt = lm[name]
        rows.append(f""" <properties>
  <frame-color>{frame}</frame-color>
  <fill-color>{fill}</fill-color>
  <frame-brightness>0</frame-brightness>
  <fill-brightness>0</fill-brightness>
  <dither-pattern>I{dither}</dither-pattern>
  <valid>true</valid>
  <visible>true</visible>
  <transparent>false</transparent>
  <width>1</width>
  <marked>false</marked>
  <animation>0</animation>
  <name>{name} {ln}/{dt}</name>
  <source>{ln}/{dt}@*</source>
 </properties>""")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text('<?xml version="1.0" encoding="utf-8"?>\n<layer-properties>\n' + "\n".join(rows)
                   + "\n</layer-properties>\n", encoding="utf-8")
    return len(rows)


KLAYOUT_RC = """<?xml version="1.0" encoding="utf-8"?>
<config>
 <full-hierarchy-new-cell>true</full-hierarchy-new-cell>
 <tip-window-hidden>only-top-level-mode=2,editor-mode=2,</tip-window-hidden>
 <grid-visible>false</grid-visible>
 <background-color>#ffffff</background-color>
</config>
"""


def can_screenshot() -> bool:
    return bool(shutil.which("Xvfb") and shutil.which("import"))


def gui_screenshot(cmd, out: Path, wait_s: float, size=(1400, 900), env=None, stdin_text: "str | None" = None,
                   crop=None) -> bool:
    """Run `cmd` on a private Xvfb display, capture the screen after `wait_s` seconds, stop everything.
    stdin_text is fed to the program and stdin is then held open (magic -noconsole reads commands there)."""
    if not can_screenshot():
        return False
    disp = f":{60 + os.getpid() % 30}"
    xv = subprocess.Popen(["Xvfb", disp, "-screen", "0", f"{size[0]}x{size[1]}x24", "-nolisten", "tcp"],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    app = None
    try:
        time.sleep(1.5)
        e = dict(env or os.environ, DISPLAY=disp)
        app = subprocess.Popen(cmd, env=e, stdin=subprocess.PIPE if stdin_text is not None else subprocess.DEVNULL,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, text=True)
        if stdin_text is not None:
            app.stdin.write(stdin_text)
            app.stdin.flush()
        time.sleep(wait_s)
        out.parent.mkdir(parents=True, exist_ok=True)
        args = ["import", "-display", disp, "-window", "root"]
        if crop:
            args += ["-crop", "%dx%d+%d+%d" % crop, "+repage"]
        subprocess.run(args + [str(out)], env=e, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60)
    finally:
        if app is not None:
            app.kill()
        xv.terminate()
    return out.exists() and out.stat().st_size > 5000
