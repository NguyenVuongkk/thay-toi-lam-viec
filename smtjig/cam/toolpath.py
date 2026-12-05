"""Sinh đường chạy dao 2.5D (shapely) cho các Feature của chi tiết jig.

Đầu ra là danh sách `Segment` (một feature x một dao) gồm các lệnh chuyển động trung gian
(Rapid / Feed / Arc / Cycle / Comment). `fanuc.py` chuyển chúng thành G-code.

Quy ước an toàn (được PathBuilder bảo đảm):
- Mọi chạy nhanh XY chỉ thực hiện ở Z an toàn `clear_z` (mặc định Z10).
- Chạy nhanh xuống không thấp hơn mặt R `r_plane` (Z2); từ đó xuống bằng G01.
- Dao phay không cắm thẳng vào vật liệu: xuống dao xoắn ốc (helix) hoặc ramp theo biên.
- Tọa độ theo mặt đang gia công: gốc góc dưới-trái, Z0 mặt trên.
"""
from __future__ import annotations

import bisect
import math
from dataclasses import dataclass, field, replace
from typing import Callable, Iterable, Optional, Union

from shapely.geometry import LineString, MultiPolygon, Point, Polygon
from shapely.geometry.base import BaseGeometry
from shapely.geometry.polygon import orient
from shapely.ops import nearest_points, polylabel
from shapely.validation import make_valid

from ..models import Feature, JigPart
from .tooling import (CutParams, HolePlan, MaterialInfo, ToolInfo, choose_circle_endmill,
                      cutting_params, overrides_for, plan_hole, plan_milling_tools)

XY = tuple[float, float]


# ------------------------------------------------------------------ tùy chọn
@dataclass
class CamOptions:
    clear_z: float = 10.0            # Z an toàn chạy nhanh giữa các vị trí
    r_plane: float = 2.0             # mặt R (chu trình khoan, điểm bắt đầu xuống dao)
    start_z: float = 50.0            # G43 H.. Z50.
    stepover_ratio: float = 0.45     # bước ngang / D
    finish_allowance: float = 0.1    # lượng dư chạy tinh thành hốc
    ramp_angle_deg: float = 3.0      # góc ramp xuống dao theo biên
    helix_angle_deg: float = 4.0     # góc xoắn ốc
    through_extra: float = 0.3       # cắt qua mặt dưới (cần tấm lót hy sinh)
    contour_window_min: float = 20.0  # cửa sổ thủng > 20x20 -> chỉ cắt viền
    contour_max_d: float = 6.0       # dao lớn nhất khi cắt viền / profile
    tab_height: float = 1.0
    tab_width: float = 3.0           # bề rộng tab (vật liệu còn lại)
    corner_clean: bool = True        # vét góc hốc bằng dao nhỏ hơn
    min_corner_d: float = 3.0        # dao nhỏ nhất dùng để vét góc
    min_coverage: float = 0.85       # dao phá thô phải quét >= 85% diện tích hốc
    spot_drill: bool = True          # khoan tâm trước khi khoan
    drill_tol: float = 0.1           # sai lệch cho phép mũi khoan / lỗ thường
    coolant: Optional[str] = None    # 'M07' (thổi khí) / 'M08' (tưới nguội); None = tự chọn
    overrides: Optional[dict] = None  # ghi đè chế độ cắt: {'*':{..}, 'endmill':{..}, 2:{..}}
    max_rpm: float = 12000.0


# ------------------------------------------------------------------ lệnh trung gian
@dataclass
class Rapid:
    x: Optional[float] = None
    y: Optional[float] = None
    z: Optional[float] = None


@dataclass
class Feed:
    x: Optional[float] = None
    y: Optional[float] = None
    z: Optional[float] = None
    f: float = 100.0


@dataclass
class Arc:
    """Cung tròn (có thể xoắn ốc nếu z đổi). i, j: tâm tương đối điểm đầu."""
    x: float
    y: float
    z: float
    i: float
    j: float
    cw: bool
    f: float


@dataclass
class Cycle:
    """Chu trình khoan cố định tại (x, y): code 81 / 83 / 85."""
    code: int
    x: float
    y: float
    z: float
    r: float
    f: float
    q: Optional[float] = None

    @property
    def key(self) -> tuple:
        return (self.code, round(self.z, 3), round(self.r, 3), round(self.f), self.q)


@dataclass
class Comment:
    text: str


Move = Union[Rapid, Feed, Arc, Cycle, Comment]

# Nhóm thứ tự nguyên công trong 1 lần gá
GROUP_MILL, GROUP_SPOT, GROUP_DRILL, GROUP_REAM, GROUP_CHAMFER, GROUP_PROFILE = range(6)


@dataclass
class Segment:
    """Đường chạy của một feature bằng một dao."""
    tool: ToolInfo
    params: CutParams
    moves: list
    label: str
    group: int
    start: XY = (0.0, 0.0)
    end: XY = (0.0, 0.0)


class SafetyError(RuntimeError):
    pass


