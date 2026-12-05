"""Kiểm tra chương trình G-code trước khi đưa ra máy.

Mô phỏng lại file .NC (đọc chính G-code, không dùng dữ liệu CAM trung gian) rồi kiểm tra:
- Dao / đầu kẹp dao va chạm đồ kẹp (kẹp là hình hộp: vùng XY + chiều cao trên mặt phôi).
- Chạy nhanh G00 vào trong phôi (Z < 0 trong vùng phôi).
- Ăn quá chiều dày phôi: Z thấp hơn đáy phôi + độ sâu cho phép vào tấm lót.
- Chiều dài lưỡi dao không đủ, đầu kẹp dao chạm mặt phôi (chiều dài nhô không đủ).
- Vượt hành trình máy X/Y/Z (cần tọa độ máy của gốc G54 và giá trị bù H của dao).
- Đồng bộ thư viện dao: số T có trong thư viện, G43 H.. khớp số bù H khai báo.

Tọa độ: theo mặt đang gia công, gốc góc dưới-trái phôi, Z0 mặt trên phôi.
Máy Fanuc: tọa độ máy chạy từ -hành trình đến 0 (điểm gốc máy ở đầu dương mỗi trục).
"""
from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass, field
from typing import Iterable, Optional

from shapely.geometry import LineString, Point, box

from .tooling import ToolInfo

EPS = 1e-3
CLAMP_MARGIN = 1.0          # khe hở tối thiểu giữa dao/đầu kẹp và đồ kẹp (mm)
HOLDER_MARGIN = 1.0         # khe hở tối thiểu giữa đầu kẹp dao và mặt phôi (mm)
HOME_Z = 99.0               # điểm Z giả sau G28/G53 trong mô phỏng -> bỏ qua


# ------------------------------------------------------------------ dữ liệu
@dataclass
class Clamp:
    """Đồ kẹp: hình chữ nhật XY (tọa độ mặt đang gia công) và chiều cao so với mặt trên phôi."""
    x0: float
    y0: float
    x1: float
    y1: float
    height: float = 15.0
    name: str = ""

    def norm(self) -> "Clamp":
        return Clamp(min(self.x0, self.x1), min(self.y0, self.y1), max(self.x0, self.x1),
                     max(self.y0, self.y1), self.height, self.name)


def clamps_to_json(clamps: Iterable[Clamp]) -> str:
    return json.dumps([asdict(c) for c in clamps], ensure_ascii=False)


def clamps_from_json(text: str) -> list[Clamp]:
    try:
        data = json.loads(text or "[]")
        return [Clamp(**{k: d[k] for k in ("x0", "y0", "x1", "y1", "height", "name") if k in d}).norm()
                for d in data]
    except (ValueError, TypeError, KeyError):
        return []


def _setting(db, key: str, default: float) -> float:
    if db is None:
        return default
    try:
        return float(db.get_setting(key, str(default)) or default)
    except (TypeError, ValueError):
        return default


def default_clamps(stock_x: float, stock_y: float, db=None) -> list[Clamp]:
    """Kẹp mặc định trên 2 cạnh dài của phôi theo Cài đặt (rộng, phần đè lên phôi, chiều cao, số kẹp/cạnh)."""
    w = _setting(db, "cam_clamp_w", 30.0)
    ov = _setting(db, "cam_clamp_overlap", 8.0)
    h = _setting(db, "cam_clamp_h", 15.0)
    n = max(1, int(_setting(db, "cam_clamp_per_side", 2)))
    out_len = 25.0                        # phần kẹp nằm ngoài phôi
    out: list[Clamp] = []
    along_x = stock_x >= stock_y
    length = stock_x if along_x else stock_y
    for i in range(n):
        c = length * (i + 0.5) / n
        a0, a1 = c - w / 2, c + w / 2
        if along_x:
            out.append(Clamp(a0, -out_len, a1, ov, h, f"K{2 * i + 1}"))
            out.append(Clamp(a0, stock_y - ov, a1, stock_y + out_len, h, f"K{2 * i + 2}"))
        else:
            out.append(Clamp(-out_len, a0, ov, a1, h, f"K{2 * i + 1}"))
            out.append(Clamp(stock_x - ov, a0, stock_x + out_len, a1, h, f"K{2 * i + 2}"))
    return out


