"""Per-cell PDF datasheets and a combined databook for the ETRI 0.5 um 12T library."""
from __future__ import annotations

import datetime as _dt
from pathlib import Path

import klayout.db as kdb
from pypdf import PdfReader, PdfWriter
from reportlab.graphics.shapes import Circle, Drawing, Line, Polygon, Rect, String
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (Image, KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table,
                                TableStyle)

from ofp_common import PKG_NAME, PKG_VERSION, cell_sort_key, describe, drive, eval_lib, family, vectors

# ----------------------------------------------------------------- fonts / styles
_FONT_DIR = Path("/usr/share/fonts/dejavu")
try:
    pdfmetrics.registerFont(TTFont("DV", str(_FONT_DIR / "DejaVuSans.ttf")))
    pdfmetrics.registerFont(TTFont("DVB", str(_FONT_DIR / "DejaVuSans-Bold.ttf")))
    pdfmetrics.registerFont(TTFont("DVM", str(_FONT_DIR / "DejaVuSansMono.ttf")))
    F, FB, FM = "DV", "DVB", "DVM"
except Exception:  # noqa: BLE001 - fall back to built-in fonts
    F, FB, FM = "Helvetica", "Helvetica-Bold", "Courier"

INK = colors.HexColor("#1d2733")
ACCENT = colors.HexColor("#1f5fa8")
LIGHT = colors.HexColor("#eef3f9")
RULE = colors.HexColor("#c4cfdc")
OK = colors.HexColor("#1e7b3a")
BAD = colors.HexColor("#b3261e")

ST = {
    "h1": ParagraphStyle("h1", fontName=FB, fontSize=20, leading=24, textColor=INK, spaceAfter=2),
    "sub": ParagraphStyle("sub", fontName=F, fontSize=10.5, leading=14, textColor=colors.HexColor("#4a5868")),
    "h2": ParagraphStyle("h2", fontName=FB, fontSize=11.5, leading=15, textColor=ACCENT, spaceBefore=8,
                         spaceAfter=4),
    "body": ParagraphStyle("body", fontName=F, fontSize=8.8, leading=12, textColor=INK, alignment=TA_LEFT),
    "small": ParagraphStyle("small", fontName=F, fontSize=7.6, leading=10, textColor=colors.HexColor("#4a5868")),
    "cell": ParagraphStyle("cell", fontName=F, fontSize=7.8, leading=9.6, textColor=INK),
    "mono": ParagraphStyle("mono", fontName=FM, fontSize=7.6, leading=9.6, textColor=INK),
    "cover": ParagraphStyle("cover", fontName=FB, fontSize=28, leading=34, textColor=INK),
}

COND = "TT, 5.0 V, 25 °C"

ASSETS = Path(__file__).resolve().parent.parent / "src" / "assets"
LOGO_WIDE = ASSETS / "adlab_lab_logo_pdf.jpg"  # 640 x 198 (from adlab_lab_logo.png)
LOGO_MARK = ASSETS / "adlab_logo_pdf.png"      # 96 x 96 (from adlab_logo.png)
AUTHOR = {
    "name": "Prof. isn't it",
    "affiliation": "Dept. of Electronic Engineering, SeoulTech",
    "youtube": "www.youtube.com/@jaewonnam-z2y",
    "website": "ad-lab-seoultech.jexone-nam.chatgpt.site",
}
# Summary points, taken from the Liberty table index by set_points(): 2nd slew, loads 2..4, middle load.
SLEW = None
LOADS = ()
MIDLOAD = None
SITE_W = None


def set_points(lib, lef):
    global SLEW, LOADS, MIDLOAD, SITE_W
    t = next(a.tables["cell_rise"] for c in lib.cells.values() for p in c.pins.values() for a in p.timing
             if "cell_rise" in a.tables)
    SLEW = t.index1[1]
    LOADS = tuple(t.index2[1:4])
    MIDLOAD = t.index2[2]
    SITE_W = next(iter(lef.sites.values())).width


def _ml():
    return f"{MIDLOAD * 1000:.1f} fF"

PIN_TEXT = {"A": "Data input", "B": "Data input", "C": "Data input", "D": "Data input", "CI": "Carry input",
            "CO": "Carry output", "Y": "Output", "Q": "Output", "CLK": "Clock", "EN": "Output enable (active high)",
            "R": "Asynchronous reset (active low)", "VDD": "Power (5 V)", "VSS": "Ground"}

