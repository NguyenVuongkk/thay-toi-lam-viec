"""Bộ đọc Gerber RS-274X (kèm thuộc tính X2) đủ dùng cho file xuất từ KiCad, Altium,
Eagle, EasyEDA.

Hỗ trợ: %FS%, %MO%, %AD% (C, R, O, P và macro %AM% cơ bản), D01/D02/D03, G01/G02/G03
(G74/G75), G36/G37 (vùng tô), %LPD/%LPC% (lớp âm: vùng clear khoét/xóa pad nằm dưới),
%SR% (lặp bước — panel), G70/G71, G90/G91, thuộc tính %TF/%TA (kể cả dạng chú thích
``G04 #@! TF...``).

Mọi tọa độ trả về đã đổi sang mm, giữ nguyên gốc tọa độ của file.
"""
from __future__ import annotations

import ast
import math
import operator
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from smtjig.models import Pad, Point

MAX_WARNINGS = 30
_CELL = 2.0                         # ô lưới (mm) cho chỉ mục vùng clear
ARC_STEP_DEG = 5.0


# ---------------------------------------------------------------- cấu trúc dữ liệu
@dataclass
class Aperture:
    """Khẩu độ (aperture). w/h: kích thước khung bao (mm); cx/cy: tâm khung bao lệch so
    với điểm flash (chỉ khác 0 với macro lệch tâm)."""
    code: int
    shape: str                      # C / R / O / P / M (macro)
    params: list[float] = field(default_factory=list)
    w: float = 0.0
    h: float = 0.0
    cx: float = 0.0
    cy: float = 0.0
    macro: str = ""
    function: str = ""              # TA.AperFunction (SMDPad, ViaPad, ComponentPad...)

    @property
    def pad_shape(self) -> str:
        if self.shape == "C":
            return "circle"
        if self.shape == "R":
            return "rect"
        if self.shape == "O":
            return "obround"
        name = self.macro.upper()
        if "RECT" in name:
            return "rect"
        if "OVAL" in name or "OBROUND" in name:
            return "obround"
        if "CIRC" in name:
            return "circle"
        return "poly"

    @property
    def width(self) -> float:
        """Bề rộng nét vẽ khi dùng aperture để vẽ đường."""
        return min(self.w, self.h) if self.shape in ("R", "O", "M") else self.w


@dataclass
class Flash:
    x: float
    y: float
    aperture: Aperture
    dark: bool = True
    seq: int = 0                    # thứ tự vẽ (để áp lớp clear vẽ sau)

    @property
    def w(self) -> float:
        return self.aperture.w

    @property
    def h(self) -> float:
        return self.aperture.h


@dataclass
class Draw:
    """Đường vẽ (đoạn thẳng/cung đã rời rạc hóa) dưới dạng polyline."""
    points: list[Point]
    width: float = 0.0
    dark: bool = True
    aperture: int = 0
    seq: int = 0


@dataclass
class Region:
    """Vùng tô G36/G37 (đa giác kín, không lặp điểm cuối)."""
    points: list[Point]
    dark: bool = True
    seq: int = 0


@dataclass
class StepRepeat:
    """Khối lặp bước %SR%: nx × ny bản, bước dx/dy (mm)."""
    nx: int
    ny: int
    dx: float
    dy: float

    @property
    def copies(self) -> int:
        return self.nx * self.ny

    def offsets(self) -> list[Point]:
        return [(i * self.dx, j * self.dy) for j in range(self.ny) for i in range(self.nx)]


def _box_of(obj) -> tuple[float, float, float, float]:
    """Khung bao (minx, miny, maxx, maxy) của Flash/Draw/Region."""
    if isinstance(obj, Flash):
        cx, cy = obj.x + obj.aperture.cx, obj.y + obj.aperture.cy
        return cx - obj.w / 2, cy - obj.h / 2, cx + obj.w / 2, cy + obj.h / 2
    r = obj.width / 2 if isinstance(obj, Draw) else 0.0
    xs = [p[0] for p in obj.points]
    ys = [p[1] for p in obj.points]
    return min(xs) - r, min(ys) - r, max(xs) + r, max(ys) + r


def _pt_in_poly(x: float, y: float, poly: list[Point]) -> bool:
    inside = False
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / ((y2 - y1) or 1e-12) + x1:
            inside = not inside
    return inside