@dataclass
class Issue:
    level: str                  # error / warn
    code: str
    message: str
    line: Optional[int] = None  # số dòng 1-based trong file .NC
    tool: int = 0
    x: Optional[float] = None
    y: Optional[float] = None
    z: Optional[float] = None

    def text(self) -> str:
        tag = "LỖI" if self.level == "error" else "Chú ý"
        where = f" (dòng {self.line})" if self.line else ""
        return f"[{tag}]{where} {self.message}"


@dataclass
class ToolUse:
    t_no: int
    max_depth: float = 0.0          # sâu nhất trong vùng phôi (mm, dương)
    min_z: float = 0.0
    max_z: float = -1e9
    cut_length: float = 0.0
    h_called: Optional[int] = None


@dataclass
class VerifyReport:
    issues: list[Issue] = field(default_factory=list)
    extents: tuple[float, float, float, float, float, float] = (0, 0, 0, 0, 0, 0)  # xmin xmax ymin ymax zmin zmax
    tools: dict[int, ToolUse] = field(default_factory=dict)
    n_points: int = 0

    @property
    def errors(self) -> list[Issue]:
        return [i for i in self.issues if i.level == "error"]

    @property
    def warnings(self) -> list[Issue]:
        return [i for i in self.issues if i.level != "error"]

    @property
    def ok(self) -> bool:
        return not self.errors

    def summary(self) -> str:
        if not self.issues:
            return "Không phát hiện lỗi."
        return f"{len(self.errors)} lỗi, {len(self.warnings)} chú ý."


# ------------------------------------------------------------------ kiểm tra
def _seg_bbox_hit(ax, ay, bx, by, x0, y0, x1, y1, pad) -> bool:
    return not (max(ax, bx) < x0 - pad or min(ax, bx) > x1 + pad or
                max(ay, by) < y0 - pad or min(ay, by) > y1 + pad)


def _xy_dist(ax, ay, bx, by, geom) -> float:
    g = Point(ax, ay) if abs(ax - bx) < 1e-9 and abs(ay - by) < 1e-9 else LineString([(ax, ay), (bx, by)])
    return g.distance(geom)


def _scan_tool_calls(gcode: str) -> list[tuple[int, str, int]]:
    """[(dòng 1-based, 'T'|'H', số)] cho các lệnh T.. M06 và G43 H.."""
    import re
    out = []
    for i, raw in enumerate(gcode.splitlines(), 1):
        line = re.sub(r"\(.*?\)", "", raw).upper()
        if re.search(r"M0?6(?!\d)", line):
            m = re.search(r"T(\d+)", line)
            if m:
                out.append((i, "T", int(m.group(1))))
        if re.search(r"G43(?!\d)", line):
            m = re.search(r"H(\d+)", line)
            if m:
                out.append((i, "H", int(m.group(1))))
    return out


