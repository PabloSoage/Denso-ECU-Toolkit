"""Reading an ASAP2 file (``.a2l``): what it names in the calibration, by address.

Only what the viewer can show is kept: each ``CHARACTERISTIC`` (a map, a curve or a single
value) with its name, description, kind, address and size in bytes, and the ``GROUP`` it
belongs to. ``MEASUREMENT`` blocks are RAM variables; they are counted, not kept.
Knows nothing about Qt.
"""

from dataclasses import dataclass, field

#: struct format of the ASAP2 data types (big endian, the Denso order).
STRUCT = {"UBYTE": ">B", "SBYTE": ">b", "UWORD": ">H", "SWORD": ">h", "ULONG": ">I", "SLONG": ">i",
          "FLOAT32_IEEE": ">f"}

#: Bytes per value of the ASAP2 data types.
TYPE_SIZE = {
    "UBYTE": 1, "SBYTE": 1, "UWORD": 2, "SWORD": 2,
    "ULONG": 4, "SLONG": 4, "FLOAT32_IEEE": 4, "A_UINT64": 8, "A_INT64": 8, "FLOAT64_IEEE": 8,
}


@dataclass
class Characteristic:
    name: str
    description: str
    kind: str  # VALUE, CURVE, MAP, VAL_BLK, ...
    address: int
    datatype: str  # of the values (record layout FNC_VALUES), "" when unknown
    points: list = field(default_factory=list)  # axis points per axis (CURVE: 1, MAP: 2)
    groups: list = field(default_factory=list)

    @property
    def value_size(self):
        return TYPE_SIZE.get(self.datatype, 0)

    @property
    def fmt(self):
        """The struct format of one value (``>H`` when unknown)."""
        return STRUCT.get(self.datatype, ">H")

    @property
    def length(self):
        """Bytes of the values (the cells, without the axes); at least one value."""
        n = 1
        for p in self.points:
            n *= max(1, p)
        return max(1, n) * max(1, self.value_size)


@dataclass
class A2l:
    project: str = ""
    characteristics: list = field(default_factory=list)
    measurements: int = 0


def tokens(text):
    """Words and quoted strings (quotes dropped, ``\\"`` and ``""`` kept as a quote), without
    ``/* */`` and ``//`` comments."""
    out, i, n = [], 0, len(text)
    while i < n:
        c = text[i]
        if c == "/" and text.startswith("/*", i):
            j = text.find("*/", i + 2)
            i = n if j < 0 else j + 2
        elif c == "/" and text.startswith("//", i):
            j = text.find("\n", i)
            i = n if j < 0 else j + 1
        elif c == '"':
            s, i = [], i + 1
            while i < n:
                if text[i] == "\\" and i + 1 < n:
                    s.append(text[i + 1])
                    i += 2
                elif text[i] == '"' and text.startswith('""', i):
                    s.append('"')
                    i += 2
                elif text[i] == '"':
                    i += 1
                    break
                else:
                    s.append(text[i])
                    i += 1
            out.append("".join(s))
        elif c.isspace():
            i += 1
        else:
            j = i
            while j < n and not text[j].isspace() and text[j] != '"':
                j += 1
            out.append(text[i:j])
            i = j
    return out


def _number(s):
    try:
        return int(s, 16) if s.lower().startswith("0x") else int(s)
    except ValueError:
        return None


def _blocks(t):
    """(kind, body tokens) of every /begin ... /end block, nested ones included."""
    stack = []
    for i, w in enumerate(t):
        if w == "/begin" and i + 1 < len(t):
            stack.append((t[i + 1], i + 2))
        elif w == "/end" and stack:
            kind, start = stack.pop()
            yield kind, t[start:i]


def is_a2l(text):
    return "ASAP2_VERSION" in text or "/begin PROJECT" in text


def parse(text):
    """The characteristics an ASAP2 file names (see the module docstring)."""
    t = tokens(text)
    out = A2l()
    layouts, groups, chars = {}, {}, []
    for kind, b in _blocks(t):
        if kind == "PROJECT" and b:
            out.project = b[0]
        elif kind == "RECORD_LAYOUT" and b:
            # RECORD_LAYOUT name FNC_VALUES position datatype ...
            if "FNC_VALUES" in b:
                k = b.index("FNC_VALUES")
                if k + 2 < len(b):
                    layouts[b[0]] = b[k + 2]
        elif kind == "MEASUREMENT":
            out.measurements += 1
        elif kind == "GROUP" and len(b) >= 2:
            # GROUP name "desc" ... /begin REF_CHARACTERISTIC names /end REF_CHARACTERISTIC
            if "REF_CHARACTERISTIC" in b:
                k = b.index("REF_CHARACTERISTIC") + 1
                while k < len(b) and b[k] != "/end":
                    groups.setdefault(b[k], []).append(b[0])
                    k += 1
        elif kind == "CHARACTERISTIC" and len(b) >= 5:
            # CHARACTERISTIC name "desc" type address record_layout maxdiff conversion lower upper
            address = _number(b[3])
            if address is None:
                continue
            points = []
            k = 0
            while True:
                try:
                    k = b.index("AXIS_DESCR", k) + 1
                except ValueError:
                    break
                if b[k - 2] != "/begin":  # the /end of the axis before
                    continue
                # AXIS_DESCR attribute input_quantity conversion max_axis_points lower upper
                if k + 3 < len(b):
                    p = _number(b[k + 3])
                    points.append(p if p is not None else 1)
            chars.append(Characteristic(b[0], b[1], b[2], address, b[4], points))
    for c in chars:
        c.datatype = layouts.get(c.datatype, "")
        c.groups = groups.get(c.name, [])
    out.characteristics = chars
    return out


def read(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        return parse(f.read())
