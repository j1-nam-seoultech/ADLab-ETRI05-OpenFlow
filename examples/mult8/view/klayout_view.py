#!/usr/bin/env python3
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