# ------------------------------------------------------------------ PathBuilder
class PathBuilder:
    """Ghi lệnh chuyển động, bảo đảm quy tắc an toàn Z."""

    def __init__(self, opts: CamOptions):
        self.o = opts
        self.moves: list[Move] = []
        self.x: Optional[float] = None
        self.y: Optional[float] = None
        self.z: float = opts.clear_z
        self.min_z: float = 0.0

    @property
    def pos(self) -> XY:
        return (self.x or 0.0, self.y or 0.0)

    def comment(self, text: str) -> None:
        self.moves.append(Comment(text))

    def retract(self) -> None:
        if self.z < self.o.clear_z - 1e-9:
            self.moves.append(Rapid(z=self.o.clear_z))
            self.z = self.o.clear_z

    def rapid_xy(self, x: float, y: float) -> None:
        """Chạy nhanh tới XY - luôn nâng Z an toàn trước."""
        self.retract()
        if self.x is not None and abs(self.x - x) < 1e-6 and abs(self.y - y) < 1e-6:
            return
        self.moves.append(Rapid(x=x, y=y))
        self.x, self.y = x, y

    def plunge_to(self, z: float, f: float) -> None:
        """Chạy nhanh xuống mặt R rồi G01 xuống z (chỉ dùng ở vùng trống / đã cắt)."""
        if self.z > self.o.r_plane + 1e-9:
            self.moves.append(Rapid(z=self.o.r_plane))
            self.z = self.o.r_plane
        if z < self.z - 1e-9:
            self.feed(z=z, f=f)

    def feed(self, x: Optional[float] = None, y: Optional[float] = None,
             z: Optional[float] = None, f: float = 100.0) -> None:
        if self.x is None and (x is None or y is None):
            raise SafetyError("Chạy cắt khi chưa xác định vị trí XY")
        nx = self.x if x is None else x
        ny = self.y if y is None else y
        nz = self.z if z is None else z
        if abs(nx - self.x) < 1e-6 and abs(ny - self.y) < 1e-6 and abs(nz - self.z) < 1e-6:
            return
        self.moves.append(Feed(nx if x is not None else None, ny if y is not None else None,
                               nz if z is not None else None, f))
        self.x, self.y, self.z = nx, ny, nz
        self.min_z = min(self.min_z, nz)

    def arc_to(self, x: float, y: float, z: float, cx: float, cy: float, cw: bool, f: float) -> None:
        self.moves.append(Arc(x, y, z, cx - self.x, cy - self.y, cw, f))
        self.x, self.y, self.z = x, y, z
        self.min_z = min(self.min_z, z)

    def cycle(self, c: Cycle) -> None:
        self.retract()
        self.moves.append(c)
        self.x, self.y = c.x, c.y
        self.min_z = min(self.min_z, c.z)

    # ---- tiện ích hình học
    def helix_down(self, cx: float, cy: float, rh: float, z_from: float, z_to: float,
                   pitch: float, f: float, ccw: bool = True) -> None:
        """Xoắn ốc từ (cx+rh, cy) xuống z_to (từng nửa vòng G02/G03), rồi 1 vòng phẳng ở đáy."""
        if self.x is None or abs(self.x - (cx + rh)) > 1e-6 or abs(self.y - cy) > 1e-6:
            raise SafetyError("helix_down: dao phải đứng tại điểm đầu xoắn ốc")
        depth = max(z_from - z_to, 0.0)
        n_rev = max(1, math.ceil(depth / max(pitch, 1e-3) - 1e-9))
        dz = depth / (2 * n_rev)
        z = z_from
        for _ in range(n_rev):
            z -= dz
            self.arc_to(cx - rh, cy, z, cx, cy, not ccw, f)
            z -= dz
            self.arc_to(cx + rh, cy, z, cx, cy, not ccw, f)
        self.full_circle(cx, cy, rh, f, ccw)

    def full_circle(self, cx: float, cy: float, R: float, f: float, ccw: bool = True) -> None:
        """Vòng tròn đầy đủ (2 nửa cung) bắt đầu và kết thúc tại (cx+R, cy)."""
        if abs(self.x - (cx + R)) > 1e-6 or abs(self.y - cy) > 1e-6:
            self.feed(cx + R, cy, f=f)
        self.arc_to(cx - R, cy, self.z, cx, cy, not ccw, f)
        self.arc_to(cx + R, cy, self.z, cx, cy, not ccw, f)


# ------------------------------------------------------------------ hình học
def polygon_parts(g: BaseGeometry) -> list[Polygon]:
    if g is None or g.is_empty:
        return []
    if isinstance(g, Polygon):
        return [g]
    if isinstance(g, MultiPolygon):
        return list(g.geoms)
    out: list[Polygon] = []
    for sub in getattr(g, "geoms", []):
        out.extend(polygon_parts(sub))
    return out


def feature_geometry(points: Iterable[XY]) -> BaseGeometry:
    """Polygon -> hình hợp lệ. Hỗ trợ polygon 'lỗ khóa' (keyhole) để biểu diễn island và
    polygon tự cắt (thành nhiều mảnh). Trả về Polygon / MultiPolygon (có thể rỗng)."""
    pts = [tuple(map(float, p)) for p in points]
    if len(pts) < 3:
        return Polygon()
    g = Polygon(pts)
    if not g.is_valid:
        g = make_valid(g)
    parts = [p for p in polygon_parts(g) if p.area > 1e-6]
    if not parts:
        return Polygon()
    return parts[0] if len(parts) == 1 else MultiPolygon(parts)


def island_polygon(outer: list[XY], *islands: list[XY]) -> list[XY]:
    """Ghép đường biên ngoài + các island thành 1 polygon 'lỗ khóa' dùng cho Feature.polygon
    (vì Feature chỉ có 1 polygon). feature_geometry() sẽ khôi phục polygon có lỗ."""
    pts = [tuple(p) for p in outer]
    anchor = pts[0]
    for isl in islands:
        ring = list(orient(Polygon(isl), sign=-1.0).exterior.coords)[:-1]
        # nối từ đỉnh island gần anchor nhất
        k = min(range(len(ring)), key=lambda i: math.dist(ring[i], anchor))
        ring = ring[k:] + ring[:k]
        pts += [anchor, *ring, ring[0]]
    pts.append(anchor)
    return pts


def oriented_rings(poly: Polygon) -> list[list[XY]]:
    """Các vòng của polygon cho phay thuận (climb) phía trong: biên ngoài CCW, island CW."""
    p = orient(poly, sign=1.0)
    return [list(p.exterior.coords)] + [list(r.coords) for r in p.interiors]