def verify_program(gcode: str, stock_x: float, stock_y: float, thickness: float,
                   tools: Iterable[ToolInfo], machine: Optional[dict] = None,
                   clamps: Optional[Iterable[Clamp]] = None, db=None, clear_z: float = 10.0,
                   spoil_max: Optional[float] = None) -> VerifyReport:
    from .fanuc import parse_gcode_points
    lib = {t.t_no: t for t in tools}
    machine = machine or {}
    clamps = [c.norm() for c in (clamps or [])]
    if spoil_max is None:
        spoil_max = _setting(db, "cam_spoil_max", 1.5)
    default_holder = _setting(db, "cam_holder_d", 32.0)
    rep = VerifyReport()
    once: set[tuple] = set()

    def add(level, code, msg, line=None, tool=0, x=None, y=None, z=None, key=None):
        k = key or (code, tool)
        if k in once:
            return
        once.add(k)
        rep.issues.append(Issue(level, code, msg, line, tool, x, y, z))

    # --- đồng bộ thư viện dao
    cur = 0
    no_h: list[str] = []
    no_stick: list[str] = []
    for line, kind, no in _scan_tool_calls(gcode):
        if kind == "T":
            cur = no
            t = lib.get(no)
            if t is None:
                add("error", "tool_missing", f"Dao T{no} không có trong thư viện dao (hoặc đã ngừng dùng).",
                    line, no)
            else:
                if t.length <= 0 and f"T{no}" not in no_h:
                    no_h.append(f"T{no}")
                if t.stickout <= 0 and f"T{no}" not in no_stick:
                    no_stick.append(f"T{no}")
        else:
            rep.tools.setdefault(cur, ToolUse(cur)).h_called = no
            t = lib.get(cur)
            if t is not None and t.h_no != no:
                add("error", "h_mismatch", f"G43 H{no} không khớp số bù H{t.h_no} của T{cur} trong thư viện.",
                    line, cur)

    if no_h:
        add("warn", "no_h_value", f"{', '.join(no_h)} chưa có giá trị bù H đo trên máy - chưa kiểm tra được "
            f"hành trình Z. Nhập bù dao từ máy (Cài đặt > Dao cụ).")
    if no_stick:
        add("warn", "no_stickout", f"{', '.join(no_stick)} chưa khai báo chiều dài nhô - tạm tính = lưỡi + 10 mm.")

    pts = parse_gcode_points(gcode)
    rep.n_points = len(pts)
    if not pts:
        rep.issues.append(Issue("warn", "empty", "Không đọc được chuyển động nào trong chương trình."))
        return rep

    stock = box(0, 0, stock_x, stock_y)
    z_floor = -(thickness + spoil_max)
    xs, ys, zs = [], [], []
    for (ax, ay, az, _ar, at, _al), (bx, by, bz, br, bt, bl) in zip(pts, pts[1:]):
        line = bl + 1
        t = lib.get(bt)
        r = t.radius if t else 0.0
        if bz < HOME_Z:
            xs.append(bx)
            ys.append(by)
            zs.append(bz)
        if at != bt or az >= HOME_Z or bz >= HOME_Z:
            continue                               # điểm đầu sau thay dao / về gốc
        use = rep.tools.setdefault(bt, ToolUse(bt))
        zmin = min(az, bz)
        use.min_z = min(use.min_z, zmin)
        use.max_z = max(use.max_z, az, bz)
        moved_xy = abs(ax - bx) > EPS or abs(ay - by) > EPS
        if not br:
            use.cut_length += math.dist((ax, ay, az), (bx, by, bz))
        in_stock = zmin < -EPS and _seg_bbox_hit(ax, ay, bx, by, 0, 0, stock_x, stock_y, r) and \
            _xy_dist(ax, ay, bx, by, stock) < r - EPS + (0 if r else EPS * 2)

        # chạy nhanh vào phôi (đi xuống hoặc đi ngang khi đang dưới mặt phôi)
        if br and in_stock and (moved_xy or bz < az - EPS):
            add("error", "rapid_in_stock", f"T{bt}: chạy nhanh G00 trong vật liệu tại Z{zmin:.3f}.",
                line, bt, bx, by, bz)
        # ăn quá chiều dày phôi
        if zmin < z_floor - EPS:
            add("error", "too_deep", f"T{bt}: Z{zmin:.3f} sâu hơn đáy phôi {thickness:g} + tấm lót "
                f"{spoil_max:g} mm - ăn vào bàn máy / tấm lót quá sâu.", line, bt, bx, by, zmin)
        if in_stock:
            depth = -zmin
            use.max_depth = max(use.max_depth, min(depth, thickness + spoil_max))
            if t is not None:
                if depth > t.flute_length + 0.05:
                    add("error", "flute_short", f"T{bt}: ăn sâu {depth:.2f} mm > chiều dài lưỡi "
                        f"{t.flute_length:g} mm.", line, bt, bx, by, zmin)
                stick = t.stickout_or_default
                if depth > stick - HOLDER_MARGIN:
                    add("error", "holder_stock", f"T{bt}: đầu kẹp dao chạm phôi - ăn sâu {depth:.2f} mm, dao "
                        f"chỉ nhô {stick:g} mm.", line, bt, bx, by, zmin)
        # va chạm đồ kẹp
        if t is not None:
            stick = t.stickout_or_default
            hr = (t.holder_d or default_holder) / 2.0
            for c in clamps:
                if zmin >= c.height:
                    continue
                cb = box(c.x0, c.y0, c.x1, c.y1)
                pad = max(r, hr) + CLAMP_MARGIN
                if not _seg_bbox_hit(ax, ay, bx, by, c.x0, c.y0, c.x1, c.y1, pad):
                    continue
                d = _xy_dist(ax, ay, bx, by, cb)
                kind = "G00" if br else "cắt"
                if d < r + CLAMP_MARGIN:
                    add("error", "clamp_tool", f"T{bt} ({kind}) chạm kẹp {c.name or ''} cao {c.height:g} mm "
                        f"tại Z{zmin:.2f}, cách {d:.1f} mm.", line, bt, bx, by, zmin, key=("clamp_tool", bt, c.name,
                                                                                         id(c)))
                elif zmin + stick < c.height and d < hr + CLAMP_MARGIN:
                    add("error", "clamp_holder", f"T{bt}: đầu kẹp dao (D{2 * hr:g}) chạm kẹp {c.name or ''} "
                        f"tại Z{zmin:.2f}.", line, bt, bx, by, zmin, key=("clamp_holder", bt, c.name, id(c)))
    if xs:
        rep.extents = (min(xs), max(xs), min(ys), max(ys), min(zs), max(zs))
    _check_travel(rep, lib, machine, add)
    return rep