def _seg_dist(px: float, py: float, a: Point, b: Point) -> float:
    ax, ay = a
    bx, by = b
    dx, dy = bx - ax, by - ay
    L2 = dx * dx + dy * dy
    t = 0.0 if L2 < 1e-18 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / L2))
    return math.hypot(px - ax - t * dx, py - ay - t * dy)


def _clear_covers(c, x: float, y: float) -> bool:
    """Điểm (x, y) có nằm trong vùng clear c không."""
    if isinstance(c, Flash):
        b = _box_of(c)
        if c.aperture.pad_shape == "circle":
            return math.hypot(x - (b[0] + b[2]) / 2, y - (b[1] + b[3]) / 2) <= c.w / 2 + 1e-9
        return b[0] - 1e-9 <= x <= b[2] + 1e-9 and b[1] - 1e-9 <= y <= b[3] + 1e-9
    if isinstance(c, Region):
        return _pt_in_poly(x, y, c.points)
    r = c.width / 2
    return any(_seg_dist(x, y, c.points[i], c.points[i + 1]) <= r + 1e-9
               for i in range(len(c.points) - 1))


@dataclass
class GerberLayer:
    path: Optional[Path] = None
    units: str = "mm"
    flashes: list[Flash] = field(default_factory=list)
    draws: list[Draw] = field(default_factory=list)
    regions: list[Region] = field(default_factory=list)
    apertures: dict[int, Aperture] = field(default_factory=dict)
    attributes: dict[str, list[str]] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    step_repeats: list[StepRepeat] = field(default_factory=list)
    has_clear: bool = False         # có dùng %LPC%

    def panel(self) -> Optional[StepRepeat]:
        """Khối lặp bước lớn nhất (nếu file là panel), None nếu không."""
        srs = [s for s in self.step_repeats if s.copies > 1]
        return max(srs, key=lambda s: s.copies) if srs else None

    def _clears(self) -> dict[tuple[int, int], list]:
        """Chỉ mục lưới (ô 2 mm) các đối tượng clear (LPC) để tra nhanh."""
        idx: dict[tuple[int, int], list] = {}
        for o in (*self.flashes, *self.draws, *self.regions):
            if o.dark:
                continue
            if isinstance(o, (Draw, Region)) and not o.points:
                continue
            b = _box_of(o)
            for i in range(int(math.floor(b[0] / _CELL)), int(math.floor(b[2] / _CELL)) + 1):
                for j in range(int(math.floor(b[1] / _CELL)), int(math.floor(b[3] / _CELL)) + 1):
                    idx.setdefault((i, j), []).append(o)
        return idx

    def _visible(self, obj, index: dict) -> tuple[bool, tuple[float, float, float, float]]:
        """Áp các vùng clear vẽ SAU đối tượng: trả (còn thấy, khung bao còn lại).

        Bị che hết (tâm + 4 góc nằm trong vùng clear) -> ẩn. Bị cắt một phía (vùng clear
        phủ trọn một cạnh) -> thu khung bao lại; các trường hợp khác giữ nguyên.
        """
        b = _box_of(obj)
        cand: dict[int, object] = {}
        for i in range(int(math.floor(b[0] / _CELL)), int(math.floor(b[2] / _CELL)) + 1):
            for j in range(int(math.floor(b[1] / _CELL)), int(math.floor(b[3] / _CELL)) + 1):
                for c in index.get((i, j), ()):
                    if c.seq > obj.seq:
                        cand[id(c)] = c
        for c in sorted(cand.values(), key=lambda o: o.seq):
            cb = _box_of(c)
            if cb[0] >= b[2] or cb[2] <= b[0] or cb[1] >= b[3] or cb[3] <= b[1]:
                continue
            cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
            if isinstance(obj, Flash) and obj.aperture.pad_shape == "circle":
                rr = obj.w / 2 * 0.7071
                probe = [(cx - rr, cy - rr), (cx + rr, cy - rr), (cx + rr, cy + rr), (cx - rr, cy + rr)]
            else:
                probe = [(b[0], b[1]), (b[2], b[1]), (b[2], b[3]), (b[0], b[3])]
            if _clear_covers(c, cx, cy) and all(_clear_covers(c, x, y) for x, y in probe):
                return False, b
            if isinstance(c, Draw) or (isinstance(c, Flash) and c.aperture.pad_shape == "circle"):
                continue
            # vùng clear chữ nhật phủ trọn chiều Y (hoặc X) -> cắt khung bao theo X (hoặc Y)
            if cb[1] <= b[1] + 1e-9 and cb[3] >= b[3] - 1e-9:
                if cb[0] <= b[0] + 1e-9:
                    b = (cb[2], b[1], b[2], b[3])
                elif cb[2] >= b[2] - 1e-9:
                    b = (b[0], b[1], cb[0], b[3])
            elif cb[0] <= b[0] + 1e-9 and cb[2] >= b[2] - 1e-9:
                if cb[1] <= b[1] + 1e-9:
                    b = (b[0], cb[3], b[2], b[3])
                elif cb[3] >= b[3] - 1e-9:
                    b = (b[0], b[1], b[2], cb[1])
            if b[2] - b[0] <= 1e-6 or b[3] - b[1] <= 1e-6:
                return False, b
        return True, b

    # ------------------------------------------------------------ truy vấn
    def file_function(self) -> list[str]:
        """Giá trị %TF.FileFunction (ví dụ ['Paste', 'Top']), rỗng nếu không có."""
        return self.attributes.get("FileFunction", [])

    def is_empty(self) -> bool:
        return not (self.flashes or self.draws or self.regions)

    def bbox(self) -> Optional[tuple[float, float, float, float]]:
        """Khung bao (minx, miny, maxx, maxy) của mọi đối tượng sáng (dark)."""
        xs: list[float] = []
        ys: list[float] = []
        for f in self.flashes:
            if f.dark:
                cx, cy = f.x + f.aperture.cx, f.y + f.aperture.cy
                xs += [cx - f.w / 2, cx + f.w / 2]
                ys += [cy - f.h / 2, cy + f.h / 2]
        for d in self.draws:
            if d.dark:
                r = d.width / 2
                for x, y in d.points:
                    xs += [x - r, x + r]
                    ys += [y - r, y + r]
        for rg in self.regions:
            if rg.dark:
                for x, y in rg.points:
                    xs.append(x)
                    ys.append(y)
        if not xs:
            return None
        return min(xs), min(ys), max(xs), max(ys)

    def polylines(self, include_regions: bool = True) -> list[list[Point]]:
        """Các đường (tâm nét) của lớp: đường vẽ + biên vùng tô (đã khép kín)."""
        out = [list(d.points) for d in self.draws if d.dark and len(d.points) >= 2]
        if include_regions:
            for rg in self.regions:
                if rg.dark and len(rg.points) >= 3:
                    out.append(list(rg.points) + [rg.points[0]])
        return out

    def to_pads(self, side: str = "top", include_regions: bool = True,
                skip_functions: tuple[str, ...] = ()) -> list[Pad]:
        """Chuyển flash (và vùng tô nhỏ) thành Pad. Bỏ qua đối tượng clear (LPC)."""
        pads: list[Pad] = []
        clears = self._clears() if self.has_clear else {}
        for f in self.flashes:
            if not f.dark or f.w <= 0 or f.h <= 0:
                continue
            if skip_functions and f.aperture.function in skip_functions:
                continue
            if clears:
                ok, b = self._visible(f, clears)
                if not ok:
                    continue
                shape = f.aperture.pad_shape
                if abs((b[2] - b[0]) - f.w) > 1e-6 or abs((b[3] - b[1]) - f.h) > 1e-6:
                    shape = "rect" if shape == "rect" else "poly"
                pads.append(Pad(x=(b[0] + b[2]) / 2, y=(b[1] + b[3]) / 2, w=b[2] - b[0],
                                h=b[3] - b[1], side=side, shape=shape))
                continue
            pads.append(Pad(x=f.x + f.aperture.cx, y=f.y + f.aperture.cy, w=f.w, h=f.h,
                            side=side, shape=f.aperture.pad_shape))
        if include_regions:
            for rg in self.regions:
                if not rg.dark or len(rg.points) < 3:
                    continue
                if clears:
                    ok, b = self._visible(rg, clears)
                    if not ok:
                        continue
                else:
                    b = _box_of(rg)
                xs, ys = (b[0], b[2]), (b[1], b[3])
                w, h = max(xs) - min(xs), max(ys) - min(ys)
                if w <= 0 or h <= 0 or w > 30 or h > 30:   # vùng phủ đồng lớn: không phải pad
                    continue
                pads.append(Pad(x=(max(xs) + min(xs)) / 2, y=(max(ys) + min(ys)) / 2,
                                w=w, h=h, side=side, shape="poly"))
        return pads