LAYER_STYLE = [  # (gds layer, name, fill, alpha, stroke)
    ((2, 0), "NWELL", "#d9c7a5", 0.35, "#a8875a"),
    ((11, 0), "ACT", "#56a05a", 0.55, "#2f6b33"),
    ((14, 0), "NSD", None, 0, "#2b7bb9"),
    ((15, 0), "PSD", None, 0, "#c05050"),
    ((12, 0), "POLY1", "#d13b3b", 0.65, "#8e1f1f"),
    ((32, 0), "MET1", "#3d6fd1", 0.40, "#1f448f"),
    ((31, 0), "CONT", "#111111", 0.9, "#000000"),
]


def _tbl(data, widths, header=True, zebra=True, align_right_from=None, font_size=7.8):
    t = Table(data, colWidths=widths, repeatRows=1 if header else 0)
    style = [("FONT", (0, 0), (-1, -1), F, font_size), ("TEXTCOLOR", (0, 0), (-1, -1), INK),
             ("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("LINEBELOW", (0, 0), (-1, -1), 0.25, RULE),
             ("TOPPADDING", (0, 0), (-1, -1), 2.2), ("BOTTOMPADDING", (0, 0), (-1, -1), 2.2),
             ("LEFTPADDING", (0, 0), (-1, -1), 3.5), ("RIGHTPADDING", (0, 0), (-1, -1), 3.5)]
    if header:
        style += [("FONT", (0, 0), (-1, 0), FB, font_size), ("BACKGROUND", (0, 0), (-1, 0), LIGHT),
                  ("LINEBELOW", (0, 0), (-1, 0), 0.8, ACCENT)]
    if zebra:
        for r in range(2 if header else 1, len(data), 2):
            style.append(("BACKGROUND", (0, r), (-1, r), colors.HexColor("#f8fafc")))
    if align_right_from is not None:
        style.append(("ALIGN", (align_right_from, 1 if header else 0), (-1, -1), "RIGHT"))
    t.setStyle(TableStyle(style))
    return t


# ----------------------------------------------------------------- drawings
def layout_drawing(layout: kdb.Layout, cell: str, mac, width_pt: float, height_pt: float) -> Drawing:
    c = layout.cell(cell)
    bb = c.dbbox()
    s = min(width_pt / bb.width(), height_pt / bb.height())
    d = Drawing(bb.width() * s + 2, bb.height() * s + 14)
    ox, oy = -bb.left * s + 1, -bb.bottom * s + 12

    def tx(x, y):
        return ox + x * s, oy + y * s

    for (ld, _name, fill, alpha, stroke) in LAYER_STYLE:
        li = layout.find_layer(*ld)
        if li is None:
            continue
        reg = kdb.Region(c.begin_shapes_rec(li)).merged()
        for poly in reg.each():
            pts = []
            for p in poly.to_dtype(layout.dbu).each_point_hull():
                pts += list(tx(p.x, p.y))
            g = Polygon(pts, strokeColor=colors.HexColor(stroke), strokeWidth=0.35)
            if fill:
                g.fillColor = colors.HexColor(fill)
                g.fillOpacity = alpha
            else:
                g.fillColor = None
                g.strokeDashArray = [2, 1.5]
            d.add(g)
    # cell boundary (abstract)
    x0, y0 = tx(0, 0)
    x1, y1 = tx(mac.width, mac.height)
    d.add(Rect(x0, y0, x1 - x0, y1 - y0, fillColor=None, strokeColor=colors.HexColor("#555555"),
               strokeWidth=0.6, strokeDashArray=[3, 2]))
    # labels
    li = layout.find_layer(42, 0)
    if li is not None:
        for sh in c.shapes(li).each():
            if sh.is_text():
                t = sh.dtext
                x, y = tx(t.x, t.y)
                d.add(String(x, y - 2.5, t.string, fontName=FB, fontSize=6.5, fillColor=colors.white,
                             textAnchor="middle", strokeColor=None))
                d.add(String(x, y - 2.5, t.string, fontName=FB, fontSize=6.0, fillColor=INK,
                             textAnchor="middle"))
    d.add(String(1, 1, f"{mac.width:g} µm × {mac.height:g} µm", fontName=F, fontSize=6.5,
                 fillColor=colors.HexColor("#4a5868")))
    return d


def layer_legend() -> Drawing:
    d = Drawing(4 * 46, 22)
    for k, (_ld, name, fill, alpha, stroke) in enumerate(LAYER_STYLE):
        x = (k % 4) * 46
        y = 12 if k < 4 else 1
        r = Rect(x, y, 9, 7, strokeColor=colors.HexColor(stroke), strokeWidth=0.4)
        if fill:
            r.fillColor = colors.HexColor(fill)
            r.fillOpacity = alpha
        else:
            r.fillColor = None
            r.strokeDashArray = [2, 1.5]
        d.add(r)
        d.add(String(x + 12, y + 1, name, fontName=F, fontSize=6.5, fillColor=INK))
    return d


SYMBOL_TEXT = {"INV": "1", "BUF": "1", "CLKBUF": "1", "NAND2": "&", "NAND3": "&", "AND2": "&", "NOR2": "≥1",
               "NOR3": "≥1", "OR2": "≥1", "XOR2": "=1", "XNOR2": "=1", "AOI21": "AOI", "AOI22": "AOI",
               "OAI21": "OAI", "OAI22": "OAI", "MUX2": "MUX", "HA": "HA", "FA": "FA", "TBUF": "1 ▽",
               "LATCH": "D-L", "DFFPOS": "DFF", "DFFNEG": "DFF", "DFFSR": "DFF", "TIEHI": "H", "TIELO": "L",
               "FILL": ""}
INVERTING = {"INV", "NAND2", "NAND3", "NOR2", "NOR3", "XNOR2", "AOI21", "AOI22", "OAI21", "OAI22", "MUX2",
             "TBUF"}


def symbol_drawing(cell: str, lib_cell) -> Drawing:
    ins = [p for p, v in lib_cell.pins.items() if v.direction == "input"]
    outs = [p for p, v in lib_cell.pins.items() if v.direction == "output"]
    n = max(len(ins), len(outs), 1)
    h = max(44, 18 * n + 10)
    w = 64
    d = Drawing(w + 70, h + 10)
    x0, y0 = 35, 5
    d.add(Rect(x0, y0, w, h, fillColor=LIGHT, strokeColor=INK, strokeWidth=1.1))
    fam = family(cell)
    d.add(String(x0 + w / 2, y0 + h - 13, SYMBOL_TEXT.get(fam, ""), fontName=FB, fontSize=10, fillColor=INK,
                 textAnchor="middle"))
    d.add(String(x0 + w / 2, y0 + 4, cell, fontName=F, fontSize=6, fillColor=colors.HexColor("#4a5868"),
                 textAnchor="middle"))
    clk = lib_cell.seq.clocked_on if lib_cell.seq else None
    neg_clk = bool(clk and "!" in clk)
    for k, p in enumerate(ins):
        y = y0 + h - (k + 1) * h / (len(ins) + 1)
        d.add(Line(x0 - 22, y, x0, y, strokeColor=INK, strokeWidth=1))
        d.add(String(x0 - 24, y - 2.5, p, fontName=F, fontSize=7.5, fillColor=INK, textAnchor="end"))
        if p == "CLK" and lib_cell.seq and lib_cell.seq.kind == "ff":
            d.add(Polygon([x0, y - 4, x0 + 6, y, x0, y + 4], fillColor=None, strokeColor=INK, strokeWidth=0.9))
            if neg_clk:
                d.add(Circle(x0 - 3, y, 2.6, fillColor=colors.white, strokeColor=INK, strokeWidth=0.9))
        if p in ("R",) or (p == "S" and fam == "DFFSR"):
            d.add(Circle(x0 - 3, y, 2.6, fillColor=colors.white, strokeColor=INK, strokeWidth=0.9))
    for k, p in enumerate(outs):
        y = y0 + h - (k + 1) * h / (len(outs) + 1)
        x = x0 + w
        if fam in INVERTING:
            d.add(Circle(x + 3, y, 2.8, fillColor=colors.white, strokeColor=INK, strokeWidth=1))
            x += 6
        d.add(Line(x, y, x0 + w + 22, y, strokeColor=INK, strokeWidth=1))
        d.add(String(x0 + w + 24, y - 2.5, p, fontName=F, fontSize=7.5, fillColor=INK))
    return d


# ----------------------------------------------------------------- content helpers
def function_rows(cell, lc):
    ins = [p for p, v in lc.pins.items() if v.direction == "input"]
    outs = [p for p, v in lc.pins.items() if v.direction == "output"]
    seq = lc.seq
    fam = family(cell)
    if seq is None:
        if not ins:
            return [["Output"], *[[f"{o} = {lc.pins[o].function}"] for o in outs]]
        head = ins + outs
        rows = [head]
        for vec in vectors(ins):
            r = [str(vec[i]) for i in ins]
            for o in outs:
                p = lc.pins[o]
                if p.three_state and eval_lib(p.three_state, vec):
                    r.append("Z")
                else:
                    r.append(str(eval_lib(p.function, vec)))
            rows.append(r)
        return rows
    if seq.kind == "latch":
        return [["CLK", "D", "Q (next)"], ["1", "0", "0"], ["1", "1", "1"], ["0", "x", "Q (hold)"]]
    if fam == "DFFSR":
        return [["R", "S", "CLK", "D", "Q (next)"], ["0", "x", "x", "x", "0 (reset dominates)"],
                ["1", "0", "x", "x", "1"], ["1", "1", "↑", "0", "0"], ["1", "1", "↑", "1", "1"],
                ["1", "1", "not ↑", "x", "Q (hold)"]]
    edge = "↓" if "!" in (seq.clocked_on or "") else "↑"
    return [["CLK", "D", "Q (next)"], [edge, "0", "0"], [edge, "1", "1"], [f"not {edge}", "x", "Q (hold)"]]


def _coords(tbl, slew, load):
    m = {"input_net_transition": slew, "total_output_net_capacitance": load,
         "constrained_pin_transition": slew, "related_pin_transition": slew, "input_transition_time": slew}
    c = {tbl.var1: m.get(tbl.var1, slew)}
    if tbl.var2:
        c[tbl.var2] = m.get(tbl.var2, load)
    return c


def timing_rows(lc):
    rows = [["Arc", "Type", "Load (pF)", "Rise delay", "Fall delay", "Rise tran.", "Fall tran."]]
    cons = [["Pin", "Check", "Related", "Rise (ns)", "Fall (ns)"]]
    for pname, pin in lc.pins.items():
        for arc in pin.timing:
            tt = arc.timing_type or "combinational"
            if any(k in arc.tables for k in ("cell_rise", "cell_fall", "rise_transition", "fall_transition")):
                for L in LOADS:
                    def v(key):
                        t = arc.tables.get(key)
                        return f"{t.at(**_coords(t, SLEW, L)):.3f}" if t else "–"
                    sense = {"positive_unate": "+", "negative_unate": "−", "non_unate": "±"}.get(
                        arc.timing_sense or "", "")
                    rows.append([f"{arc.related_pin} → {pname}", f"{tt} {sense}".strip(), f"{L:g}",
                                 v("cell_rise"), v("cell_fall"), v("rise_transition"), v("fall_transition")])
            elif any(k in arc.tables for k in ("rise_constraint", "fall_constraint")):
                def c(key):
                    t = arc.tables.get(key)
                    return f"{t.at(**_coords(t, SLEW, SLEW)):.3f}" if t else "–"
                cons.append([pname, tt, arc.related_pin, c("rise_constraint"), c("fall_constraint")])
    return rows, cons


def cell_summary(cell, lc, mac):
    outs = [p for p, v in lc.pins.items() if v.direction == "output"]
    ins = [p for p, v in lc.pins.items() if v.direction == "input"]
    func = "; ".join(f"{o} = {lc.pins[o].function}" + (f" (Z when {lc.pins[o].three_state})"
                                                       if lc.pins[o].three_state else "")
                     for o in outs if lc.pins[o].function)
    if lc.seq:
        s = lc.seq
        if s.kind == "ff":
            func = f"Q ← {s.next_state} on {s.clocked_on}" + (f"; clear when {s.clear}" if s.clear else "") + \
                   (f"; preset when {s.preset}" if s.preset else "")
        else:
            func = f"Q ← {s.data_in} while {s.enable}"
    cmax = max((lc.pins[p].capacitance or 0) for p in ins) if ins else 0
    d = None
    for o in outs:
        for arc in lc.pins[o].timing:
            if "cell_rise" in arc.tables and "cell_fall" in arc.tables:
                r = arc.tables["cell_rise"].at(**_coords(arc.tables["cell_rise"], SLEW, MIDLOAD))
                f = arc.tables["cell_fall"].at(**_coords(arc.tables["cell_fall"], SLEW, MIDLOAD))
                d = max(d or 0, (r + f) / 2)
    return {"func": func or "–", "area": lc.area, "w": mac.width, "h": mac.height, "cin_ff": cmax * 1000,
            "delay": d, "leak_nw": lc.leakage_w * 1e9, "sites": int(round(mac.width / SITE_W))}


# ----------------------------------------------------------------- page decoration
def _decor(title):
    def on_page(canv, doc):
        canv.saveState()
        w, h = A4
        canv.setFillColor(ACCENT)
        canv.rect(0, h - 9 * mm, w, 9 * mm, stroke=0, fill=1)
        canv.setFillColor(colors.white)
        canv.setFont(FB, 9)
        canv.drawString(15 * mm, h - 6 * mm, "ETRI NSPL 0.5 µm 2P3M 5 V — 12-Track Standard Cells")
        canv.setFont(F, 9)
        canv.drawRightString(w - 15 * mm, h - 6 * mm, title)
        canv.setStrokeColor(RULE)
        canv.setLineWidth(0.4)
        canv.line(15 * mm, 13.5 * mm, w - 15 * mm, 13.5 * mm)
        if LOGO_MARK.exists():
            canv.drawImage(str(LOGO_MARK), 15 * mm, 5.2 * mm, 7.5 * mm, 7.5 * mm, mask="auto")
        canv.setFillColor(colors.HexColor("#6b7785"))
        canv.setFont(FB, 7)
        canv.drawString(24 * mm, 9.8 * mm, f"ADLab · {AUTHOR['name']} · {AUTHOR['affiliation']}")
        canv.setFont(F, 6.6)
        canv.drawString(24 * mm, 6.6 * mm, f"{AUTHOR['website']} · {AUTHOR['youtube']}")
        canv.drawRightString(w - 15 * mm, 6.6 * mm, f"{PKG_NAME} v{PKG_VERSION} · ETRI-derived, licensed users only")
        canv.linkURL("https://" + AUTHOR["website"], (24 * mm, 5.8 * mm, 80 * mm, 8.8 * mm), relative=0)
        canv.drawRightString(w - 15 * mm, 9.8 * mm, f"page {doc.page}")
        canv.restoreState()
    return on_page


def _verify_rows(cell, ver):
    rows = [["Check", "Tool", "Result"]]
    v = ver.get(cell, {})
    for key, tool, label in (("drc", "magic 8.3 (etri05.tech subset)", "Layout DRC"),
                             ("lvs", "magic extract + netgen 1.5", "Layout vs. schematic"),
                             ("ng_sch", "ngspice (schematic netlist)", "Function"),
                             ("ng_pex", "ngspice (ETRI PEX netlist)", "Function"),
                             ("ng_mag", "ngspice (magic-extracted)", "Function"),
                             ("equiv", "yosys miter (Verilog vs Liberty)", "Model equivalence")):
        if key in v:
            rows.append([label, tool, v[key]])
    return rows


def corner_rows(cell, lc, corners):
    """Delay per arc at SLEW / MIDLOAD for TT and each corner Liberty."""
    rows = [["Arc", "Edge", "TT 5.0 V 25 °C", "SS 4.5 V 85 °C", "FF 5.5 V −40 °C"]]
    for pname, pin in lc.pins.items():
        for k, arc in enumerate(pin.timing):
            for key, edge in (("cell_rise", "rise"), ("cell_fall", "fall")):
                if key not in arc.tables:
                    continue
                vals = []
                for L in [None, corners.get("ss"), corners.get("ff")]:
                    a = arc if L is None else L.cells[cell].pins[pname].timing[k]
                    t = a.tables.get(key)
                    vals.append(f"{t.at(**_coords(t, SLEW, MIDLOAD)):.3f}" if t else "–")
                tt = (arc.timing_type or "").replace("combinational", "")
                rows.append([f"{arc.related_pin} → {pname}" + (f" ({tt})" if tt else ""), edge, *vals])
    return rows


def cell_story(cell, lc, mac, cdl, layout, ver, corners=None):
    corners = corners or {}
    s = []
    summ = cell_summary(cell, lc, mac)
    s.append(Paragraph(cell, ST["h1"]))
    s.append(Paragraph(f"{describe(cell)} · drive X{drive(cell)} · {COND}", ST["sub"]))
    s.append(Spacer(1, 4 * mm))
    over = [["Function", Paragraph(summ["func"], ST["cell"])],
            ["Size", f"{summ['w']:g} × {summ['h']:g} µm  ({summ['sites']} sites of {SITE_W:g} µm)"],
            ["Area (Liberty)", f"{summ['area']:.1f} µm²"],
            ["Max input cap.", f"{summ['cin_ff']:.1f} fF" if summ["cin_ff"] else "–"],
            ["Typ. delay", (f"{summ['delay']:.3f} ns TT" + "".join(
                f" · {cellsumm['delay']:.3f} {c.upper()}" for c, cellsumm in
                ((c, cell_summary(cell, L.cells[cell], mac)) for c, L in corners.items()) if cellsumm["delay"])
                + f"  ({SLEW} ns slew, {_ml()})") if summ["delay"] else "–"],
            ["Leakage", f"{summ['leak_nw']:.3f} nW"]]
    ot = _tbl(over, [30 * mm, 70 * mm], header=False, zebra=False)
    sym = symbol_drawing(cell, lc)
    top = Table([[ot, sym]], colWidths=[105 * mm, 75 * mm])
    top.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("ALIGN", (1, 0), (1, 0), "CENTER")]))
    s.append(top)

    s.append(Paragraph("Function table", ST["h2"]))
    ft = function_rows(cell, lc)
    if len(ft) > 1:
        ncol = len(ft[0])
        s.append(_tbl(ft, [min(18 * mm, 120 * mm / ncol)] * (ncol - 1) + [max(18 * mm, 30 * mm)]))

    s.append(Paragraph("Pins", ST["h2"]))
    pins = [["Pin", "Direction", "Capacitance (fF)", "Max load (pF)", "Description"]]
    for p, v in lc.pins.items():
        desc = PIN_TEXT.get(p, "")
        if p == "S":
            desc = {"MUX2": "Select (1 → A)", "HA": "Sum output", "FA": "Sum output",
                    "DFFSR": "Asynchronous set (active low)"}.get(family(cell), desc)
        pins.append([p, v.direction, f"{v.capacitance * 1000:.2f}" if v.capacitance else "–",
                     f"{v.max_capacitance:g}" if v.max_capacitance else "–", desc])
    for p in ("VDD", "VSS"):
        pins.append([p, "inout", "–", "–", PIN_TEXT[p]])
    s.append(_tbl(pins, [16 * mm, 20 * mm, 28 * mm, 26 * mm, 75 * mm], align_right_from=None))

    rows, cons = timing_rows(lc)
    if len(rows) > 1:
        s.append(Paragraph(f"Timing ({COND}; input transition {SLEW} ns; values in ns)", ST["h2"]))
        s.append(_tbl(rows, [26 * mm, 30 * mm, 20 * mm, 22 * mm, 22 * mm, 22 * mm, 22 * mm], align_right_from=2))
    if corners and len(rows) > 1:
        cr = corner_rows(cell, lc, corners)
        s.append(KeepTogether([Paragraph(f"Delay across corners (ns; {SLEW} ns slew, {_ml()} load)", ST["h2"]),
                               _tbl(cr, [44 * mm, 16 * mm, 38 * mm, 38 * mm, 38 * mm], align_right_from=2)]))
    if len(cons) > 1:
        s.append(Paragraph(f"Timing checks (data and clock transition {SLEW} ns)", ST["h2"]))
        s.append(_tbl(cons, [20 * mm, 44 * mm, 24 * mm, 26 * mm, 26 * mm], align_right_from=3))

    # layout + devices
    lay = layout_drawing(layout, cell, mac, 78 * mm, 120 * mm)
    devs = [["Device", "Type", "D", "G", "S", "W/L (µm)", "m"]]
    for (dn, d_, g, s_, _b, model, w, l, m) in (cdl.get(cell, {}).get("devices", [])):
        devs.append([dn, model.replace("mos4", "MOS").upper(), d_, g, s_, f"{w:g}/{l:g}", str(m)])
    dt = _tbl(devs, [12 * mm, 12 * mm, 15 * mm, 12 * mm, 15 * mm, 15 * mm, 7 * mm], font_size=7.0) \
        if len(devs) > 1 else Paragraph("No transistors (filler).", ST["body"])
    right = [dt, Spacer(1, 3 * mm), Paragraph("Layer key", ST["small"]), layer_legend()]
    lt = Table([[lay, right]], colWidths=[84 * mm, 96 * mm])
    lt.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP")]))
    s.append(KeepTogether([Paragraph("Layout and transistors", ST["h2"]), lt]))

    vr = _verify_rows(cell, ver)
    if len(vr) > 1:
        t = _tbl(vr, [40 * mm, 70 * mm, 70 * mm])
        st = []
        for r in range(1, len(vr)):
            txt = str(vr[r][2]).lower()
            st.append(("TEXTCOLOR", (2, r), (2, r), OK if ("pass" in txt or "match" in txt or txt.startswith("0 "))
                       else BAD if ("fail" in txt or "mismatch" in txt) else INK))
        t.setStyle(TableStyle(st))
        s.append(KeepTogether([Paragraph("Verification in this package", ST["h2"]), t]))
    return s


