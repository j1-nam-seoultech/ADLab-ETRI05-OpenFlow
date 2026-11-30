"""LEF reader (tech LEF + cell LEF subset) for the digital flow.

Internal length unit is micron (LEF values are already in microns).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class LefLayer:
    name: str
    # ROUTING | CUT | MASTERSLICE | OVERLAP (other LEF types are kept verbatim, e.g. IMPLANT)
    kind: str
    direction: str | None = None
    pitch: float | None = None
    width: float | None = None
    spacing: float | None = None
    offset: float | None = None  # track offset (first value of OFFSET)
    pitch_xy: tuple = ()        # preserve both values; legacy consumers still use pitch
    offset_xy: tuple = ()
    rule_features: list = field(default_factory=list)  # complex rules are not plain SPACING
    spacing_tables: list = field(default_factory=list)  # (parallel run lengths, [(width, spacings)])
    min_area: float | None = None
    min_enclosed_area: float | None = None  # MINENCLOSEDAREA (um2), first value
    resistance: float | None = None  # ohm/square (routing), ohm/cut (cut)
    area_capacitance: float | None = None  # pF/um^2
    edge_capacitance: float | None = None  # pF/um
    dc_current_density_average: float | None = None  # mA/um (routing), mA/cut (cut)
    thickness: float | None = None  # micron, retained from the technology LEF
    antenna: list = field(default_factory=list)  # ordered (keyword, raw arguments)


@dataclass
class LefViaRule:
    """VIARULE GENERATE: layers = [(layer, enclosure (x, y) | None, cut rect | None)]."""

    name: str
    layers: list = field(default_factory=list)
    cut_spacing: tuple | None = None  # (x, y) from "SPACING x BY y"


@dataclass
class LefSite:
    name: str
    width: float
    height: float


@dataclass
class LefPin:
    name: str
    direction: str | None = None
    use: str | None = None
    shapes: list = field(default_factory=list)  # [(layer, (x1, y1, x2, y2))]
    antenna: list = field(default_factory=list)  # preserve oxide/model and area statements


@dataclass
class LefMacro:
    name: str
    cls: str | None = None
    width: float = 0.0
    height: float = 0.0
    site: str | None = None
    symmetry: str | None = None
    pins: dict = field(default_factory=dict)
    obs: list = field(default_factory=list)


@dataclass
class LefLib:
    units_um: float = 1.0
    manufacturing_grid_um: float | None = None
    layers: dict = field(default_factory=dict)
    sites: dict = field(default_factory=dict)
    macros: dict = field(default_factory=dict)
    via_rules: dict = field(default_factory=dict)  # {name: LefViaRule}
    ndr: dict = field(default_factory=dict)  # {rule name: {layer: width}}


def _tokenize(text: str) -> list[str]:
    toks: list[str] = []
    for line in text.splitlines():
        out, inq = [], False
        for ch in line:
            if ch == '"':
                inq = not inq
            if ch == "#" and not inq:
                break
            out.append(ch)
        for m in re.finditer(r'"[^"]*"|;|[^\s;]+', "".join(out)):
            toks.append(m.group(0))
    return toks


def _stmt(toks: list[str], i: int) -> tuple[list[str], int]:
    """Collect tokens up to the next ';' starting at i. Returns (tokens, next index)."""
    j = i
    while j < len(toks) and toks[j] != ";":
        j += 1
    return toks[i:j], j + 1


def _is_end(toks: list[str], i: int, name: str) -> bool:
    return toks[i] == "END" and i + 1 < len(toks) and toks[i + 1] == name


def _parse_into(lib: LefLib, toks: list[str]) -> None:
    i, n = 0, len(toks)
    while i < n:
        t = toks[i]
        if t == "PROPERTYDEFINITIONS":
            # Declarations such as LAYER LEF58_TYPE STRING are not layer blocks.
            i += 1
            while i < n and not _is_end(toks, i, "PROPERTYDEFINITIONS"):
                i += 1
            i += 2
        elif t == "MANUFACTURINGGRID":
            st, i = _stmt(toks, i)
            lib.manufacturing_grid_um = float(st[1])
        elif t == "UNITS":
            i += 1
            while i < n and not _is_end(toks, i, "UNITS"):
                if toks[i] == "DATABASE" and i + 2 < n and toks[i + 1] == "MICRONS":
                    lib.units_um = float(toks[i + 2])
                i += 1
            i += 2
        elif t == "VIARULE" and i + 1 < n:
            i = _parse_viarule(lib, toks, i)
        elif t == "NONDEFAULTRULE" and i + 1 < n:
            i = _parse_ndr(lib, toks, i)
        elif t == "VIA" and i + 1 < n:
            # Blocks that contain nested LAYER statements; skip to their "END <name>".
            name = toks[i + 1]
            i += 2
            while i < n and not _is_end(toks, i, name):
                i += 1
            i += 2
        elif t == "LAYER" and i + 1 < n:
            name = toks[i + 1]
            i += 2
            layer = LefLayer(name, "")
            while i < n and not _is_end(toks, i, name):
                st, i = _stmt(toks, i)
                if st and st[0].startswith("ANTENNA"):
                    layer.antenna.append((st[0],tuple(st[1:])))
                    continue
                if len(st) < 2:
                    continue
                k = st[0]
                if k == "TYPE":
                    layer.kind = st[1]
                elif k == "DIRECTION":
                    layer.direction = st[1]
                elif k == "THICKNESS":
                    layer.thickness = float(st[1])
                elif k == "PITCH":
                    layer.pitch = float(st[1])
                    layer.pitch_xy = tuple(float(v) for v in st[1:])
                elif k == "WIDTH":
                    layer.width = float(st[1])
                elif k == "OFFSET":
                    layer.offset = float(st[1])  # first value (x offset) only
                    layer.offset_xy = tuple(float(v) for v in st[1:])
                elif k == "SPACING" and layer.spacing is None:
                    layer.spacing = float(st[1])  # first plain SPACING only
                elif k == "SPACINGTABLE" and st[1] == "PARALLELRUNLENGTH":
                    first = st.index("WIDTH")
                    runs = tuple(float(v) for v in st[2:first])
                    rows = []
                    pos = first
                    while pos < len(st):
                        if st[pos] != "WIDTH":
                            raise ValueError("Unsupported LEF spacing table: " + name)
                        values = tuple(float(v) for v in st[pos + 2:pos + 2 + len(runs)])
                        if len(values) != len(runs):
                            raise ValueError("Truncated LEF spacing table: " + name)
                        rows.append((float(st[pos + 1]), values))
                        pos += 2 + len(runs)
                    layer.spacing_tables.append((runs, tuple(rows)))
                elif k == "DCCURRENTDENSITY" and st[1] == "AVERAGE" and len(st) == 3:
                    layer.dc_current_density_average = float(st[2])
                elif k == "AREA":
                    layer.min_area = float(st[1])
                elif k == "MINENCLOSEDAREA" and layer.min_enclosed_area is None:
                    layer.min_enclosed_area = float(st[1])
                elif k == "RESISTANCE":
                    layer.resistance = float(st[-1])
                elif k == "EDGECAPACITANCE":
                    layer.edge_capacitance = float(st[1])
                elif k == "CAPACITANCE" and st[1] == "CPERSQDIST":
                    layer.area_capacitance = float(st[2])
                if k in ("SPACINGTABLE", "PROPERTY") or (k == "SPACING" and len(st) > 2):
                    layer.rule_features.append(" ".join(st))
            i += 2
            lib.layers[name] = layer
        elif t == "SITE" and i + 1 < n:
            name = toks[i + 1]
            i += 2
            w = h = 0.0
            while i < n and not _is_end(toks, i, name):
                st, i = _stmt(toks, i)
                if st and st[0] == "SIZE" and len(st) >= 4:
                    w, h = float(st[1]), float(st[3])
            i += 2
            lib.sites[name] = LefSite(name, w, h)
        elif t == "MACRO" and i + 1 < n:
            i = _parse_macro(lib, toks, i)
        else:
            i += 1


def _parse_viarule(lib: LefLib, toks: list[str], i: int) -> int:
    """Parse a VIARULE GENERATE block; returns the index after 'END <name>'."""
    name = toks[i + 1]
    i += 2
    n = len(toks)
    while i < n and toks[i] in ("GENERATE", "DEFAULT"):
        i += 1
    layers: list = []
    cur = None  # [layer_name, enclosure, rect]
    spacing = None
    while i < n and not _is_end(toks, i, name):
        st, i = _stmt(toks, i)
        if not st:
            continue
        k = st[0]
        if k == "LAYER" and len(st) >= 2:
            cur = [st[1], None, None]
            layers.append(cur)
        elif k == "ENCLOSURE" and cur is not None and len(st) >= 3:
            cur[1] = (float(st[1]), float(st[2]))
        elif k == "RECT" and cur is not None and len(st) >= 5:
            cur[2] = tuple(float(x) for x in st[1:5])
        elif k == "SPACING" and len(st) >= 4 and st[2] == "BY":
            spacing = (float(st[1]), float(st[3]))
    lib.via_rules[name] = LefViaRule(name, [tuple(x) for x in layers], spacing)
    return i + 2


def _parse_ndr(lib: LefLib, toks: list[str], i: int) -> int:
    """Parse a NONDEFAULTRULE block into {layer: width}; returns the index after its END."""
    name = toks[i + 1]
    i += 2
    n = len(toks)
    widths: dict = {}
    layer = None
    while i < n and not _is_end(toks, i, name):
        if toks[i] == "END":  # END <layer>
            layer = None
            i += 2
            continue
        st, i = _stmt(toks, i)
        if not st:
            continue
        if st[0] == "LAYER" and len(st) >= 2:
            layer = st[1]
            st = st[2:]  # "LAYER X WIDTH w ;" has no ';' between layer name and WIDTH
        if layer is not None and len(st) >= 2 and st[0] == "WIDTH":
            widths[layer] = float(st[1])
    lib.ndr[name] = widths
    return i + 2


def _parse_geometry(toks: list[str], i: int, out: list) -> int:
    """Parse LAYER/RECT statements up to the unnamed END of PORT/OBS; return index after END."""
    layer = None
    while i < len(toks) and toks[i] != "END":
        st, i = _stmt(toks, i)
        if not st:
            continue
        if st[0] == "LAYER":
            layer = st[1]
        elif st[0] == "RECT" and layer is not None:
            out.append((layer, tuple(float(x) for x in st[1:5])))
        # POLYGON / VIA / PATH are skipped: only axis-aligned RECT shapes are stored.
    return i + 1


def _parse_macro(lib: LefLib, toks: list[str], i: int) -> int:
    name = toks[i + 1]
    i += 2
    m = LefMacro(name)
    n = len(toks)
    while i < n and not _is_end(toks, i, name):
        k = toks[i]
        if k == "PIN":
            pname = toks[i + 1]
            i += 2
            pin = LefPin(pname)
            while i < n and not _is_end(toks, i, pname):
                if toks[i] == "PORT":
                    i = _parse_geometry(toks, i + 1, pin.shapes)
                    continue
                st, i = _stmt(toks, i)
                if len(st) >= 2 and st[0] == "DIRECTION":
                    pin.direction = st[1]
                elif len(st) >= 2 and st[0] == "USE":
                    pin.use = st[1]
                elif st and st[0].startswith("ANTENNA"):
                    pin.antenna.append((st[0],tuple(st[1:])))
            i += 2
            m.pins[pname] = pin
        elif k == "OBS":
            i = _parse_geometry(toks, i + 1, m.obs)
        else:
            st, i = _stmt(toks, i)
            if len(st) < 2:
                continue
            if st[0] == "CLASS":
                m.cls = " ".join(st[1:])
            elif st[0] == "SIZE" and len(st) >= 4:
                m.width, m.height = float(st[1]), float(st[3])
            elif st[0] == "SITE":
                m.site = st[1]
            elif st[0] == "SYMMETRY":
                m.symmetry = " ".join(st[1:])
    lib.macros[name] = m
    return i + 2


def parse_lef(*paths: Path) -> LefLib:
    """Parse one or more LEF files (tech + cell) into a single LefLib."""
    lib = LefLib()
    for p in paths:
        text = Path(p).read_text(encoding="utf-8", errors="replace")
        _parse_into(lib, _tokenize(text))
    return lib