def ring_from(ring: list[XY], pt: XY) -> list[XY]:
    """Xoay vòng kín để bắt đầu tại điểm gần pt nhất (chèn điểm chiếu)."""
    ls = LineString(ring)
    s = ls.project(Point(pt))
    cum = [0.0]
    for a, b in zip(ring, ring[1:]):
        cum.append(cum[-1] + math.dist(a, b))
    p0 = ls.interpolate(s)
    p0 = (p0.x, p0.y)
    k = max(1, min(bisect.bisect_right(cum, s), len(ring) - 1))  # cạnh ring[k-1] -> ring[k]
    body = ring[k:-1] + ring[:k]
    out = [p0] + [q for q in body if math.dist(q, p0) > 1e-6] + [p0]
    return out


def layer_depths(z_top: float, z_final: float, ap: float) -> list[float]:
    depth = z_top - z_final
    if depth <= 1e-9:
        return []
    n = max(1, math.ceil(depth / ap - 1e-6))
    return [z_top - depth * (k + 1) / n for k in range(n)]


def _cum(pts: list[XY]) -> list[float]:
    c = [0.0]
    for a, b in zip(pts, pts[1:]):
        c.append(c[-1] + math.dist(a, b))
    return c


def _at(pts: list[XY], cum: list[float], s: float) -> XY:
    s = min(max(s, 0.0), cum[-1])
    k = min(max(bisect.bisect_right(cum, s) - 1, 0), len(pts) - 2)
    seg = cum[k + 1] - cum[k]
    t = 0.0 if seg <= 1e-12 else (s - cum[k]) / seg
    a, b = pts[k], pts[k + 1]
    return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)


def tab_intervals(perimeter: float, n_tabs: int, length: float) -> list[tuple[float, float]]:
    """Khoảng [s0, s1] (theo chiều dài đường chạy) của tab, cách đều, không ở điểm đầu."""
    if n_tabs <= 0 or perimeter <= 0:
        return []
    length = min(length, perimeter / (2 * n_tabs))
    out = []
    for k in range(n_tabs):
        c = perimeter * (k + 0.5) / n_tabs
        out.append((c - length / 2, c + length / 2))
    return out


def ramp_contour(pb: PathBuilder, ring: list[XY], z_from: float, z_to: float, p: CutParams,
                 angle_deg: float, tabs: Optional[list[tuple[float, float]]] = None,
                 z_tab: Optional[float] = None) -> None:
    """Xuống dao kiểu ramp dọc theo vòng kín `ring` (dao đang ở ring[0], Z = z_from),
    tới z_to rồi chạy thêm trọn 1 vòng ở z_to. Có tab: trong khoảng tab Z >= z_tab."""
    cum = _cum(ring)
    P = cum[-1]
    if P < 0.5:
        pb.feed(z=z_to, f=p.plunge)
        return
    slope = math.tan(math.radians(angle_deg))
    L = max(z_from - z_to, 0.0) / slope
    total = math.ceil((L + P) / P - 1e-9) * P     # >= 1 vòng ở đáy, kết thúc tại điểm đầu
    tabs = tabs if (tabs and z_tab is not None) else []

    def in_tab(s: float) -> bool:
        sm = s % P
        return any(a < sm < b for a, b in tabs)

    def zf(s: float, side: float) -> float:
        z = max(z_to, z_from - s * slope)
        if tabs and in_tab(s + side):
            z = max(z, z_tab)
        return z

    breaks = {L, total}
    n_loops = math.ceil(total / P) + 1
    for k in range(n_loops):
        base = k * P
        for c in cum:
            breaks.add(base + c)
        for a, b in tabs:
            breaks.add(base + a)
            breaks.add(base + b)
    eps = 1e-6
    for s in sorted(b for b in breaks if eps < b <= total + eps):
        sm = s - P * math.floor(s / P)
        if sm < eps and s > eps:
            sm = P
        x, y = _at(ring, cum, sm)
        z_left = zf(s, -1e-7)
        z_right = zf(s, 1e-7) if s < total - eps else z_left
        pb.feed(x, y, z_left, f=p.feed)
        if abs(z_right - z_left) > 1e-6:
            pb.feed(z=z_right, f=p.plunge if z_right < z_left else p.feed)


def ramp_open(pb: PathBuilder, pts: list[XY], z_from: float, z_to: float, p: CutParams,
              angle_deg: float) -> bool:
    """Ramp zic-zắc trên đường hở (dao đang ở pts[0], Z=z_from) tới z_to, chạy hết lượt
    đang đi. Trả về True nếu dao kết thúc ở pts[0], False nếu ở pts[-1]."""
    Lp = _cum(pts)[-1]
    if Lp < 0.5:
        pb.feed(z=z_to, f=p.plunge)
        return True
    slope = math.tan(math.radians(angle_deg))
    L = max(z_from - z_to, 0.0) / slope
    s = 0.0
    forward = True
    reached = False
    while True:
        leg = pts if forward else pts[::-1]
        for a, b in zip(leg, leg[1:]):
            seg_len = math.dist(a, b)
            if not reached and s + seg_len >= L:
                t = (L - s) / seg_len if seg_len > 1e-12 else 1.0
                pb.feed(a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, z_to, f=p.feed)
                reached = True
            s += seg_len
            pb.feed(b[0], b[1], max(z_to, z_from - s * slope), f=p.feed)
        if reached:
            return not forward
        forward = not forward