def _check_travel(rep: VerifyReport, lib: dict, machine: dict, add) -> None:
    xmin, xmax, ymin, ymax, _zmin, _zmax = rep.extents
    rmax = max([lib[t].radius for t in rep.tools if t in lib] or [0.0])
    name = machine.get("name") or "máy"
    trav = {a: float(machine.get(f"travel_{a}") or 0) for a in "xyz"}
    g54 = {a: machine.get(f"g54_{a}") for a in "xyz"}
    for a, lo, hi in (("x", xmin, xmax), ("y", ymin, ymax)):
        if trav[a] <= 0:
            continue
        if g54[a] is None:
            if hi - lo + 2 * rmax > trav[a] + EPS:
                add("error", f"travel_{a}", f"Vùng chạy dao {a.upper()} rộng {hi - lo + 2 * rmax:.1f} mm > "
                    f"hành trình {trav[a]:g} mm của {name}.")
            continue
        m_lo, m_hi = lo + float(g54[a]), hi + float(g54[a])
        if m_lo < -trav[a] - EPS:
            add("error", f"travel_{a}-", f"Vượt hành trình {a.upper()}- của {name}: tọa độ máy {m_lo:.1f} < "
                f"{-trav[a]:g}. Dời gốc G54 hoặc gá phôi lại.")
        if m_hi > EPS:
            add("error", f"travel_{a}+", f"Vượt hành trình {a.upper()}+ của {name}: tọa độ máy {m_hi:.1f} > 0.")
    if g54["x"] is None or g54["y"] is None:
        add("warn", "no_g54", f"Chưa nhập tọa độ máy của gốc G54 cho {name} - chỉ kiểm tra được bề rộng "
            f"vùng chạy dao, chưa kiểm tra được vị trí so với hành trình.")
    if trav["z"] <= 0 or g54["z"] is None:
        return
    for t_no, use in rep.tools.items():
        t = lib.get(t_no)
        if t is None or t.length <= 0 or use.max_z < -1e8:
            continue
        low = use.min_z + float(g54["z"]) + t.length
        high = use.max_z + float(g54["z"]) + t.length
        if low < -trav["z"] - EPS:
            add("error", "travel_z-", f"T{t_no}: vượt hành trình Z- của {name} (tọa độ máy {low:.1f} < "
                f"{-trav['z']:g}). Dao quá ngắn hoặc phôi quá thấp - kê cao phôi.", tool=t_no)
        if high > EPS:
            add("error", "travel_z+", f"T{t_no}: vượt hành trình Z+ của {name} (tọa độ máy {high:.1f} > 0). "
                f"Dao quá dài - giảm Z an toàn / Z bắt đầu hoặc dùng dao ngắn hơn.", tool=t_no)