# ---------------------------------------------------------------- biểu thức macro
_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
        ast.Div: operator.truediv}


def _eval_expr(expr: str, variables: dict[int, float]) -> float:
    """Tính biểu thức số học trong macro (hỗ trợ $n, + - x / và ngoặc)."""
    s = expr.strip()
    if not s:
        return 0.0
    s = re.sub(r"\$(\d+)", lambda m: repr(float(variables.get(int(m.group(1)), 0.0))), s)
    s = s.replace("x", "*").replace("X", "*")

    def ev(node):
        if isinstance(node, ast.Expression):
            return ev(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return float(node.value)
        if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
            return _OPS[type(node.op)](ev(node.left), ev(node.right))
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
            v = ev(node.operand)
            return -v if isinstance(node.op, ast.USub) else v
        raise ValueError(f"biểu thức không hỗ trợ: {expr}")

    return ev(ast.parse(s, mode="eval"))


def _rot(pts: list[Point], deg: float) -> list[Point]:
    if not deg:
        return pts
    a = math.radians(deg)
    c, s = math.cos(a), math.sin(a)
    return [(x * c - y * s, x * s + y * c) for x, y in pts]


def _macro_bbox(body: list[str], params: list[float]) -> Optional[tuple[float, float, float, float]]:
    """Khung bao của macro sau khi thay tham số. Trả None nếu không tính được."""
    var = {i + 1: v for i, v in enumerate(params)}
    pts: list[Point] = []
    for prim in body:
        prim = prim.strip()
        if not prim:
            continue
        if prim.startswith("0 ") or prim == "0" or prim.startswith("0\t"):
            continue                                   # chú thích
        m = re.match(r"^\$(\d+)\s*=\s*(.+)$", prim)
        if m:
            var[int(m.group(1))] = _eval_expr(m.group(2), var)
            continue
        parts = [p for p in prim.split(",")]
        try:
            code = int(_eval_expr(parts[0], var))
            a = [_eval_expr(p, var) for p in parts[1:]]
        except Exception:
            continue
        try:
            if code == 1:                              # circle: exp, d, cx, cy[, rot]
                if a[0] == 0:
                    continue
                d, cx, cy = a[1], a[2], a[3]
                rot = a[4] if len(a) > 4 else 0.0
                (cx, cy), = _rot([(cx, cy)], rot)
                pts += [(cx - d / 2, cy - d / 2), (cx + d / 2, cy + d / 2)]
            elif code in (2, 20):                      # vector line
                if a[0] == 0:
                    continue
                w, sx, sy, ex, ey = a[1:6]
                rot = a[6] if len(a) > 6 else 0.0
                L = math.hypot(ex - sx, ey - sy) or 1e-9
                nx, ny = -(ey - sy) / L * w / 2, (ex - sx) / L * w / 2
                pts += _rot([(sx + nx, sy + ny), (sx - nx, sy - ny),
                             (ex + nx, ey + ny), (ex - nx, ey - ny)], rot)
            elif code == 21:                           # center line: exp, w, h, cx, cy, rot
                if a[0] == 0:
                    continue
                w, h, cx, cy = a[1:5]
                rot = a[5] if len(a) > 5 else 0.0
                pts += _rot([(cx - w / 2, cy - h / 2), (cx + w / 2, cy - h / 2),
                             (cx + w / 2, cy + h / 2), (cx - w / 2, cy + h / 2)], rot)
            elif code == 22:                           # lower-left line (cũ)
                if a[0] == 0:
                    continue
                w, h, x, y = a[1:5]
                rot = a[5] if len(a) > 5 else 0.0
                pts += _rot([(x, y), (x + w, y), (x + w, y + h), (x, y + h)], rot)
            elif code == 4:                            # outline
                if a[0] == 0:
                    continue
                n = int(a[1])
                coords = a[2:2 + 2 * (n + 1)]
                rot = a[2 + 2 * (n + 1)] if len(a) > 2 + 2 * (n + 1) else 0.0
                poly = [(coords[i], coords[i + 1]) for i in range(0, len(coords) - 1, 2)]
                pts += _rot(poly, rot)
            elif code == 5:                            # polygon: exp, n, cx, cy, d, rot
                if a[0] == 0:
                    continue
                cx, cy, d = a[2], a[3], a[4]
                rot = a[5] if len(a) > 5 else 0.0
                (cx, cy), = _rot([(cx, cy)], rot)
                pts += [(cx - d / 2, cy - d / 2), (cx + d / 2, cy + d / 2)]
            elif code in (6, 7):                       # moiré / thermal: cx, cy, outer d
                cx, cy, d = a[0], a[1], a[2]
                if code == 6 and len(a) > 7:
                    d = max(d, a[7])
                rot = a[-1] if len(a) > 5 else 0.0
                (cx, cy), = _rot([(cx, cy)], rot)
                pts += [(cx - d / 2, cy - d / 2), (cx + d / 2, cy + d / 2)]
        except (IndexError, ValueError, ZeroDivisionError):
            continue
    if not pts:
        return None
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return min(xs), min(ys), max(xs), max(ys)


# ---------------------------------------------------------------- parser
class _Parser:
    def __init__(self, layer: GerberLayer):
        self.L = layer
        self.int_x, self.dec_x, self.int_y, self.dec_y = 3, 6, 3, 6
        self.zero = "L"
        self.incremental = False
        self.scale = 1.0                # inch -> mm = 25.4
        self.units_set = False
        self.macros: dict[str, list[str]] = {}
        self.cur_ap: Optional[Aperture] = None
        self.x = 0.0
        self.y = 0.0
        self.interp = 1                 # 1 linear, 2 cw, 3 ccw
        self.quadrant = 75
        self.dark = True
        self.region = False
        self.contour: list[Point] = []
        self.last_d = 2
        self.pending_aperfunc = ""
        self.open_draw: Optional[Draw] = None
        self._warned: set[str] = set()
        self.seq = 0
        self.sr: Optional[tuple[StepRepeat, int, int, int]] = None   # khối SR đang mở

    def next_seq(self) -> int:
        self.seq += 1
        return self.seq

    # ------------------------------------------------ lặp bước %SR%
    def open_sr(self, c: str) -> None:
        self.close_sr()
        self.close_draw()
        mx = re.search(r"X(\d+)", c)
        my = re.search(r"Y(\d+)", c)
        mi = re.search(r"I([+-]?[\d.]+)", c)
        mj = re.search(r"J([+-]?[\d.]+)", c)
        nx = int(mx.group(1)) if mx else 1
        ny = int(my.group(1)) if my else 1
        if nx <= 1 and ny <= 1:
            return
        sr = StepRepeat(nx=max(1, nx), ny=max(1, ny),
                        dx=float(mi.group(1)) * self.scale if mi else 0.0,
                        dy=float(mj.group(1)) * self.scale if mj else 0.0)
        self.sr = (sr, len(self.L.flashes), len(self.L.draws), len(self.L.regions))

    def close_sr(self) -> None:
        """Nhân bản các đối tượng trong khối SR theo lưới nx × ny."""
        if self.sr is None:
            return
        self.close_draw()
        if self.region:
            self.finish_contour()
        sr, f0, d0, r0 = self.sr
        self.sr = None
        L = self.L
        fl, dr, rg = L.flashes[f0:], L.draws[d0:], L.regions[r0:]
        if not (fl or dr or rg):
            return
        L.step_repeats.append(sr)
        # giữ thứ tự vẽ: mỗi bản lặp vẽ sau bản trước (đúng chuẩn Gerber)
        span = self.seq
        for k, (ox, oy) in enumerate(sr.offsets()):
            if k == 0:
                continue
            base = span * k
            L.flashes.extend(Flash(f.x + ox, f.y + oy, f.aperture, f.dark, f.seq + base) for f in fl)
            L.draws.extend(Draw([(x + ox, y + oy) for x, y in d.points], d.width, d.dark, d.aperture,
                                d.seq + base) for d in dr)
            L.regions.extend(Region([(x + ox, y + oy) for x, y in r.points], r.dark, r.seq + base)
                             for r in rg)
        self.seq = span * sr.copies

    # ------------------------------------------------ tiện ích
    def warn(self, msg: str) -> None:
        if msg in self._warned:
            return
        self._warned.add(msg)
        if len(self.L.warnings) < MAX_WARNINGS:
            self.L.warnings.append(msg)

    def num(self, s: str, axis: str) -> float:
        """Đổi chuỗi tọa độ sang mm theo %FS%."""
        if "." in s:
            v = float(s)
        else:
            neg = s.startswith("-")
            digits = s.lstrip("+-")
            ints, decs = (self.int_x, self.dec_x) if axis in "XI" else (self.int_y, self.dec_y)
            if self.zero == "T":
                digits = digits.ljust(ints + decs, "0")
            v = int(digits or "0") / (10 ** decs)
            if neg:
                v = -v
        return v * self.scale

    def set_units(self, inch: bool) -> None:
        self.scale = 25.4 if inch else 1.0
        self.L.units = "inch" if inch else "mm"
        self.units_set = True

    # ------------------------------------------------ lệnh mở rộng %...%
    def extended(self, block: str) -> None:
        cmds = [c for c in block.split("*")]
        if block.startswith("AM"):
            name = cmds[0][2:].strip()
            self.macros[name] = [c.strip() for c in cmds[1:] if c.strip()]
            return
        for c in cmds:
            c = c.strip()
            if not c:
                continue
            try:
                self.ext_one(c)
            except Exception as e:  # noqa: BLE001
                self.warn(f"Không hiểu lệnh %{c[:30]}%: {e}")

    def ext_one(self, c: str) -> None:
        if c.startswith("FS"):
            m = re.match(r"FS([LTD])?([AI])?.*?X(\d)(\d)Y(\d)(\d)", c)
            if m:
                self.zero = m.group(1) or "L"
                if self.zero == "D":
                    self.zero = "L"
                self.incremental = m.group(2) == "I"
                self.int_x, self.dec_x = int(m.group(3)), int(m.group(4))
                self.int_y, self.dec_y = int(m.group(5)), int(m.group(6))
            else:
                self.warn(f"Định dạng số lạ: {c}")
        elif c.startswith("MO"):
            self.set_units(c[2:4].upper() == "IN")
        elif c.startswith("AD"):
            self.aperture_def(c[2:])
        elif c.startswith("LP"):
            self.close_draw()
            self.dark = c[2:3].upper() != "C"
            if not self.dark:
                self.L.has_clear = True
        elif c.startswith("TF"):
            parts = c[2:].lstrip(".").split(",")
            if parts:
                self.L.attributes[parts[0]] = [p.strip() for p in parts[1:]]
        elif c.startswith("TA"):
            parts = c[2:].lstrip(".").split(",")
            if parts and parts[0] == "AperFunction":
                self.pending_aperfunc = parts[1] if len(parts) > 1 else ""
        elif c.startswith("TD"):
            if "AperFunction" in c or c.strip() == "TD":
                self.pending_aperfunc = ""
        elif c.startswith("SR"):
            if c.strip() == "SR":
                self.close_sr()
            else:
                self.open_sr(c)
        elif c.startswith(("IP", "LN", "OF", "AS", "IN", "MI", "SF", "IR", "TO", "LM", "LR", "LS")):
            pass
        else:
            pass

    def aperture_def(self, s: str) -> None:
        m = re.match(r"D(\d+)([^,]*)(?:,(.*))?$", s)
        if not m:
            self.warn(f"Định nghĩa aperture lạ: AD{s}")
            return
        code = int(m.group(1))
        name = m.group(2).strip()
        raw = m.group(3) or ""
        params: list[float] = []
        for p in raw.split("X") if raw else []:
            try:
                params.append(float(p))
            except ValueError:
                params.append(0.0)
        k = self.scale
        ap = Aperture(code=code, shape=name if name in ("C", "R", "O", "P") else "M",
                      params=params, function=self.pending_aperfunc)
        if name == "C":
            d = (params[0] if params else 0.0) * k
            ap.w = ap.h = d
        elif name in ("R", "O"):
            ap.w = (params[0] if params else 0.0) * k
            ap.h = (params[1] if len(params) > 1 else ap.w / k if k else 0.0) * k
        elif name == "P":
            d = (params[0] if params else 0.0) * k
            ap.w = ap.h = d
        else:
            ap.macro = name
            body = self.macros.get(name)
            bb = _macro_bbox(body, params) if body is not None else None
            if bb is None:
                # ước lượng thô theo tham số
                pos = [abs(v) for v in params if v]
                guess = (max(pos) if pos else 0.1)
                ap.w = ap.h = guess * k
                self.warn(f"Macro '{name}' không đọc được, ước lượng kích thước theo tham số")
            else:
                ap.w = (bb[2] - bb[0]) * k
                ap.h = (bb[3] - bb[1]) * k
                ap.cx = (bb[2] + bb[0]) / 2 * k
                ap.cy = (bb[3] + bb[1]) / 2 * k
        self.L.apertures[code] = ap

    # ------------------------------------------------ lệnh thường
    def close_draw(self) -> None:
        self.open_draw = None

    def word(self, w: str) -> None:
        w = w.strip()
        if not w:
            return
        if w.startswith("G04") or w.startswith("G4 ") or w == "G4":
            txt = w[3:]
            m = re.search(r"#@!\s*(T[FA])\.?(.*)$", txt)
            if m:
                self.ext_one(m.group(1) + "." + m.group(2).strip())
            return
        if w.startswith("M02") or w.startswith("M00") or w.startswith("M01") or w == "M2":
            return
        tokens = re.findall(r"([A-Z])([+-]?[\d.]+)", w)
        if not tokens:
            return
        xs = ys = None
        i_off = j_off = None
        dcode = None
        for letter, val in tokens:
            if letter == "G":
                g = int(float(val))
                if g in (1, 2, 3):
                    self.interp = g
                elif g == 36:
                    self.region = True
                    self.contour = []
                    self.close_draw()
                elif g == 37:
                    self.finish_contour()
                    self.region = False
                elif g in (74, 75):
                    self.quadrant = g
                elif g == 70:
                    self.set_units(True)
                elif g == 71:
                    self.set_units(False)
                elif g == 90:
                    self.incremental = False
                elif g == 91:
                    self.incremental = True
            elif letter == "X":
                xs = val
            elif letter == "Y":
                ys = val
            elif letter == "I":
                i_off = val
            elif letter == "J":
                j_off = val
            elif letter == "D":
                dcode = int(float(val))
        if dcode is not None and dcode >= 10:
            ap = self.L.apertures.get(dcode)
            if ap is None:
                self.warn(f"Dùng aperture D{dcode} chưa định nghĩa")
                ap = Aperture(code=dcode, shape="C", w=0.1, h=0.1)
                self.L.apertures[dcode] = ap
            self.cur_ap = ap
            self.close_draw()
            return
        if xs is None and ys is None and dcode is None:
            return
        if dcode is None:
            dcode = self.last_d                         # D-code modal (kiểu cũ)
        nx, ny = self.x, self.y
        if xs is not None:
            v = self.num(xs, "X")
            nx = self.x + v if self.incremental else v
        if ys is not None:
            v = self.num(ys, "Y")
            ny = self.y + v if self.incremental else v
        ii = self.num(i_off, "I") if i_off is not None else 0.0
        jj = self.num(j_off, "J") if j_off is not None else 0.0
        if dcode == 1:
            self.interpolate(nx, ny, ii, jj)
        elif dcode == 2:
            if self.region:
                self.finish_contour()
            self.close_draw()
        elif dcode == 3:
            if self.cur_ap is None:
                self.warn("Flash khi chưa chọn aperture")
            else:
                self.L.flashes.append(Flash(nx, ny, self.cur_ap, self.dark, self.next_seq()))
            self.close_draw()
        self.last_d = dcode
        self.x, self.y = nx, ny

    def arc_points(self, x0, y0, x1, y1, i, j) -> list[Point]:
        cw = self.interp == 2
        if self.quadrant == 74:
            best = None
            for si in (1, -1):
                for sj in (1, -1):
                    cx, cy = x0 + si * abs(i), y0 + sj * abs(j)
                    r0 = math.hypot(x0 - cx, y0 - cy)
                    r1 = math.hypot(x1 - cx, y1 - cy)
                    sweep = self._sweep(cx, cy, x0, y0, x1, y1, cw, False)
                    if abs(sweep) <= math.pi / 2 + 1e-6:
                        err = abs(r0 - r1)
                        if best is None or err < best[0]:
                            best = (err, cx, cy)
            if best is None:
                return [(x1, y1)]
            _, cx, cy = best
            full = False
        else:
            cx, cy = x0 + i, y0 + j
            full = abs(x0 - x1) < 1e-9 and abs(y0 - y1) < 1e-9
        r = math.hypot(x0 - cx, y0 - cy)
        if r < 1e-9:
            return [(x1, y1)]
        a0 = math.atan2(y0 - cy, x0 - cx)
        sweep = self._sweep(cx, cy, x0, y0, x1, y1, cw, full)
        n = max(2, int(math.ceil(abs(math.degrees(sweep)) / ARC_STEP_DEG)))
        pts = [(cx + r * math.cos(a0 + sweep * k / n), cy + r * math.sin(a0 + sweep * k / n))
               for k in range(1, n)]
        pts.append((x1, y1))
        return pts

    @staticmethod
    def _sweep(cx, cy, x0, y0, x1, y1, cw, full) -> float:
        a0 = math.atan2(y0 - cy, x0 - cx)
        a1 = math.atan2(y1 - cy, x1 - cx)
        if full:
            return -2 * math.pi if cw else 2 * math.pi
        d = a1 - a0
        if cw:
            while d >= 0:
                d -= 2 * math.pi
            if d < -2 * math.pi:
                d += 2 * math.pi
        else:
            while d <= 0:
                d += 2 * math.pi
            if d > 2 * math.pi:
                d -= 2 * math.pi
        return d

    def interpolate(self, nx, ny, i, j) -> None:
        if self.interp == 1:
            pts = [(nx, ny)]
        else:
            pts = self.arc_points(self.x, self.y, nx, ny, i, j)
        if self.region:
            if not self.contour:
                self.contour = [(self.x, self.y)]
            self.contour.extend(pts)
            return
        width = self.cur_ap.width if self.cur_ap else 0.0
        code = self.cur_ap.code if self.cur_ap else 0
        d = self.open_draw
        if d is not None and d.aperture == code and d.dark == self.dark and d.points and \
                abs(d.points[-1][0] - self.x) < 1e-9 and abs(d.points[-1][1] - self.y) < 1e-9:
            d.points.extend(pts)
        else:
            d = Draw(points=[(self.x, self.y)] + pts, width=width, dark=self.dark, aperture=code,
                     seq=self.next_seq())
            self.L.draws.append(d)
            self.open_draw = d

    def finish_contour(self) -> None:
        c = self.contour
        if len(c) >= 3:
            if math.hypot(c[0][0] - c[-1][0], c[0][1] - c[-1][1]) < 1e-6:
                c = c[:-1]
            if len(c) >= 3:
                self.L.regions.append(Region(points=c, dark=self.dark, seq=self.next_seq()))
        self.contour = []


def parse_gerber_text(text: str, path: Optional[Path] = None) -> GerberLayer:
    """Phân tích nội dung Gerber (chuỗi). Không ném lỗi: lỗi được ghi vào layer.warnings."""
    layer = GerberLayer(path=path)
    p = _Parser(layer)
    text = text.replace("\r", "").replace("\n", "")
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch in " \t\x00":
            i += 1
            continue
        if ch == "%":
            j = text.find("%", i + 1)
            if j < 0:
                p.warn("Thiếu ký tự % đóng lệnh mở rộng")
                break
            try:
                p.extended(text[i + 1:j])
            except Exception as e:  # noqa: BLE001
                p.warn(f"Lỗi lệnh mở rộng: {e}")
            i = j + 1
        else:
            j = text.find("*", i)
            if j < 0:
                break
            k = text.find("%", i, j)
            if k >= 0:                       # rác không có '*' kết thúc trước lệnh %...%
                p.warn(f"Bỏ qua dữ liệu lạ: '{text[i:k][:20]}'")
                i = k
                continue
            try:
                p.word(text[i:j])
            except Exception as e:  # noqa: BLE001
                p.warn(f"Lỗi lệnh '{text[i:j][:30]}': {e}")
            i = j + 1
    if p.region:
        p.finish_contour()
    p.close_sr()
    if not p.units_set:
        p.warn("File không khai báo đơn vị (%MO%), mặc định mm")
    return layer


def parse_gerber(path: Path | str) -> GerberLayer:
    """Đọc file Gerber từ đĩa."""
    path = Path(path)
    try:
        data = path.read_bytes()
    except OSError as e:
        return GerberLayer(path=path, warnings=[f"Không đọc được {path.name}: {e}"])
    text = data.decode("utf-8", errors="replace")
    layer = parse_gerber_text(text, path)
    return layer


def looks_like_gerber(text: str) -> bool:
    """Nhận biết nhanh nội dung có phải Gerber không."""
    head = text[:20000]
    return ("%FS" in head or "%MO" in head or "%ADD" in head) and "*" in head