# ------------------------------------------------------------------ nguyên công
def pocket(pb: PathBuilder, geom: BaseGeometry, tool: ToolInfo, p: CutParams, z_final: float,
           o: CamOptions, warns: list[str], finish: bool = True, label: str = "") -> None:
    """Phay hốc: offset đồng tâm từ trong ra biên, nhiều lớp Z, xuống dao xoắn ốc / ramp,
    chạy tinh biên (lượng dư finish_allowance) ở chiều sâu cuối."""
    r = tool.radius
    fin_region = geom.buffer(-r)
    if fin_region.is_empty:
        warns.append(f"{label}: dao D{tool.diameter:g} không vào được vùng phay - bỏ qua.")
        return
    allow = o.finish_allowance if finish else 0.0
    rough = geom.buffer(-(r + allow)) if allow > 0 else fin_region
    do_finish = finish and allow > 0 and not rough.is_empty
    if rough.is_empty:
        rough = fin_region
    zs = layer_depths(0.0, z_final, p.ap)
    so = max(p.stepover, 0.05)
    # các mức offset đồng tâm
    levels: list[list[Polygon]] = []
    cur = rough
    while not cur.is_empty and len(levels) < 2000:
        levels.append([orient(q.simplify(0.01), 1.0) for q in polygon_parts(cur)
                       if q.area > 1e-4 or q.length > 0.2])
        cur = cur.buffer(-so)
    slope_helix = math.tan(math.radians(o.helix_angle_deg))
    finished: set[int] = set()
    fin_parts = [q.simplify(0.002) for q in polygon_parts(fin_region)]

    for comp in polygon_parts(rough):
        comp_safe = comp.buffer(0.01)
        items = []   # (level, poly)
        for lvl, polys in enumerate(levels):
            for q in polys:
                if comp_safe.contains(q.representative_point()):
                    items.append((lvl, q))
        if not items:
            continue
        z_prev = 0.0
        for z in zs:
            pb.retract()
            remaining = list(items)
            first = True
            while remaining:
                top = max(l for l, _ in remaining)
                cands = [it for it in remaining if it[0] == top]
                here = Point(pb.pos)
                lvl, poly = min(cands, key=lambda it: it[1].boundary.distance(here))
                remaining.remove((lvl, poly))
                rings = oriented_rings(poly)
                if first:
                    first = False
                    c = polylabel(poly, tolerance=0.02) if poly.area > 1e-3 else poly.representative_point()
                    clr = poly.boundary.distance(c)
                    rh = min(clr - 0.02, 0.4 * tool.diameter)
                    z_start = min(z_prev + 0.2, o.r_plane)
                    if rh >= 0.1 * tool.diameter and poly.area > 1e-3:
                        cx, cy = c.x, c.y
                        pb.rapid_xy(cx + rh, cy)
                        pb.plunge_to(z_start, p.plunge)
                        pitch = min(p.ap, max(2 * math.pi * rh * slope_helix, 0.1 * tool.diameter))
                        pb.helix_down(cx, cy, rh, z_start, z, pitch, p.feed)
                        pb.feed(cx, cy, f=p.feed)
                        near = nearest_points(poly.boundary, c)[0]
                        k = min(range(len(rings)),
                                key=lambda i: LineString(rings[i]).distance(near))
                        ring = ring_from(rings[k], (near.x, near.y))
                        pb.feed(ring[0][0], ring[0][1], f=p.feed)
                        _cut_ring(pb, ring, z, p)
                        rings = rings[:k] + rings[k + 1:]
                    else:
                        ring = ring_from(rings[0], pb.pos)
                        pb.rapid_xy(*ring[0])
                        pb.plunge_to(z_start, p.plunge)
                        ramp_contour(pb, ring, z_start, z, p, o.ramp_angle_deg)
                        rings = rings[1:]
                # các vòng còn lại: nối ở đáy nếu đoạn nối nằm trong vùng an toàn
                while rings:
                    k = min(range(len(rings)), key=lambda i: LineString(rings[i]).distance(Point(pb.pos)))
                    ring = ring_from(rings.pop(k), pb.pos)
                    _link_or_reenter(pb, ring, comp_safe, z, z_prev, p, o)
            z_prev = z
        # chạy tinh biên
        if do_finish:
            for idx, fp in enumerate(fin_parts):
                if idx in finished or not fp.intersects(comp):
                    continue
                finished.add(idx)
                fsafe = fp.buffer(0.01)
                rings = oriented_rings(fp)
                while rings:
                    k = min(range(len(rings)), key=lambda i: LineString(rings[i]).distance(Point(pb.pos)))
                    ring = ring_from(rings.pop(k), pb.pos)
                    seg = LineString([pb.pos, ring[0]])
                    if pb.z <= z_final + 1e-6 and (seg.length < 1e-6 or fsafe.contains(seg)):
                        pb.feed(ring[0][0], ring[0][1], f=p.feed)
                    else:
                        q = nearest_points(comp, Point(ring[0]))[0]
                        pb.rapid_xy(q.x, q.y)
                        pb.plunge_to(z_final, p.plunge)   # cột đã phá thô tới đáy
                        pb.feed(ring[0][0], ring[0][1], f=p.feed)
                    _cut_ring(pb, ring, z_final, p)
        pb.retract()
    # vùng tinh không có vùng phá thô tương ứng (rất hẹp): cắt theo biên nhiều lớp
    if do_finish:
        rest = [fp for i, fp in enumerate(fin_parts) if i not in finished]
        for fp in rest:
            contour_cut(pb, oriented_rings(fp), z_final, p, o)


def _cut_ring(pb: PathBuilder, ring: list[XY], z: float, p: CutParams) -> None:
    if pb.z > z + 1e-6:
        pb.feed(z=z, f=p.plunge)
    for q in ring[1:]:
        pb.feed(q[0], q[1], f=p.feed)