def build_cell_pdf(path: Path, cell, lc, mac, cdl, layout, ver, corners=None):
    doc = SimpleDocTemplate(str(path), pagesize=A4, leftMargin=15 * mm, rightMargin=15 * mm,
                            topMargin=15 * mm, bottomMargin=18 * mm, title=f"{cell} datasheet",
                            author="Prof. isn't it (ADLab, SeoulTech)", subject="ETRI 0.5um 12T standard cell")
    deco = _decor(cell)
    doc.build(cell_story(cell, lc, mac, cdl, layout, ver, corners), onFirstPage=deco, onLaterPages=deco)


def _site_text(lef) -> str:
    site = next(iter(lef.sites.values()))
    m1 = lef.layers.get("MET1")
    tracks = f" ({site.height / m1.pitch:g} MET1 tracks at {m1.pitch:g} µm)" if m1 and m1.pitch else ""
    return f"{site.height:g} µm{tracks} / core site {site.width:g} × {site.height:g} µm"


def build_databook(out_dir: Path, lib, lef, cdl, gds_path: Path, ver: dict, info: dict, corners=None) -> dict:
    corners = corners or {}
    set_points(lib, lef)
    out_dir.mkdir(parents=True, exist_ok=True)
    cells_dir = out_dir / "cells"
    cells_dir.mkdir(exist_ok=True)
    layout = kdb.Layout()
    layout.read(str(gds_path))
    cells = sorted((c for c in lib.cells if c in lef.macros), key=cell_sort_key)
    for c in cells:
        build_cell_pdf(cells_dir / f"{c}.pdf", c, lib.cells[c], lef.macros[c], cdl, layout, ver, corners)

    # front matter
    front = out_dir / "_front.pdf"
    doc = SimpleDocTemplate(str(front), pagesize=A4, leftMargin=15 * mm, rightMargin=15 * mm,
                            topMargin=15 * mm, bottomMargin=18 * mm, title="ETRI 0.5um 12T databook",
                            author="Prof. isn't it (ADLab, SeoulTech)")
    s = []
    if LOGO_WIDE.exists():
        s.append(Image(str(LOGO_WIDE), width=90 * mm, height=90 * mm * 198 / 640, hAlign="LEFT"))
    s += [Spacer(1, 14 * mm), Paragraph("ETRI 0.5 µm 12-Track<br/>Standard Cell Library", ST["cover"]),
         Spacer(1, 4 * mm),
         Paragraph(f"Databook · {PKG_NAME} v{PKG_VERSION} · {_dt.date.today().isoformat()}", ST["sub"]),
         Spacer(1, 10 * mm)]
    facts = [["Process", "ETRI NSPL 0.5 µm analog CMOS, 2 poly / 3 metal, 5 V"],
             ["Library", f"{len(cells)} cells ({sum(1 for c in cells if not lib.cells[c].is_filler)} logic, "
                         f"{sum(1 for c in cells if lib.cells[c].is_filler)} filler)"],
             ["Cell height / site", _site_text(lef)],
             ["Supply", "VDD = 5.0 V, VSS = 0 V; rails on MET1 at the cell top and bottom"],
             ["Characterization", f"ETRI-supplied Liberty ({COND}), NLDM 5 × 5 tables"
                                  + ("; SS 4.5 V 85 °C and FF 5.5 V −40 °C derived by ADLab (ngspice k-factors on "
                                     "ETRI PEX + corner models)" if corners else "")],
             ["Views", "LEF, Liberty, GDS, CDL/SPICE (ngspice), PEX SPICE, Verilog, magic, netgen, DEF example"],
             ["Open tools checked", info.get("tools_line", "")]]
    facts = [[k, Paragraph(v, ST["cell"])] for k, v in facts]
    s.append(_tbl(facts, [40 * mm, 140 * mm], header=False, zebra=False))
    s.append(Spacer(1, 8 * mm))
    s.append(Paragraph("Author", ST["h2"]))
    link = 'color="#1f5fa8"'
    s.append(_tbl([["Prepared by", Paragraph(f"<b>{AUTHOR['name']}</b>, {AUTHOR['affiliation']} — ADLab "
                                             "(Advanced beyond circuit Design Lab.)", ST["cell"])],
                   ["Website", Paragraph(f'<a href="https://{AUTHOR["website"]}" {link}>{AUTHOR["website"]}</a>',
                                         ST["cell"])],
                   ["YouTube", Paragraph(f'<a href="https://{AUTHOR["youtube"]}" {link}>{AUTHOR["youtube"]}</a>',
                                         ST["cell"])]],
                  [40 * mm, 140 * mm], header=False, zebra=False))
    s.append(Spacer(1, 6 * mm))
    s.append(Paragraph("How to read a datasheet", ST["h2"]))
    s.append(Paragraph(
        "Timing values are read from the ETRI Liberty file by bilinear interpolation at an input transition of "
        f"{SLEW} ns and the listed load capacitances; they are not re-characterized. Delays are 50 %→50 %, "
        "transitions 20 %→80 %. Capacitances are shown in fF. The layout plot is drawn from the library GDS; "
        "the dashed rectangle is the placement boundary from the LEF. The verification table lists checks run "
        "by the package builder with open-source tools; sign-off DRC/LVS must still use the ETRI Calibre decks.",
        ST["body"]))
    s.append(PageBreak())
    s.append(Paragraph("Cell summary", ST["h1"]))
    s.append(Paragraph(f"Delay = mean of rise/fall at {SLEW} ns slew and {_ml()} load; TT 5.0 V 25 °C, SS 4.5 V 85 °C, "
                       "FF 5.5 V −40 °C", ST["sub"]))
    s.append(Spacer(1, 4 * mm))
    rows = [["Cell", "Description", "Function", "W (µm)", "Area (µm²)", "Cin (fF)", "TT (ns)", "SS (ns)",
             "FF (ns)"]]
    for c in cells:
        sm = cell_summary(c, lib.cells[c], lef.macros[c])
        cd = {k: cell_summary(c, L.cells[c], lef.macros[c])["delay"] for k, L in corners.items()}
        f3 = lambda v: f"{v:.3f}" if v else "–"  # noqa: E731
        rows.append([c, Paragraph(describe(c), ST["cell"]), Paragraph(sm["func"], ST["cell"]), f"{sm['w']:g}",
                     f"{sm['area']:.1f}", f"{sm['cin_ff']:.1f}" if sm["cin_ff"] else "–",
                     f3(sm["delay"]), f3(cd.get("ss")), f3(cd.get("ff"))])
    s.append(_tbl(rows, [18 * mm, 27 * mm, 50 * mm, 12 * mm, 16 * mm, 13 * mm, 15 * mm, 15 * mm, 15 * mm],
                  align_right_from=3, font_size=7.0))
    deco = _decor("Databook")
    doc.build(s, onFirstPage=deco, onLaterPages=deco)

    book = out_dir / f"{PKG_NAME}_databook.pdf"
    w = PdfWriter()
    for page in PdfReader(str(front)).pages:
        w.add_page(page)
    start = len(w.pages)
    for c in cells:
        first = len(w.pages)
        for page in PdfReader(str(cells_dir / f"{c}.pdf")).pages:
            w.add_page(page)
        w.add_outline_item(c, first)
    w.add_metadata({"/Title": "ETRI 0.5um 12T standard cell databook", "/Author": "Prof. isn't it (ADLab, SeoulTech)"})
    with open(book, "wb") as fh:
        w.write(fh)
    front.unlink()
    return {"cells": len(cells), "databook": book.name, "databook_pages": len(w.pages), "cell_pages_from": start}
