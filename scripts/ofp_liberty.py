"""Minimal Liberty (.lib) reader for the digital flow.

Internal units are ns, pF.  Table indices and values are converted from the
library's ``time_unit`` / ``capacitive_load_unit`` when reading.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Table:
    var1: str
    var2: str | None
    index1: list[float]
    index2: list[float]
    values: list[list[float]]

    def at(self, **coords: float) -> float:
        """Interpolate linearly at the given variables, extrapolating beyond the ends."""
        x = coords[self.var1]
        if self.var2 is None or not self.index2:
            return _interp1(self.index1, self.values[0], x)
        y = coords[self.var2]
        i, tx = _segment(self.index1, x)
        j, ty = _segment(self.index2, y)
        rows = self.values
        i1 = min(i + 1, len(self.index1) - 1)
        j1 = min(j + 1, len(self.index2) - 1)
        v00, v01 = rows[i][j], rows[i][j1]
        v10, v11 = rows[i1][j], rows[i1][j1]
        low = v00 + (v01 - v00) * ty
        high = v10 + (v11 - v10) * ty
        return low + (high - low) * tx


def _segment(index: list[float], x: float) -> tuple[int, float]:
    """Lower segment index and (unclamped) fraction of ``x`` within that segment."""
    n = len(index)
    if n < 2:
        return 0, 0.0
    i = 0
    while i < n - 2 and x >= index[i + 1]:
        i += 1
    span = index[i + 1] - index[i]
    return i, (x - index[i]) / span if span else 0.0


def _interp1(index: list[float], row: list[float], x: float) -> float:
    if len(index) < 2:
        return row[0]
    i, t = _segment(index, x)
    return row[i] + (row[i + 1] - row[i]) * t


@dataclass
class TimingArc:
    related_pin: str
    timing_type: str
    timing_sense: str
    tables: dict[str, Table] = field(default_factory=dict)


@dataclass
class Pin:
    name: str
    direction: str
    capacitance: float = 0.0
    function: str | None = None
    max_capacitance: float | None = None
    max_transition: float | None = None
    three_state: str | None = None
    timing: list[TimingArc] = field(default_factory=list)


@dataclass
class SeqSpec:
    kind: str
    out: str
    out_inv: str
    next_state: str | None = None
    clocked_on: str | None = None
    enable: str | None = None
    data_in: str | None = None
    clear: str | None = None
    preset: str | None = None


@dataclass
class Cell:
    name: str
    area: float
    pins: dict[str, Pin] = field(default_factory=dict)
    seq: SeqSpec | None = None
    is_filler: bool = False
    leakage_w: float = 0.0   # cell_leakage_power (else default_cell_leakage_power) in W


@dataclass
class Library:
    name: str
    time_unit_ns: float
    cap_unit_pf: float
    cells: dict[str, Cell] = field(default_factory=dict)
    # Library-level corner statements as written in the source (strings/lists):
    # nom_*, default_operating_conditions, operating_conditions{}, voltage_map.
    header: dict = field(default_factory=dict)


# --------------------------------------------------------------------------
# Generic Liberty syntax tree
# --------------------------------------------------------------------------

_TOKEN_RE = re.compile(r'"((?:[^"\\]|\\.)*)"|([{}();:,])|([^\s{}();:,"]+)')
_TABLE_KINDS = ("cell_rise", "cell_fall", "rise_transition", "fall_transition",
                "rise_constraint", "fall_constraint")


@dataclass
class _Group:
    kind: str
    args: list[str]
    attrs: dict[str, str] = field(default_factory=dict)
    complex: dict[str, list[str]] = field(default_factory=dict)
    groups: list["_Group"] = field(default_factory=list)
    multi: dict = field(default_factory=dict)   # every occurrence of a complex attribute


def _tokenize(text: str) -> list[tuple[str, str]]:
    text = re.sub(r"/\*.*?\*/", " ", text, flags=re.S)
    text = re.sub(r"\\\r?\n", " ", text)
    tokens: list[tuple[str, str]] = []
    for m in _TOKEN_RE.finditer(text):
        if m.group(1) is not None:
            tokens.append(("str", m.group(1)))
        elif m.group(2) is not None:
            tokens.append(("p", m.group(2)))
        else:
            tokens.append(("w", m.group(3)))
    return tokens


def _parse_group_body(tokens: list[tuple[str, str]], pos: int, grp: _Group) -> int:
    """Parse statements until the closing brace; return the position after it."""
    n = len(tokens)
    while pos < n:
        kind, val = tokens[pos]
        if (kind, val) == ("p", "}"):
            return pos + 1
        if kind == "p":  # stray punctuation
            pos += 1
            continue
        name = val
        pos += 1
        if pos >= n:
            break
        if tokens[pos] == ("p", ":"):
            pos += 1
            parts: list[str] = []
            while pos < n and tokens[pos] not in (("p", ";"), ("p", "}")):
                parts.append(tokens[pos][1])
                pos += 1
            if pos < n and tokens[pos] == ("p", ";"):
                pos += 1
            grp.attrs[name] = " ".join(parts)
        elif tokens[pos] == ("p", "("):
            pos += 1
            args: list[str] = []
            while pos < n and tokens[pos] != ("p", ")"):
                if tokens[pos] != ("p", ","):
                    args.append(tokens[pos][1])
                pos += 1
            pos += 1  # ')'
            if pos < n and tokens[pos] == ("p", "{"):
                child = _Group(name, args)
                pos = _parse_group_body(tokens, pos + 1, child)
                grp.groups.append(child)
            else:
                if pos < n and tokens[pos] == ("p", ";"):
                    pos += 1
                grp.complex[name] = args
                grp.multi.setdefault(name, []).append(args)
    return pos


def _parse_tree(path: Path) -> _Group:
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    root = _Group("root", [])
    _parse_group_body(_tokenize(text), 0, root)
    for g in root.groups:
        if g.kind == "library":
            return g
    raise ValueError(f"no library group in {path}")


# --------------------------------------------------------------------------
# Semantic extraction
# --------------------------------------------------------------------------

_TIME_UNITS = {"s": 1e9, "ms": 1e6, "us": 1e3, "ns": 1.0, "ps": 1e-3, "fs": 1e-6}
_POWER_UNITS = {"w": 1.0, "mw": 1e-3, "uw": 1e-6, "nw": 1e-9, "pw": 1e-12}
_CAP_UNITS = {"f": 1e12, "pf": 1.0, "ff": 1e-3}

_Template = tuple[str | None, str | None, list[float], list[float]]


def _num(text: str | None, default: float | None = None) -> float | None:
    if text is None:
        return default
    try:
        return float(text.strip().strip('"'))
    except ValueError:
        return default


def _unit(text: str | None, table: dict[str, float]) -> float:
    if not text:
        return 1.0
    m = re.match(r"\s*([0-9.eE+-]+)\s*([A-Za-z]+)", text.strip().strip('"'))
    if not m or m.group(2).lower() not in table:
        return 1.0
    return float(m.group(1)) * table[m.group(2).lower()]


def _floats(args: list[str]) -> list[float]:
    out: list[float] = []
    for a in args:
        for part in a.split(","):
            part = part.strip()
            if part:
                out.append(float(part))
    return out


def _strip(text: str | None) -> str | None:
    return None if text is None else text.strip().strip('"')


def _axis_scale(var: str | None, t_scale: float, c_scale: float) -> float:
    if var is None:
        return 1.0
    if "capacitance" in var:
        return c_scale
    if "transition" in var or var.endswith("_time"):
        return t_scale
    return 1.0


def _build_table(grp: _Group, templates: dict[str, _Template],
                 t_scale: float, c_scale: float) -> Table | None:
    tname = grp.args[0] if grp.args else ""
    var1, var2, idx1, idx2 = templates.get(tname, (None, None, [], []))
    # Cell-local indices win over template indices; variable names come from the template.
    if "index_1" in grp.complex:
        idx1 = _floats(grp.complex["index_1"])
    if "index_2" in grp.complex:
        idx2 = _floats(grp.complex["index_2"])
    if "values" not in grp.complex or not idx1:
        return None
    rows = [_floats([a]) for a in grp.complex["values"]]
    var1 = var1 or "index_1"
    if idx2 and var2 is None:
        var2 = "index_2"
    index1 = [v * _axis_scale(var1, t_scale, c_scale) for v in idx1]
    index2 = [v * _axis_scale(var2, t_scale, c_scale) for v in idx2]
    values = [[v * t_scale for v in row] for row in rows]
    if not idx2:
        values = [[v for row in values for v in row]]
        var2 = None
    return Table(var1, var2, index1, index2, values)


def _build_pin(grp: _Group, templates: dict[str, _Template], t_scale: float, c_scale: float) -> Pin:
    a = grp.attrs
    pin = Pin(
        name=grp.args[0] if grp.args else "",
        direction=_strip(a.get("direction")) or "",
        capacitance=(_num(a.get("capacitance"), 0.0) or 0.0) * c_scale,
        function=_strip(a.get("function")),
        three_state=_strip(a.get("three_state")),
    )
    mc = _num(a.get("max_capacitance"))
    pin.max_capacitance = None if mc is None else mc * c_scale
    mt = _num(a.get("max_transition"))
    pin.max_transition = None if mt is None else mt * t_scale
    for tg in grp.groups:
        if tg.kind != "timing":
            continue
        arc = TimingArc(
            related_pin=_strip(tg.attrs.get("related_pin")) or "",
            timing_type=_strip(tg.attrs.get("timing_type")) or "combinational",
            timing_sense=_strip(tg.attrs.get("timing_sense")) or "",
        )
        for table_grp in tg.groups:
            if table_grp.kind in _TABLE_KINDS:
                table = _build_table(table_grp, templates, t_scale, c_scale)
                if table is not None:
                    arc.tables[table_grp.kind] = table
        pin.timing.append(arc)
    return pin


def _build_cell(grp: _Group, templates: dict[str, _Template], t_scale: float, c_scale: float,
                leak_scale: float = 1e-12, leak_default: float = 0.0) -> Cell:
    cell = Cell(name=grp.args[0] if grp.args else "", area=_num(grp.attrs.get("area"), 0.0) or 0.0)
    for sub in grp.groups:
        if sub.kind == "pin":
            pin = _build_pin(sub, templates, t_scale, c_scale)
            cell.pins[pin.name] = pin
        elif sub.kind in ("ff", "latch") and len(sub.args) >= 2:
            s = sub.attrs
            cell.seq = SeqSpec(
                kind=sub.kind, out=sub.args[0], out_inv=sub.args[1],
                next_state=_strip(s.get("next_state")), clocked_on=_strip(s.get("clocked_on")),
                enable=_strip(s.get("enable")), data_in=_strip(s.get("data_in")),
                clear=_strip(s.get("clear")), preset=_strip(s.get("preset")),
            )
    leak = _num(grp.attrs.get("cell_leakage_power"), None)
    cell.leakage_w = (leak_default if leak is None else leak) * leak_scale
    flag = (_strip(grp.attrs.get("is_filler_cell")) or "").lower() == "true"
    cell.is_filler = flag or (not cell.pins and cell.name.upper().startswith("FILL"))
    return cell


def _voltage_map(lib_grp) -> dict:
    """{supply pin: volts} of the library's ``voltage_map`` statements."""
    out = {}
    for item in getattr(lib_grp, "multi", {}).get("voltage_map", ()):
        if len(item) >= 2:
            out[_strip(item[0])] = _num(item[1], None)
    return out