def _link_or_reenter(pb: PathBuilder, ring: list[XY], safe: BaseGeometry, z: float, z_prev: float,
                     p: CutParams, o: CamOptions) -> None:
    seg = LineString([pb.pos, ring[0]])
    if pb.z <= z + 1e-6 and (seg.length < 1e-6 or safe.contains(seg)):
        pb.feed(ring[0][0], ring[0][1], f=p.feed)
        _cut_ring(pb, ring, z, p)
    else:
        z_start = min(z_prev + 0.2, o.r_plane)
        pb.rapid_xy(*ring[0])
        pb.plunge_to(z_start, p.plunge)
        ramp_contour(pb, ring, z_start, z, p, o.ramp_angle_deg)


def contour_cut(pb: PathBuilder, rings: list[list[XY]], z_final: float, p: CutParams,
                o: CamOptions, n_tabs: int = 0, z_tab: Optional[float] = None,
                tool_d: float = 0.0) -> None:
    """Cắt theo vòng kín nhiều lớp (ramp liên tục theo biên), có thể có tab."""
    zs = layer_depths(0.0, z_final, p.ap)
    rings = list(rings)
    while rings:
        k = min(range(len(rings)), key=lambda i: LineString(rings[i]).distance(Point(pb.pos)))
        ring = rings.pop(k)
        ring = ring_from(ring, ring[0])
        cum = _cum(ring)
        tabs = tab_intervals(cum[-1], n_tabs, o.tab_width + tool_d) if n_tabs else None
        pb.rapid_xy(*ring[0])
        z_prev = min(0.2, o.r_plane)
        pb.plunge_to(z_prev, p.plunge)
        for z in zs:
            ramp_contour(pb, ring, z_prev, z, p, o.ramp_angle_deg, tabs, z_tab)
            z_prev = z
        pb.retract()


def circle_pocket(pb: PathBuilder, cx: float, cy: float, d: float, z_final: float, tool: ToolInfo,
                  p: CutParams, o: CamOptions, warns: list[str], finish: bool = True,
                  label: str = "") -> None:
    """Hốc / lỗ tròn: xoắn ốc G03 tại tâm rồi các vòng tròn mở rộng, chạy tinh vòng cuối."""
    r = tool.radius
    R_fin = d / 2.0 - r
    if R_fin < 0.05:
        warns.append(f"{label}: dao D{tool.diameter:g} quá lớn cho lỗ D{d:g} - bỏ qua.")
        return
    allow = o.finish_allowance if finish and R_fin - o.finish_allowance > 0.1 else 0.0
    R_rough = R_fin - allow
    rh = min(R_rough, 0.45 * tool.diameter)
    radii = [rh]
    so = max(p.stepover, 0.05)
    while radii[-1] + so < R_rough - 1e-6:
        radii.append(radii[-1] + so)
    if R_rough - radii[-1] > 1e-3:
        radii.append(R_rough)
    slope = math.tan(math.radians(o.helix_angle_deg))
    pitch = min(p.ap, max(2 * math.pi * rh * slope, 0.1 * tool.diameter))
    zs = layer_depths(0.0, z_final, p.ap)
    pb.rapid_xy(cx + rh, cy)
    z_prev = min(0.2, o.r_plane)
    pb.plunge_to(z_prev, p.plunge)
    for z in zs:
        if abs(pb.x - (cx + rh)) > 1e-6 or abs(pb.y - cy) > 1e-6:
            pb.feed(cx + rh, cy, f=p.feed)        # trong vùng tròn đã cắt
        pb.helix_down(cx, cy, rh, z_prev, z, pitch, p.feed)
        for R in radii[1:]:
            pb.feed(cx + R, cy, f=p.feed)
            pb.full_circle(cx, cy, R, p.feed)
        z_prev = z
    if allow > 0:
        pb.feed(cx + R_fin, cy, f=p.feed)
        pb.full_circle(cx, cy, R_fin, p.feed)
    pb.feed(cx, cy, f=p.feed)          # về tâm rồi mới nâng dao (không để vết trên thành)
    pb.retract()


def slot(pb: PathBuilder, pts: list[XY], width: float, z_final: float, tool: ToolInfo,
         p: CutParams, o: CamOptions) -> None:
    """Rãnh theo polyline: đường tâm + các đường song song offset nếu rãnh rộng hơn dao."""
    line = LineString(pts)
    max_off = max(0.0, (width - tool.diameter) / 2.0)
    offsets = [0.0]
    if max_off > 0.01:
        n = math.ceil(max_off / max(p.stepover, 0.05) - 1e-9)
        for k in range(1, n + 1):
            o_k = max_off * k / n
            offsets += [o_k, -o_k]
    passes: list[list[XY]] = []
    for off in offsets:
        if off == 0:
            passes.append([tuple(c) for c in line.coords])
            continue
        g = line.offset_curve(off, join_style="round")
        for ls in getattr(g, "geoms", [g]):
            if not ls.is_empty and ls.length > 1e-3:
                passes.append([tuple(c) for c in ls.coords])
    safe = line.buffer(max_off + 0.01)
    z_prev = 0.0
    for z in layer_depths(0.0, z_final, p.ap):
        center = passes[0]
        if pb.x is not None and math.dist(pb.pos, center[-1]) < math.dist(pb.pos, center[0]):
            center = center[::-1]
        pb.rapid_xy(*center[0])
        z_start = min(z_prev + 0.2, o.r_plane)
        pb.plunge_to(z_start, p.plunge)
        at_start = ramp_open(pb, center, z_start, z, p, o.ramp_angle_deg)
        cut = center if at_start else center[::-1]
        for q in cut[1:]:
            pb.feed(q[0], q[1], f=p.feed)
        for pts_k in passes[1:]:
            if math.dist(pb.pos, pts_k[-1]) < math.dist(pb.pos, pts_k[0]):
                pts_k = pts_k[::-1]
            seg = LineString([pb.pos, pts_k[0]])
            if seg.length < 1e-6 or safe.contains(seg):
                pb.feed(pts_k[0][0], pts_k[0][1], f=p.feed)
            else:
                pb.rapid_xy(*pts_k[0])
                pb.plunge_to(z, p.plunge)
            for q in pts_k[1:]:
                pb.feed(q[0], q[1], f=p.feed)
        z_prev = z
        pb.retract()


def chamfer(pb: PathBuilder, geom: BaseGeometry, depth: float, tool: ToolInfo, p: CutParams,
            o: CamOptions, warns: list[str], label: str = "") -> None:
    """Vát mép 45 độ cạnh trong của cửa sổ/lỗ (dao vát 90 độ, đầu nhọn).

    Đầu dao xuống Z = -(depth + 0.5); tâm dao cách cạnh 0.5 mm vào phía trong lỗ, nên mặt côn
    tiếp xúc cạnh ở độ sâu `depth` (bề rộng vát = depth)."""
    extra = 0.5
    if depth + extra > tool.radius - 0.2:
        warns.append(f"{label}: vát {depth:g} mm quá lớn cho dao D{tool.diameter:g} - giảm còn "
                     f"{tool.radius - 0.2 - extra:.2f}.")
        depth = max(0.1, tool.radius - 0.2 - extra)
    z = -(depth + extra)
    path_region = geom.buffer(-extra)
    rings = [r for q in polygon_parts(path_region) for r in oriented_rings(q)]
    if not rings:
        warns.append(f"{label}: cửa sổ quá nhỏ để vát mép - bỏ qua.")
        return
    while rings:
        k = min(range(len(rings)), key=lambda i: LineString(rings[i]).distance(Point(pb.pos)))
        ring = ring_from(rings.pop(k), pb.pos)
        pb.rapid_xy(*ring[0])
        pb.plunge_to(min(0.2, o.r_plane), p.plunge)
        ramp_contour(pb, ring, min(0.2, o.r_plane), z, p, 10.0)
        pb.retract()


# ------------------------------------------------------------------ lập kế hoạch feature
@dataclass
class CamContext:
    part: JigPart
    tools: list[ToolInfo]
    material: MaterialInfo
    opts: CamOptions
    warnings: list[str] = field(default_factory=list)

    def params(self, tool: ToolInfo) -> CutParams:
        return cutting_params(tool, self.material, self.opts.max_rpm,
                              overrides_for(tool, self.opts.overrides), self.opts.stepover_ratio)

    def first_tool(self, kind: str) -> Optional[ToolInfo]:
        ts = [t for t in self.tools if t.kind == kind]
        return ts[0] if ts else None


def _seg(ctx: CamContext, tool: ToolInfo, label: str, group: int,
         build: Callable[[PathBuilder, CutParams], None]) -> Optional[Segment]:
    pb = PathBuilder(ctx.opts)
    p = ctx.params(tool)
    pb.comment(label)
    build(pb, p)
    pb.retract()
    xy = [(m.x, m.y) for m in pb.moves if isinstance(m, (Rapid, Feed, Arc, Cycle))
          and m.x is not None and m.y is not None]
    if not xy:
        return None
    return Segment(tool, p, pb.moves, label, group, start=xy[0], end=pb.pos)


def _n_tabs(perimeter: float) -> int:
    return 2 if perimeter < 150 else (3 if perimeter < 400 else 4)