def parse_liberty(path: Path) -> Library:
    lib_grp = _parse_tree(Path(path))
    t_scale = _unit(lib_grp.attrs.get("time_unit"), _TIME_UNITS)
    cu = lib_grp.complex.get("capacitive_load_unit", ["1", "pf"])
    c_scale = 1.0
    if len(cu) >= 2:
        c_scale = (_num(cu[0], 1.0) or 1.0) * _CAP_UNITS.get(cu[1].lower(), 1.0)
    leak_scale = _unit(lib_grp.attrs.get("leakage_power_unit"), _POWER_UNITS)         if lib_grp.attrs.get("leakage_power_unit") else 1e-12   # Liberty default unit: 1 pW
    leak_default = _num(lib_grp.attrs.get("default_cell_leakage_power"), 0.0) or 0.0
    templates: dict[str, _Template] = {}
    for g in lib_grp.groups:
        if g.kind == "lu_table_template" and g.args:
            templates[g.args[0]] = (
                _strip(g.attrs.get("variable_1")), _strip(g.attrs.get("variable_2")),
                _floats(g.complex.get("index_1", [])), _floats(g.complex.get("index_2", [])),
            )
    lib = Library(name=lib_grp.args[0] if lib_grp.args else "",
                  time_unit_ns=t_scale, cap_unit_pf=c_scale)
    oc = {g.args[0]: dict(g.attrs) for g in lib_grp.groups if g.kind == "operating_conditions" and g.args}
    lib.header = dict({k: lib_grp.attrs[k] for k in ("nom_voltage", "nom_temperature", "nom_process",
                                                    "default_operating_conditions", "time_unit") if k in lib_grp.attrs},
                      capacitive_load_unit=list(cu), operating_conditions=oc,
                      voltage_map=_voltage_map(lib_grp))
    for g in lib_grp.groups:
        if g.kind == "cell":
            cell = _build_cell(g, templates, t_scale, c_scale, leak_scale, leak_default)
            lib.cells[cell.name] = cell
    return lib