def plan_feature(f: Feature, idx: int, ctx: CamContext) -> list[Segment]:
    """Lập đường chạy dao cho 1 feature (tọa độ đã ở hệ mặt gia công)."""
    o, t = ctx.opts, ctx.part.thickness
    W = ctx.warnings
    segs: list[Segment] = []
    name = f"{f.kind.upper()} {idx}"
    through_z = -(t + o.through_extra)

    def add(s: Optional[Segment]) -> None:
        if s is not None:
            segs.append(s)

    if f.kind in ("pocket", "through_cut"):
        geom = feature_geometry(f.polygon)
        if geom.is_empty:
            W.append(f"{name}: polygon rỗng/không hợp lệ - bỏ qua.")
            return segs
        through = f.kind == "through_cut" or f.depth >= t - 1e-6
        z_final = through_z if through else -abs(f.depth)
        if not through and f.depth <= 0:
            W.append(f"{name}: chiều sâu = 0 - bỏ qua.")
            return segs
        depth = -z_final
        contour_mode = False
        if f.kind == "through_cut":
            mrr = geom.minimum_rotated_rectangle
            xs = list(mrr.exterior.coords) if hasattr(mrr, "exterior") else []
            sides = sorted(math.dist(a, b) for a, b in zip(xs, xs[1:]))[:2] if xs else [0, 0]
            contour_mode = len(sides) == 2 and min(sides) > o.contour_window_min
        plan = plan_milling_tools(geom, ctx.tools, depth,
                                  max_d=o.contour_max_d if contour_mode else None,
                                  corner_clean=o.corner_clean, min_corner_d=o.min_corner_d,
                                  min_coverage=o.min_coverage)
        W.extend(f"{name}: {w}" for w in plan.warnings)
        for k, (tool, region) in enumerate(plan.steps):
            lab = f"{name} {'VET' if k else 'PHA'} D{tool.diameter:g} Z{z_final:.2f}"
            if k == 0 and contour_mode:
                fin = geom.buffer(-tool.radius)
                rings = [r for q in polygon_parts(fin) for r in oriented_rings(q)]
                per = max(LineString(r).length for r in rings) if rings else 0
                n = _n_tabs(per)
                z_tab = -t + o.tab_height
                W.append(f"{name}: cửa sổ lớn - chỉ cắt viền, lõi giữ bằng {n} tab cao "
                         f"{o.tab_height:g} mm; cần bẻ lõi và sửa tab sau gia công.")
                add(_seg(ctx, tool, lab + f" CAT VIEN {n} TAB", GROUP_MILL,
                         lambda pb, p, rings=rings, n=n, z_tab=z_tab, tool=tool:
                         contour_cut(pb, rings, z_final, p, o, n, z_tab, tool.diameter)))
            else:
                add(_seg(ctx, tool, lab, GROUP_MILL,
                         lambda pb, p, region=region, tool=tool, lab=lab:
                         pocket(pb, region, tool, p, z_final, o, W, label=lab)))
        if segs and plan.corner_radius > 0:
            segs[-1].moves.insert(1, Comment(f"GOC TRONG CON R{plan.corner_radius:g}"))
        return segs

    if f.kind == "profile":
        pts = f.polygon or ctx.part.outline
        geom = feature_geometry(pts)
        if geom.is_empty:
            W.append(f"{name}: không có đường biên - bỏ qua.")
            return segs
        cands = [x for x in ctx.tools if x.kind == "endmill" and x.diameter <= o.contour_max_d + 1e-9
                 and x.flute_length >= -through_z - 1e-6]
        if not cands:
            W.append(f"{name}: không có dao phay đủ dài cho cắt biên - bỏ qua.")
            return segs
        tool = max(cands, key=lambda x: x.diameter)
        z_tab = -t + o.tab_height
        rings = []
        for q in polygon_parts(geom.buffer(tool.radius, join_style="round")):
            rings.append(list(orient(Polygon(q.exterior), sign=-1.0).exterior.coords))  # CW: phay thuận
        per = max(LineString(r).length for r in rings)
        n = _n_tabs(per)
        lab = f"{name} CAT BIEN D{tool.diameter:g} Z{through_z:.2f} {n} TAB"
        W.append(f"{name}: cắt biên ngoài, giữ chi tiết bằng {n} tab cao {o.tab_height:g} mm.")
        add(_seg(ctx, tool, lab, GROUP_PROFILE,
                 lambda pb, p: contour_cut(pb, rings, through_z, p, o, n, z_tab, tool.diameter)))
        return segs

    if f.kind == "hole":
        return _plan_hole(f, name, ctx)

    if f.kind == "counterbore":
        if f.d <= 0 or f.depth <= 0:
            W.append(f"{name}: thiếu đường kính/chiều sâu - bỏ qua.")
            return segs
        tool = choose_circle_endmill(f.d, ctx.tools, f.depth)
        if tool is None:
            W.append(f"{name}: không có dao phay cho bậc D{f.d:g} - bỏ qua.")
            return segs
        lab = f"{name} D{f.d:g} SAU {f.depth:g} DAO D{tool.diameter:g}"
        add(_seg(ctx, tool, lab, GROUP_MILL,
                 lambda pb, p: circle_pocket(pb, f.x, f.y, f.d, -abs(f.depth), tool, p, o, W, label=lab)))
        return segs

    if f.kind == "chamfer":
        tool = ctx.first_tool("chamfer")
        geom = feature_geometry(f.polygon)
        if tool is None or geom.is_empty:
            W.append(f"{name}: không có dao vát mép hoặc polygon rỗng - bỏ qua.")
            return segs
        lab = f"{name} VAT {f.depth:g} DAO D{tool.diameter:g}"
        add(_seg(ctx, tool, lab, GROUP_CHAMFER,
                 lambda pb, p: chamfer(pb, geom, f.depth, tool, p, o, W, label=lab)))
        return segs

    if f.kind == "engrave":
        if (not f.text or f.width <= 0) and len(f.polygon) < 2:
            return segs
        from ..design.engrave import text_strokes
        tool = ctx.first_tool("chamfer") or ctx.first_tool("spot")
        if tool is None:
            ems = [x for x in ctx.tools if x.kind == "endmill"]
            tool = min(ems, key=lambda x: x.diameter) if ems else None
        if tool is None:
            W.append(f"{name}: không có dao khắc (vát/định tâm) - bỏ qua khắc chữ.")
            return segs
        z = -abs(f.depth or 0.3)
        if f.text and f.width > 0:
            strokes = text_strokes(f.text, f.x, f.y, f.width, f.d)   # font 1 nét: chạy dao theo tâm nét
            lab = f"{name} KHAC 1 NET CAO {f.width:g} SAU {abs(z):g} DAO T{tool.t_no}"
        else:                                                         # khắc theo nét (mũi tên...)
            pts = [tuple(q) for q in f.polygon]
            strokes = [pts + [pts[0]] if len(pts) > 2 and pts[0] != pts[-1] else pts]
            lab = f"{name} KHAC NET SAU {abs(z):g} DAO T{tool.t_no}"

        def build(pb, p):
            for st in strokes:
                if pb.x is not None and abs(pb.x - st[0][0]) < 1e-6 and abs(pb.y - st[0][1]) < 1e-6 \
                        and pb.z <= z + 1e-6:
                    pass                                   # nét nối tiếp ngay điểm cuối: khỏi nhấc dao
                else:
                    pb.rapid_xy(*st[0])
                    pb.plunge_to(z, p.plunge)
                for q in st[1:]:
                    pb.feed(q[0], q[1], f=p.feed)
            pb.retract()
        add(_seg(ctx, tool, lab, GROUP_CHAMFER, build))
        return segs

    if f.kind == "slot":
        if len(f.polygon) < 2 or f.width <= 0 or f.depth <= 0:
            W.append(f"{name}: rãnh thiếu polyline/bề rộng/chiều sâu - bỏ qua.")
            return segs
        depth = min(abs(f.depth), t + o.through_extra)
        ms = [x for x in ctx.tools if x.kind == "endmill" and x.diameter <= f.width + 1e-6
              and x.flute_length >= depth - 1e-6]
        if not ms:
            W.append(f"{name}: không có dao phay <= bề rộng rãnh {f.width:g} - bỏ qua.")
            return segs
        tool = max(ms, key=lambda x: x.diameter)
        lab = f"{name} RONG {f.width:g} SAU {depth:g} DAO D{tool.diameter:g}"
        add(_seg(ctx, tool, lab, GROUP_MILL,
                 lambda pb, p: slot(pb, [tuple(q) for q in f.polygon], f.width, -depth, tool, p, o)))
        return segs

    W.append(f"{name}: loại feature '{f.kind}' chưa hỗ trợ - bỏ qua.")
    return segs


def _plan_hole(f: Feature, name: str, ctx: CamContext) -> list[Segment]:
    o, t, W = ctx.opts, ctx.part.thickness, ctx.warnings
    segs: list[Segment] = []
    if f.d <= 0:
        W.append(f"{name}: đường kính lỗ = 0 - bỏ qua.")
        return segs
    through = f.depth <= 0 or f.depth >= t - 1e-6
    blind_depth = min(abs(f.depth), t)
    mill_depth = t + o.through_extra if through else blind_depth
    hp: HolePlan = plan_hole(f.d, f.tolerance, mill_depth + 1.0 if through else blind_depth,
                             ctx.tools, o.drill_tol)
    W.extend(f"{name}: {w}" for w in hp.warnings)
    lab0 = f"{name} D{f.d:g}{' ' + f.tolerance if f.tolerance else ''}"

    def add(s):
        if s is not None:
            segs.append(s)

    def drill_seg(tool: ToolInfo, group: int, label: str) -> None:
        dd = tool.diameter
        depth = (t + o.through_extra + 0.3 * dd) if through else blind_depth
        code = 83 if depth > 3 * dd else 81
        q = round(max(1.0, dd), 3) if code == 83 else None
        add(_seg(ctx, tool, label, group, lambda pb, p: pb.cycle(
            Cycle(code, f.x, f.y, -depth, o.r_plane, p.feed, q))))

    def spot_seg(dd: float) -> None:
        spot = ctx.first_tool("spot")
        if o.spot_drill and spot is not None:
            sd = round(min(0.4 * dd, spot.radius - 0.2), 3)
            add(_seg(ctx, spot, f"{lab0} KHOAN TAM", GROUP_SPOT, lambda pb, p: pb.cycle(
                Cycle(81, f.x, f.y, -sd, o.r_plane, p.feed))))

    def ream_seg(reamer: ToolInfo) -> None:
        depth = (t + 0.5) if through else max(blind_depth - 0.3, 0.1)
        add(_seg(ctx, reamer, f"{lab0} DOA", GROUP_REAM, lambda pb, p: pb.cycle(
            Cycle(85, f.x, f.y, -depth, o.r_plane, p.feed))))

    def mill_circle(tool: ToolInfo, d: float, label: str) -> None:
        add(_seg(ctx, tool, label, GROUP_MILL, lambda pb, p: circle_pocket(
            pb, f.x, f.y, d, -mill_depth, tool, p, o, W, label=label)))

    if hp.method == "drill":
        spot_seg(hp.drill.diameter)
        drill_seg(hp.drill, GROUP_DRILL, f"{lab0} KHOAN D{hp.drill.diameter:g}")
    elif hp.method == "drill_ream":
        spot_seg(hp.drill.diameter)
        drill_seg(hp.drill, GROUP_DRILL, f"{lab0} KHOAN MOI D{hp.drill.diameter:g}")
        ream_seg(hp.reamer)
    elif hp.method == "interp":
        if hp.reamer is not None:
            mill_circle(hp.endmill, f.d - 0.15, f"{lab0} PHAY MOI D{f.d - 0.15:g}")
            ream_seg(hp.reamer)
        else:
            mill_circle(hp.endmill, f.d, f"{lab0} PHAY NOI SUY - KIEM TRA DUNG SAI")
    elif hp.method == "helical":
        mill_circle(hp.endmill, f.d, f"{lab0} PHAY XOAN OC DAO D{hp.endmill.diameter:g}")
    return segs


# ------------------------------------------------------------------ gom & sắp xếp
def order_segments(segs: list[Segment], start: XY = (0.0, 0.0)) -> list[list[Segment]]:
    """Gom theo dao (thứ tự nhóm nguyên công, dao phay lớn trước), trong mỗi dao sắp theo
    láng giềng gần nhất. Trả về danh sách khối dao, mỗi khối là list Segment."""
    def gkey(s: Segment):
        if s.group in (GROUP_MILL, GROUP_PROFILE):
            return (s.group, -s.tool.diameter, s.tool.t_no)
        return (s.group, s.tool.diameter, s.tool.t_no)

    blocks: dict[tuple, list[Segment]] = {}
    for s in segs:
        blocks.setdefault(gkey(s), []).append(s)
    out: list[list[Segment]] = []
    pos = start
    for key in sorted(blocks):
        rem = list(blocks[key])
        ordered = []
        while rem:
            nxt = min(rem, key=lambda s: math.dist(pos, s.start))
            rem.remove(nxt)
            ordered.append(nxt)
            pos = nxt.end
        if out and out[-1][0].tool.t_no == ordered[0].tool.t_no:
            out[-1].extend(ordered)        # cùng dao liên tiếp -> không thay dao
        else:
            out.append(ordered)
    return out


def mirror_feature(f: Feature, stock_y: float) -> Feature:
    """Lật phôi quanh trục X: y' = stock_y - y."""
    return replace(f, polygon=[(x, stock_y - y) for x, y in f.polygon], y=stock_y - f.y)
