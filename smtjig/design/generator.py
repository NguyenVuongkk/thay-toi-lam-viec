"""Sinh thiết kế jig sơ bộ từ dữ liệu bảng mạch.

GIẢ ĐỊNH & QUY ƯỚC (người duyệt bản vẽ cần biết):

1. Tọa độ: đầu vào theo hệ BẢNG MẠCH (models.py: gốc = góc dưới-trái khung bao viền
   bảng, nhìn từ mặt TOP). Mọi feature xuất ra theo hệ CHI TIẾT: gốc (0,0) = góc
   dưới-trái PHÔI THÔ, Z=0 = mặt trên phôi. Biên chi tiết (outline) nằm lệch vào trong
   phôi một khoảng `stock_allowance` mỗi cạnh. Phép biến đổi board → chi tiết là phép
   tịnh tiến thuần: x_ct = x_pcb − xmin_pcb + stock_allowance + margin_x (tương tự Y).
2. Bảng mạch luôn đặt MẶT TRÊN HƯỚNG LÊN trên jig (wave_pallet, reflow_carrier,
   print_support, router_fixture, assembly_jig): mặt dưới bảng mạch tựa xuống jig, linh
   kiện mặt dưới chạm jig ⇒ hốc tránh nằm ở mặt TOP của jig; X, Y giữ nguyên (không lật
   gương). Tấm ép trên (router/lắp ráp) dùng cùng hệ XY nhìn từ trên xuống như đế.
3. `Feature.depth` luôn đo từ mặt gia công của feature (side) — với hốc mặt top là
   khoảng cách từ Z=0 xuống đáy hốc (đã gồm chiều sâu hốc ôm bảng mạch). Feature
   side='bottom' (vát mép đáy cửa sổ hàn) vẫn ghi tọa độ XY theo hệ nhìn từ mặt TOP —
   module CAM tự lấy đối xứng khi lật phôi.
4. Lỗ chốt định vị: chốt bậc SUS304, đầu chốt = lỗ PCB − pin_clearance, thân chốt ép
   vào lỗ jig dung sai H7 (đường kính thân lấy theo dãy chuẩn ≥ đầu chốt, ưu tiên Ø3/Ø4
   có sẵn mũi doa). Lỗ chốt khoan thủng để có thể đóng chốt ra khi thay.
5. Slot (rãnh router) là polyline; đường khép kín được biểu diễn bằng cách lặp lại điểm
   đầu ở cuối danh sách.
6. Hốc linh kiện: hình chữ nhật thân + khe hở XY, bo góc theo bán kính dao phay hốc
   (pocket_tool_d/2) và nới ra để góc bo không lẹm vào khe hở. Hai hốc có vách < min_wall
   được gộp (sâu = sâu lớn nhất). Hốc sâu hơn (dày − min_floor) → khoét thủng + cảnh báo.
7. JigPart.qty = số lượng cho 1 bộ jig; số bộ lưu ở JigDesign.params['quantity'].
   PurchasedItem.qty cũng tính cho 1 bộ.
"""
from __future__ import annotations

import math
from typing import Iterable

from shapely import affinity
from shapely.geometry import LineString, MultiPolygon, Point as SPt, Polygon as SPoly, box
from shapely.geometry.polygon import orient
from shapely.ops import split, unary_union
from shapely.validation import make_valid

from ..models import (JIG_TYPES, BoardData, Component, Feature, Hole, JigDesign, JigPart,
                      PurchasedItem)
from .rules import NUT_TABLE, fmt, get_rules, material_code, round_up_std

__all__ = ["generate_design"]

_QS = 8   # số đoạn cho 1/4 cung tròn khi buffer


# ================================================================ hình học

UNSURE_SOURCES = ("estimated", "tentative")  # nguồn kích thước chưa tin cậy
# Jig SMT: không yêu cầu tấm thép đè (steel_cover) thì chỉ có tấm chính — không chốt/kẹp/nam châm/vít/keo
SMT_PLATE_ONLY_TYPES = ("wave_pallet", "reflow_carrier", "print_support")


def _polys(geom) -> list[SPoly]:
    if geom is None or geom.is_empty:
        return []
    if isinstance(geom, SPoly):
        return [geom] if geom.area > 1e-6 else []
    if hasattr(geom, "geoms"):
        out = []
        for g in geom.geoms:
            out.extend(_polys(g))
        return out
    return []


def _no_holes(poly: SPoly, depth: int = 0) -> list[SPoly]:
    """Feature chỉ chứa 1 đa giác đơn (không có lỗ đảo) → cắt đôi qua đảo."""
    if not poly.interiors or depth > 12:
        return [poly]
    hole = poly.interiors[0]
    cx = hole.centroid.x
    minx, miny, maxx, maxy = poly.bounds
    line = LineString([(cx, miny - 1), (cx, maxy + 1)])
    out = []
    for p in _polys(split(poly, line)):
        out.extend(_no_holes(p, depth + 1))
    return out


def _coords(poly: SPoly) -> list[tuple[float, float]]:
    pts = [(round(x, 4), round(y, 4)) for x, y in orient(poly, 1.0).exterior.coords]
    return pts[:-1]


def _rrect(x0: float, y0: float, x1: float, y1: float, r: float) -> SPoly:
    r = max(0.0, min(r, (x1 - x0) / 2 - 1e-6, (y1 - y0) / 2 - 1e-6))
    if r <= 0:
        return box(x0, y0, x1, y1)
    return box(x0 + r, y0 + r, x1 - r, y1 - r).buffer(r, quad_segs=_QS)


def _circle(x: float, y: float, d: float) -> SPoly:
    return SPt(x, y).buffer(d / 2, quad_segs=_QS)


def _close(geom, r: float):
    return geom.buffer(r, quad_segs=_QS).buffer(-r, quad_segs=_QS)


def _open(geom, r: float):
    return geom.buffer(-r, quad_segs=_QS).buffer(r, quad_segs=_QS)


def _round_pocket_rect(cx: float, cy: float, L: float, W: float, rot: float,
                       clr: float, r_tool: float) -> SPoly:
    """Hốc chữ nhật tránh thân L×W, khe hở clr, góc bo ≥ r_tool mà không lẹm khe hở."""
    if r_tool <= clr:
        s, rc = clr, clr
    else:
        s, rc = clr + r_tool * (1 - 1 / math.sqrt(2)), r_tool
    hx, hy = max(L / 2 + s, rc + 0.01), max(W / 2 + s, rc + 0.01)
    g = box(-hx + rc, -hy + rc, hx - rc, hy - rc).buffer(rc, quad_segs=_QS)
    g = affinity.rotate(g, rot, origin=(0, 0))
    return affinity.translate(g, cx, cy)


def _corner_reliefs(poly: SPoly, r: float, max_angle: float = 170.0) -> SPoly:
    """Khoét giảm góc (dog-bone) ở các góc lồi của hốc ôm bảng mạch để mép PCB vuông vẫn lọt."""
    poly = orient(poly, 1.0)
    pts = list(poly.exterior.coords)[:-1]
    circles = []
    n = len(pts)
    for i in range(n):
        ax, ay = pts[i - 1]
        vx, vy = pts[i]
        bx, by = pts[(i + 1) % n]
        e1 = (vx - ax, vy - ay)
        e2 = (bx - vx, by - vy)
        cross = e1[0] * e2[1] - e1[1] * e2[0]
        if cross <= 0:
            continue
        u1 = (ax - vx, ay - vy)
        u2 = (bx - vx, by - vy)
        l1, l2 = math.hypot(*u1), math.hypot(*u2)
        if l1 < 1e-6 or l2 < 1e-6:
            continue
        u1 = (u1[0] / l1, u1[1] / l1)
        u2 = (u2[0] / l2, u2[1] / l2)
        ang = math.degrees(math.acos(max(-1.0, min(1.0, u1[0] * u2[0] + u1[1] * u2[1]))))
        if ang > max_angle:
            continue
        bis = (u1[0] + u2[0], u1[1] + u2[1])
        lb = math.hypot(*bis)
        if lb < 1e-9:
            continue
        circles.append(_circle(vx + bis[0] / lb * r, vy + bis[1] / lb * r, 2 * r))
    return unary_union([poly, *circles]) if circles else poly


def _merge_close(items: list[dict], min_wall: float, notes: list[str] | None, what: str = "hốc") -> list[dict]:
    """Gộp các vùng có vách ngăn < min_wall (vách mỏng dễ gãy/cháy dao)."""
    items = [dict(it) for it in items]
    r = min_wall / 2 + 0.05
    changed = True
    while changed:
        changed = False
        for i in range(len(items)):
            for j in range(i + 1, len(items)):
                a, b = items[i], items[j]
                if a["geom"].distance(b["geom"]) < min_wall - 1e-9:
                    g = unary_union([a["geom"], b["geom"]])
                    if a["geom"].distance(b["geom"]) > 1e-9:
                        g = unary_union([_close(g, r), a["geom"], b["geom"]])
                    mixed = a.get("_mixed") or b.get("_mixed") or (
                        a["geom"].distance(b["geom"]) > 1e-9 and a["depth"] != b["depth"])
                    items[i] = {"geom": g, "depth": max(a["depth"], b["depth"]),
                                "refs": a["refs"] + b["refs"], "_mixed": mixed}
                    del items[j]
                    changed = True
                    break
            if changed:
                break
    groups = [it for it in items if it.pop("_mixed", False)]
    if notes is not None and groups:
        desc = "; ".join(f"{_short_refs(it['refs'], 4)} sâu {fmt(it['depth'])}" for it in groups[:5])
        notes.append(f"Gộp {len(groups)} cụm {what} có vách ngăn < {fmt(min_wall)} mm thành hốc chung (lấy độ sâu "
                     f"lớn nhất): {desc}" + (f"; … và {len(groups) - 5} cụm khác." if len(groups) > 5 else "."))
    return items


def _short_refs(refs: list[str], n: int = 6) -> str:
    return ", ".join(refs[:n]) + (f"… (+{len(refs) - n})" if len(refs) > n else "")


# ================================================================ bộ dựng
def rotate_board(board: BoardData, angle: float) -> BoardData:
    """Xoay bảng mạch quanh gốc (độ, ngược chiều kim đồng hồ) rồi đưa góc dưới-trái khung bao về (0,0)."""
    from ..models import Pad
    a = math.radians(angle)
    c, s_ = round(math.cos(a), 12), round(math.sin(a), 12)

    def rp(x, y):
        return x * c - y * s_, x * s_ + y * c

    pts = [rp(x, y) for x, y in board.outline]
    x0 = min(p[0] for p in pts)
    y0 = min(p[1] for p in pts)

    def tp(x, y):
        X, Y = rp(x, y)
        return round(X - x0, 4), round(Y - y0, 4)

    swap = abs(s_) > 0.5
    comps = []
    for cp in board.components:
        x, y = tp(cp.x, cp.y)
        comps.append(Component(**{**cp.__dict__, "x": x, "y": y, "rotation": (cp.rotation + angle) % 360}))
    return BoardData(
        name=board.name, thickness=board.thickness, warnings=list(board.warnings),
        outline=[(round(x - x0, 4), round(y - y0, 4)) for x, y in pts],
        holes=[Hole(*tp(h.x, h.y), h.d, h.plated) for h in board.holes],
        components=comps,
        pads=[Pad(*tp(p.x, p.y), p.h if swap else p.w, p.w if swap else p.h, p.side, p.shape)
              for p in board.pads])



def _engrave_text(x: float, y: float, h: float, depth: float, text: str, align: str = "left",
                  role: str = "engrave", note: str = "") -> Feature:
    """Chữ khắc font 1 nét đặt tại (x, y) = điểm canh `align` (left/center/right), giữa chiều cao chữ.
    Feature lưu theo quy ước chung: (x, y) góc dưới-trái, width = cao chữ, polygon = khung bao."""
    from .engrave import text_size
    w, hh = text_size(text, h)
    x0 = x - {"left": 0.0, "center": w / 2, "right": w}.get(align, 0.0)
    y0 = y - hh / 2
    x0, y0 = round(x0, 3), round(y0, 3)
    return Feature(kind="engrave", side="top", x=x0, y=y0, width=h, depth=depth, text=text, align=align,
                   role=role, polygon=[(x0, y0), (round(x0 + w, 3), y0), (round(x0 + w, 3), round(y0 + hh, 3)),
                                       (x0, round(y0 + hh, 3))],
                   note=f"{note} (chữ 1 nét \"{text}\" cao {fmt(h)} mm, sâu {fmt(depth)} mm)")

class _Builder:
    def __init__(self, board: BoardData, jig_type: str, order_code: str, quantity: int,
                 db, params: dict | None):
        if jig_type not in JIG_TYPES:
            raise ValueError(f"Loại jig không hợp lệ: {jig_type}")
        if len(board.outline) < 3:
            raise ValueError("Bảng mạch chưa có đường viền (outline) — không thể thiết kế jig.")
        self.jig_type = jig_type
        self.order_code = order_code
        self.quantity = max(1, int(quantity))
        self.db = db
        self.r = get_rules(jig_type, params)
        self.rotation = self._pick_rotation(board)
        self.board = rotate_board(board, self.rotation) if self.rotation else board
        board = self.board
        self.plate_only = jig_type in SMT_PLATE_ONLY_TYPES and not self.r.get("steel_cover")
        self.notes: list[str] = []
        self.parts: list[JigPart] = []
        self.purchased: list[PurchasedItem] = []
        self._part_seq = 0
        self.part_offsets: dict[str, list[float]] = {}   # part_no → dịch board→chi tiết

        pins_make = self.r.get("pins_make")
        if not pins_make and db is not None:
            try:
                pins_make = db.get_setting("pins_make", "purchase")
            except Exception:  # noqa: BLE001
                pins_make = None
        self.pins_make = pins_make if pins_make in ("purchase", "lathe") else "purchase"
        self.r["pins_make"] = self.pins_make

        bp = make_valid(SPoly(board.outline))
        bp = max(_polys(bp), key=lambda p: p.area)
        self.bx0, self.by0, bx1, by1 = bp.bounds
        self.bw, self.bh = bx1 - self.bx0, by1 - self.by0
        self.board_poly = bp
        self.tp = board.thickness or 1.6

        # Vị trí bảng mạch trong hệ chi tiết đế
        r = self.r
        if jig_type == "print_support":
            r["margin_y"] = -float(r.get("support_inset_y", 3.0))
        self.sa = float(r["stock_allowance"])
        self.mx, self.my = float(r["margin_x"]), float(r["margin_y"])
        if jig_type == "smt_carrier":
            step = float(r.get("jig_size_step") or 1.0)
            jw = r.get("jig_w") or math.ceil((self.bw + 2 * self.mx) / step - 1e-6) * step
            jh = r.get("jig_h") or math.ceil((self.bh + 2 * self.my) / step - 1e-6) * step
            r["jig_w"], r["jig_h"] = float(jw), float(jh)
            self.mx, self.my = (float(jw) - self.bw) / 2, (float(jh) - self.bh) / 2
            mm = float(r.get("min_margin") or 0)
            if min(self.mx, self.my) < mm - 1e-6:
                self._early_notes = [f"CẢNH BÁO: lề từ mép PCB tới mép jig chỉ còn X {fmt(round(self.mx, 1))} / "
                                     f"Y {fmt(round(self.my, 1))} mm (< {fmt(mm)} mm tối thiểu) — đề nghị khách "
                                     f"tăng kích thước jig lên ≥ {fmt(math.ceil(self.bw + 2 * mm))}×"
                                     f"{fmt(math.ceil(self.bh + 2 * mm))} mm."]
        self.pw = self.bw + 2 * self.mx
        self.ph = self.bh + 2 * self.my
        self.ox = self.sa + self.mx
        self.oy = self.sa + self.my

        self._validate_board()
        self._classify_holes()
        for n in getattr(self, "_early_notes", []):
            self.note(n)
        if self.rotation:
            self.note(f"Bảng mạch xoay {fmt(self.rotation)}° (ngược chiều kim đồng hồ) để cạnh dài nằm theo "
                      "chiều dài jig.")

    def _pick_rotation(self, board: BoardData) -> float:
        rot = self.r.get("board_rotation", 0)
        if rot in (None, "", 0, "0"):
            return 0.0
        if rot != "auto":
            return float(rot) % 360 if float(rot) % 360 != 270 else -90.0
        if self.jig_type != "smt_carrier":
            return 0.0
        bw, bh = board.width, board.height
        jw, jh = self.r.get("jig_w"), self.r.get("jig_h")
        if jw and jh:
            want_landscape = float(jw) >= float(jh)
        else:
            want_landscape = True          # cạnh dài theo chiều chạy băng tải (X)
        return -90.0 if (bw >= bh) != want_landscape and abs(bw - bh) > 1e-6 else 0.0

    # ------------------------------------------------------------ tiện ích
    def T(self, geom, dx: float = 0.0, dy: float = 0.0):
        """Board → hệ chi tiết đế (dx, dy: dịch thêm cho chi tiết khác)."""
        return affinity.translate(geom, self.ox - self.bx0 + dx, self.oy - self.by0 + dy)

    def tpt(self, x: float, y: float, dx: float = 0.0, dy: float = 0.0) -> tuple[float, float]:
        return (round(x - self.bx0 + self.ox + dx, 4), round(y - self.by0 + self.oy + dy, 4))

    def next_part_no(self) -> str:
        self._part_seq += 1
        return f"{self.order_code}-{self._part_seq:02d}"

    def note(self, s: str) -> None:
        if s not in self.notes:
            self.notes.append(s)

    def buy(self, code: str, name: str, category: str, spec: str, qty: float,
            unit: str = "cái", material: str = "") -> None:
        if self.plate_only and category != "raw_plate":
            return   # jig SMT không có tấm thép: không mua chi tiết phụ
        for it in self.purchased:
            if it.code == code and it.spec == spec:
                it.qty += qty
                return
        self.purchased.append(PurchasedItem(code=code, name=name, category=category, spec=spec,
                                            qty=qty, unit=unit, material=material))

    def comp_dims(self, c: Component) -> tuple[float, float, float]:
        r = self.r
        L = c.length if c.length else r["default_comp_size"]
        W = c.width if c.width else r["default_comp_size"]
        H = c.height if c.height is not None else r["default_comp_height"]
        if c.dims_source in UNSURE_SOURCES and c.height is not None:
            H = float(H) + float(r.get("comp_unsure_extra_z") or 0.0)
        return float(L), float(W), float(H)

    # ------------------------------------------------------------ kiểm tra dữ liệu
    def _validate_board(self) -> None:
        missing = [c.ref for c in self.board.components if not c.has_dims()]
        if missing:
            self.note(f"Linh kiện thiếu kích thước ({len(missing)}): {', '.join(missing[:12])}"
                      f"{'…' if len(missing) > 12 else ''} — dùng kích thước giả định "
                      f"{fmt(self.r['default_comp_size'])}×{fmt(self.r['default_comp_size'])}"
                      f"×{fmt(self.r['default_comp_height'])} mm, cần kiểm tra lại.")
        unsure = sorted({c.package or c.ref for c in self.board.components
                         if c.has_dims() and c.dims_source in UNSURE_SOURCES})
        if unsure and self.r.get("comp_unsure_extra_z"):
            self.note(f"Chiều cao chưa chắc chắn ({len(unsure)} package: {', '.join(unsure[:10])}"
                      f"{'…' if len(unsure) > 10 else ''}) — hốc tránh đã khoét sâu thêm "
                      f"{fmt(self.r['comp_unsure_extra_z'])} mm cho an toàn; nên đo thực tế rồi xác nhận lại.")
        for w in self.board.warnings:
            self.note(f"Dữ liệu bảng mạch: {w}")

    def _classify_holes(self) -> None:
        r = self.r
        b = self.board
        mounts = b.mounting_holes()
        tooling = [h for h in mounts if not h.plated and h.d <= r["tooling_hole_max_d"]]

        def far_pair(hs: list[Hole]) -> list[Hole]:
            best, bd = [], -1.0
            for i in range(len(hs)):
                for j in range(i + 1, len(hs)):
                    d = math.hypot(hs[i].x - hs[j].x, hs[i].y - hs[j].y)
                    if d > bd:
                        best, bd = [hs[i], hs[j]], d
            return best

        if len(tooling) >= 2:
            loc = far_pair(tooling)
        elif len(tooling) == 1 and len(mounts) >= 2:
            t = tooling[0]
            other = max((h for h in mounts if h is not t), key=lambda h: math.hypot(h.x - t.x, h.y - t.y))
            loc = [t, other]
        elif len(mounts) >= 2:
            loc = far_pair(mounts)
        else:
            loc = list(mounts)
        self.locating = loc
        self.screw_holes = [h for h in mounts if all(h is not l for l in loc)]
        if len(loc) < 2:
            self.note("CẢNH BÁO: bảng mạch không đủ 2 lỗ định vị/lỗ bắt vít — chỉ định vị bằng hốc "
                      "ôm biên bảng mạch; cần kiểm tra khả năng lặp lại vị trí.")

        # nhóm chân THT
        self.tht_pins: dict[str, list[Hole]] = {}
        used: set[int] = set()
        pth = [h for h in b.holes if h.plated and h.d > r["via_max_d"] and all(h is not m for m in mounts)]
        for c in b.components:
            if not c.is_tht:
                continue
            fp = SPoly(c.footprint_polygon(1.5)) if (c.length and c.width) else _circle(c.x, c.y, 8.0)
            pins = [h for h in pth if id(h) not in used and fp.contains(SPt(h.x, h.y))]
            for h in pins:
                used.add(id(h))
            if pins:
                self.tht_pins[c.ref] = pins
            else:
                self.note(f"Linh kiện THT {c.ref}: không tìm thấy lỗ chân trong vùng thân — "
                          "kiểm tra dữ liệu khoan/vị trí.")
        orphans = [h for h in pth if id(h) not in used]
        if orphans:
            self.tht_pins["(lỗ mạ khác)"] = orphans

    def all_tht_pins(self) -> list[Hole]:
        return [h for hs in self.tht_pins.values() for h in hs]

    # ------------------------------------------------------------ khối dựng chung
    def outline(self, w: float, h: float, r: float | None = None) -> SPoly:
        rr = self.r["outer_corner_radius"] if r is None else r
        return _rrect(self.sa, self.sa, self.sa + w, self.sa + h, rr)

    def seat_depth(self) -> float:
        if self.r.get("seat_depth") is not None:
            return float(self.r["seat_depth"])
        return round(self.tp + self.r["seat_extra"], 2)

    def seat_pocket(self) -> SPoly:
        g = self.board_poly.buffer(self.r["board_clearance"], join_style="mitre", mitre_limit=10)
        g = _corner_reliefs(_polys(g)[0], self.r["pocket_tool_d"] / 2)
        return self.T(g)

    def comp_pocket_items(self, side: str, base_depth: float, clr_xy: float | None = None,
                          include_tht_body: bool = False) -> list[dict]:
        r = self.r
        clr = r["comp_clearance_xy"] if clr_xy is None else clr_xy
        items = []
        for c in self.board.components_on(side):
            if c.is_tht and not include_tht_body and side == "top":
                continue
            L, W, H = self.comp_dims(c)
            g = _round_pocket_rect(c.x, c.y, L, W, c.rotation, clr, r["pocket_tool_d"] / 2)
            items.append({"geom": self.T(g), "depth": round(base_depth + H + r["comp_clearance_z"], 2),
                          "refs": [c.ref]})
        return items

    def tht_lead_items(self, base_depth: float) -> list[dict]:
        """Hốc tránh chân THT nhô dưới bảng mạch (đã hàn)."""
        r = self.r
        items = []
        for ref, pins in self.tht_pins.items():
            geoms = [_circle(h.x, h.y, h.d + 2 * r["tht_lead_margin"] + 0.6) for h in pins]
            g = _close(unary_union(geoms), 1.5)
            for p in _polys(g):
                items.append({"geom": self.T(p), "depth": round(base_depth + r["tht_lead_protrusion"]
                                                                  + r["comp_clearance_z"], 2),
                              "refs": [f"chân {ref}"]})
        return items

    def pocket_features(self, items: list[dict], outline: SPoly, thickness: float,
                        keepout=None, wave: bool = False) -> list[Feature]:
        """Gộp vách mỏng, cắt theo vùng cho phép, chuyển hốc quá sâu thành khoét thủng."""
        r = self.r
        items = _merge_close(items, r["min_wall"], self.notes)
        allowed = outline.buffer(-r["min_edge_wall"]) if r["min_edge_wall"] > 0 else outline
        if keepout is not None and not keepout.is_empty:
            allowed = allowed.difference(keepout)
        feats: list[Feature] = []
        edge_refs: list[str] = []
        thru_refs: list[str] = []
        for it in sorted(items, key=lambda d: d["depth"]):
            g = it["geom"]
            refs = ", ".join(it["refs"][:6]) + ("…" if len(it["refs"]) > 6 else "")
            if not allowed.buffer(1e-6).contains(g):
                g = g.intersection(allowed)
                edge_refs += it["refs"]
            depth = it["depth"]
            kind = "pocket"
            if depth > thickness - r["min_floor"] + 1e-9:
                if not r.get("allow_through_pocket", True):
                    depth = thickness - r["min_floor"]
                    self.note(f"CẢNH BÁO: hốc {refs} cần sâu {fmt(it['depth'])} mm nhưng bị giới hạn "
                              f"{fmt(depth)} mm (đáy ≥ {fmt(r['min_floor'])}).")
                else:
                    kind = "through_cut"
                    if wave:
                        self.note(f"CẢNH BÁO: linh kiện mặt dưới {refs} quá cao (cần sâu {fmt(it['depth'])} mm, "
                                  f"đáy còn < {fmt(r['min_floor'])} mm) → khoét thủng; linh kiện sẽ hở ra sóng "
                                  "hàn, cần nắp che (cap) titan/Durostone hoặc tăng chiều dày pallet.")
                    else:
                        thru_refs += it["refs"]
                    depth = thickness
            for p in _polys(g):
                for q in _no_holes(p):
                    feats.append(Feature(kind=kind, side="top", polygon=_coords(q),
                                         depth=round(depth, 2),
                                         note=("Tránh " if kind == "pocket" else "Khoét thủng tránh ") + refs))
        if thru_refs:
            self.note(f"{len(thru_refs)} linh kiện cần hốc sâu hơn (dày {fmt(thickness)} − đáy tối thiểu "
                      f"{fmt(r['min_floor'])}) → khoét thủng: {_short_refs(thru_refs, 12)}.")
        if edge_refs:
            self.note(f"{len(edge_refs)} hốc sát mép jig/vùng cấm → bị cắt bớt, cần kiểm tra lại: "
                      f"{_short_refs(edge_refs, 12)}.")
        return feats

    def finger_notch_features(self, depth: float, avoid=None) -> list[Feature]:
        """Hốc móc tay ở giữa 2 cạnh dài của bảng mạch để lấy PCB ra."""
        r = self.r
        if not r.get("finger_notch"):
            return []
        d = r["finger_notch_d"]
        feats = []
        if self.bw >= self.bh:
            pts = [(self.bx0 + self.bw / 2, self.by0), (self.bx0 + self.bw / 2, self.by0 + self.bh)]
        else:
            pts = [(self.bx0, self.by0 + self.bh / 2), (self.bx0 + self.bw, self.by0 + self.bh / 2)]
        for x, y in pts:
            g = self.T(_circle(x, y, d))
            if avoid is not None and g.intersects(avoid):
                continue
            feats.append(Feature(kind="pocket", side="top", polygon=_coords(g),
                                 depth=round(depth + r["finger_notch_extra_depth"], 2),
                                 note="Hốc móc tay lấy bảng mạch"))
        return feats

    def profile(self, outline: SPoly, thickness: float) -> Feature:
        return Feature(kind="profile", side="top", polygon=_coords(outline), depth=thickness,
                       note="Phay biên ngoài, chừa cầu giữ phôi")

    # ------------------------------------------------------------ chốt / bạc
    def _pin_dims(self, hole_d: float, embed_avail: float, tip_len: float) -> dict:
        r = self.r
        tip = math.floor((hole_d - r["pin_clearance"]) * 20 + 1e-6) / 20
        shank = round_up_std(tip, r["pin_shank_std"])
        embed = min(embed_avail, max(r["pin_max_embed"], 2 * shank))
        total = round_up_std(embed + tip_len, r["pin_length_std"])
        embed = min(embed_avail, total - tip_len)
        if embed + tip_len < total - 1e-6:   # chốt dài hơn: phần dư nhô thêm
            tip_len = total - embed
        return {"tip": tip, "shank": shank, "embed": round(embed, 2), "tip_len": round(tip_len, 2),
                "L": total}

    def add_locating_pins(self, part: JigPart, floor_depth: float, protrusion: float | None = None) -> list[SPoly]:
        """Lỗ chốt H7 tại lỗ định vị; trả về vùng chiếm chỗ để kiểm tra va chạm."""
        r = self.r
        if self.plate_only:
            self.note("Không yêu cầu tấm thép: jig chỉ gồm tấm chính, bảng mạch định vị bằng hốc ôm "
                      "(không chốt, kẹp, nam châm, vít).")
            return []
        prot = r["pin_protrusion"] if protrusion is None else protrusion
        occupied = []
        for h in self.locating:
            pd = self._pin_dims(h.d, part.thickness - floor_depth, self.tp + prot)
            x, y = self.tpt(h.x, h.y)
            part.features.append(Feature(
                kind="hole", side="top", x=x, y=y, d=pd["shank"], depth=part.thickness, tolerance="H7",
                note=f"Lỗ chốt định vị Ø{fmt(pd['shank'])} H7 (ép chốt, doa) — lỗ PCB Ø{fmt(h.d)}"))
            occupied.append(_circle(x, y, pd["shank"]))
            code = f"PIN-D{fmt(pd['tip'])}-L{fmt(pd['L'])}"
            spec = (f"Chốt bậc SUS304: đầu Ø{fmt(pd['tip'])} g6 dài {fmt(pd['tip_len'])} (vát đầu 0.3×45°), "
                    f"thân Ø{fmt(pd['shank'])} m6 dài {fmt(pd['embed'])}, tổng L{fmt(pd['L'])}")
            self._pin_item(code, f"Chốt định vị Ø{fmt(pd['tip'])}", "pin", spec, 1, pd["shank"], pd["L"])
        if self.locating:
            pos = (f"Đầu chốt nhô {fmt(prot)} mm trên mặt PCB." if prot >= 0
                   else f"Đầu chốt thấp hơn mặt trên PCB {fmt(-prot)} mm.")
            self.note(f"Định vị bằng {len(self.locating)} chốt tại lỗ PCB "
                      + ", ".join(f"({fmt(h.x)}, {fmt(h.y)}) Ø{fmt(h.d)}" for h in self.locating)
                      + f" (tọa độ bảng mạch). {pos}")
        return occupied

    def _pin_item(self, code: str, name: str, category: str, spec: str, qty: int,
                  dia: float, length: float) -> None:
        """Chốt/bạc: mua sẵn (purchased) hoặc tự tiện (JigPart make='lathe')."""
        if self.pins_make == "purchase":
            self.buy(code, name, category, spec, qty, material="SUS304")
            return
        for p in self.parts:
            if p.make == "lathe" and p.notes.startswith(code + ":"):
                p.qty += qty
                return
        bar = math.ceil(dia + 2)
        self.parts.append(JigPart(part_no="", name=name + " (tự tiện)", material="SUS304", thickness=float(bar),
                                  stock_x=float(bar), stock_y=float(length + 5), qty=qty, make="lathe",
                                  notes=f"{code}: {spec}. Phôi thanh tròn SUS304 Ø{bar} dài {fmt(length + 5)}."))

    def add_guide_posts(self, base: JigPart, top: JigPart, pts_base: list[tuple[float, float]],
                        dx: float, dy: float, stack_h: float) -> None:
        """Chốt dẫn hướng ép trên đế + bạc dẫn hướng ép trên tấm ép (cùng tâm)."""
        r = self.r
        gd, od = r["guide_post_d"], r["bushing_od"]
        embed = min(base.thickness, 2 * gd + 2)
        L = round_up_std(embed + stack_h + r["guide_engagement"], r["pin_length_std"] + [45, 50, 60, 70, 80])
        for (x, y) in pts_base:
            base.features.append(Feature(kind="hole", x=x, y=y, d=gd, depth=base.thickness, tolerance="H7",
                                         note=f"Lỗ ép chốt dẫn hướng Ø{fmt(gd)} H7"))
            top.features.append(Feature(kind="hole", x=round(x - dx, 4), y=round(y - dy, 4), d=od,
                                        depth=top.thickness, tolerance="H7",
                                        note=f"Lỗ ép bạc dẫn hướng Ø{fmt(od)} H7"))
        n = len(pts_base)
        self._pin_item(f"GPIN-D{fmt(gd)}-L{fmt(L)}", f"Chốt dẫn hướng Ø{fmt(gd)}", "pin",
                       f"Chốt trụ SUS304 Ø{fmt(gd)} h6/m6 dài {fmt(L)}, vát đầu 0.5×45°", n, gd, L)
        bl = top.thickness
        self._pin_item(f"BUSH-D{fmt(gd)}-OD{fmt(od)}-L{fmt(bl)}", f"Bạc dẫn hướng Ø{fmt(gd)}", "bushing",
                       f"Bạc SUS304 trong Ø{fmt(gd)} G7, ngoài Ø{fmt(od)} m6, dài {fmt(bl)}", n, od, bl)
        self.note(f"Tấm ép trên định vị bằng {n} chốt dẫn hướng Ø{fmt(gd)} + bạc Ø{fmt(od)}; "
                  "một chốt đặt lệch 5 mm để chống lắp ngược.")

    # ------------------------------------------------------------ chi tiết
    def new_part(self, name: str, material: str, thickness: float, w: float, h: float,
                 corner_r: float | None = None) -> tuple[JigPart, SPoly]:
        ol = self.outline(w, h, corner_r)
        part = JigPart(part_no=self.next_part_no(), name=name, material=material, thickness=float(thickness),
                       stock_x=round(w + 2 * self.sa, 2), stock_y=round(h + 2 * self.sa, 2), qty=1,
                       outline=_coords(ol), features=[], make="cnc")
        self.parts.append(part)
        self.part_offsets[part.part_no] = [round(self.ox - self.bx0, 4), round(self.oy - self.by0, 4)]
        return part, ol

    def add_engraving(self, part: JigPart, ol: SPoly) -> None:
        """Khắc mã chi tiết ở vùng trống mặt trên (ưu tiên góc dưới-trái), chữ cao ≥ 4.5 mm."""
        from shapely.prepared import prep
        from .engrave import ENGRAVE_MIN_HEIGHT, text_size
        r = self.r
        if not r.get("engrave", True) or any(f.kind == "engrave" for f in part.features):
            return
        h0 = max(float(r.get("engrave_height") or 0), ENGRAVE_MIN_HEIGHT)
        txt = part.part_no
        if text_size(txt, h0)[0] <= 0:
            return
        occ = []
        for f in part.features:
            if f.side != "top":
                continue
            if f.kind in ("hole", "counterbore"):
                occ.append(_circle(f.x, f.y, f.d))
            elif f.kind == "slot" and len(f.polygon) >= 2:
                occ.append(LineString(f.polygon).buffer(f.width / 2))
            elif len(f.polygon) >= 3:
                occ.append(SPoly(f.polygon))
        allowed = ol.buffer(-max(2.0, float(r.get("min_edge_wall") or 0)))
        if occ:
            allowed = allowed.difference(unary_union(occ).buffer(1.0))
        k = float(r.get("rail_keepout") or 0)
        if k > 0 and self.jig_type in ("wave_pallet", "reflow_carrier") and part is self.parts[0]:
            x0, y0, x1, y1 = ol.bounds   # vùng kẹp ray băng tải: không khắc
            band = ([box(x0, y0, x1, y0 + k), box(x0, y1 - k, x1, y1)] if r.get("conveyor_dir", "x") == "x"
                    else [box(x0, y0, x0 + k, y1), box(x1 - k, y0, x1, y1)])
            allowed = allowed.difference(unary_union(band).buffer(1.0))
        if allowed.is_empty:
            allowed = None
        pa = prep(allowed) if allowed is not None else None
        x0, y0, x1, y1 = ol.bounds
        best = None

        def scan(bw: float, bh: float):
            step = 1.0
            y = y0
            while y + bh <= y1:
                x = x0
                while x + bw <= x1:
                    if pa.contains(box(x - 0.5, y - 0.5, x + bw + 0.5, y + bh + 0.5)):
                        return x, y
                    x += step
                y += step
            return None

        if pa is not None:
            # thử cỡ chữ từ mặc định giảm dần tới 4.5 mm (không nhỏ hơn); ngang trước, dọc sau
            heights = [h0] + [v for v in (h0 - 0.5 * i for i in range(1, 20)) if v > ENGRAVE_MIN_HEIGHT]
            heights = sorted(set(heights + [ENGRAVE_MIN_HEIGHT]), reverse=True)
            for h in heights:
                tw, th = text_size(txt, h)
                for ang, bw, bh in ((0.0, tw, th), (90.0, th, tw)):
                    pos = scan(bw, bh)
                    if pos:
                        best = (pos[0], pos[1], h, ang, bw, bh)
                        break
                if best:
                    break
        if best is None:
            self.note(f"CẢNH BÁO: {part.part_no} không đủ chỗ trống để khắc mã chi tiết cao "
                      f"{fmt(ENGRAVE_MIN_HEIGHT)} mm (tối thiểu) — chọn vị trí khắc khi duyệt.")
            return
        x, y, h, ang, bw, bh = best
        x, y = round(x, 2), round(y, 2)
        depth = float(r.get("engrave_depth") or 0.3)
        part.features.append(Feature(kind="engrave", side="top", x=x, y=y, width=h, depth=depth, text=txt, d=ang,
                                     polygon=[(x, y), (x + bw, y), (x + bw, y + bh), (x, y + bh)],
                                     note=f"Khắc chữ 1 nét \"{txt}\" cao {fmt(h)} mm, sâu {fmt(depth)} mm"
                                          + (" (dọc)" if ang else "")))

    def finalize_part(self, part: JigPart, ol: SPoly) -> None:
        """Sắp xếp nguyên công, kiểm tra feature nằm trong biên, thêm profile."""
        self.add_engraving(part, ol)
        order = {"pocket": 0, "through_cut": 1, "hole": 2, "counterbore": 3, "slot": 4, "chamfer": 5,
                 "engrave": 6}
        part.features.sort(key=lambda f: (order.get(f.kind, 9), f.side != "top", f.depth))
        part.features.append(self.profile(ol, part.thickness))
        tol = ol.buffer(0.01)
        for f in part.features:
            if f.role == "rail" or (f.kind == "engrave" and not f.polygon):
                continue
            if f.kind in ("hole", "counterbore"):
                g = _circle(f.x, f.y, f.d)
            elif f.kind == "slot":
                g = LineString(f.polygon).buffer(f.width / 2)
            else:
                g = SPoly(f.polygon)
            if not tol.contains(g):
                self.note(f"LỖI HÌNH HỌC: {part.part_no} feature {f.kind} ({f.note}) vượt biên chi tiết.")
        # khoét thủng làm rời chi tiết?
        thru = [SPoly(f.polygon) for f in part.features if f.kind == "through_cut"]
        if thru:
            rest = _polys(ol.difference(unary_union(thru)))
            big = [p for p in rest if p.area > 4.0]
            if len(big) > 1:
                self.note(f"CẢNH BÁO: {part.part_no} sau khi khoét thủng bị tách thành {len(big)} mảnh — "
                          "cần thêm cầu nối.")

    def raw_plates(self) -> None:
        for p in self.parts:
            if p.make != "cnc":
                continue
            mc = material_code(p.material)
            self.buy(f"PL-{mc}-{fmt(p.thickness)}", f"Phôi tấm {p.material} dày {fmt(p.thickness)}",
                     "raw_plate", f"{fmt(p.stock_x)}x{fmt(p.stock_y)}x{fmt(p.thickness)}", p.qty,
                     unit="tấm", material=p.material)
        for p in self.parts:
            if p.make == "lathe":
                bar = int(p.stock_x)
                self.buy(f"BAR-SUS304-D{bar}", f"Thanh tròn SUS304 Ø{bar}", "other",
                         f"Ø{bar}, cắt đoạn {fmt(p.stock_y)} mm", round(p.stock_y * p.qty, 1),
                         unit="mm", material="SUS304")

    def check_materials(self) -> None:
        if self.db is None:
            return
        try:
            names = {row["name"] for row in self.db.q("SELECT name FROM materials")}
        except Exception:  # noqa: BLE001
            return
        for p in self.parts:
            if p.material not in names:
                self.note(f"Vật liệu '{p.material}' ({p.part_no}) chưa có trong danh mục vật liệu — "
                          "CAM sẽ dùng chế độ cắt mặc định.")

    def assembly_minutes(self) -> float:
        a = self.r["assembly_minutes_rules"]
        t = a["base"] + a["qc"]
        for p in self.parts:
            t += (a["per_cnc_part"] if p.make == "cnc" else a["per_lathe_part"]) * p.qty
        for it in self.purchased:
            if it.category in ("raw_plate",) or it.unit == "mm":
                continue
            t += a.get(it.category, a["other"]) * it.qty
        return round(t, 1)

    # ============================================================ các loại jig
    def build(self) -> JigDesign:
        getattr(self, f"_build_{self.jig_type}")()
        # đánh số chi tiết tiện sau chi tiết CNC
        for p in self.parts:
            if not p.part_no:
                p.part_no = self.next_part_no()
        self.raw_plates()
        self.check_materials()
        self.note("Giả định: bảng mạch đặt mặt trên hướng lên, linh kiện mặt dưới tựa vào jig "
                  "(hốc ở mặt trên jig, tọa độ X/Y giữ nguyên, không lật gương).")
        self.note("Giá trị khe hở/độ dày lấy theo kinh nghiệm phổ biến — người duyệt điều chỉnh nếu cần.")
        params = {k: v for k, v in self.r.items()}
        params.update({"quantity": self.quantity, "jig_type": self.jig_type,
                       "board_rotation_applied": self.rotation,
                       "board_offset": [round(self.ox - self.bx0, 3), round(self.oy - self.by0, 3)],
                       "part_board_offsets": self.part_offsets})
        return JigDesign(order_code=self.order_code, jig_type=self.jig_type, board_name=self.board.name,
                         board_w=round(self.bw, 3), board_h=round(self.bh, 3), parts=self.parts,
                         purchased=self.purchased, assembly_minutes=self.assembly_minutes(),
                         notes=self.notes, params=params)

    # ------------------------------------------------------------ carrier SMT
    def _build_smt_carrier(self) -> None:
        import datetime as _dt
        r, b = self.r, self.board
        T = float(r["thickness"])
        part, ol = self.new_part(r.get("jig_name") or "Carrier SMT", r["material"], T, self.pw, self.ph)
        x0, y0, x1, y1 = ol.bounds
        R = float(r["window_corner_r"])

        # --- ray mặt sau: bậc hạ ở mặt dưới, chừa ray dày rail_thickness
        rw, rt, ov = float(r["rail_width"]), float(r["rail_thickness"]), float(r["rail_overrun"])
        sides = (r.get("rail_sides") or "none").lower()
        rail_bands = None
        if sides in ("all", "x", "y") and rw > 0 and 0 < rt < T:
            outer = box(x0 - ov, y0 - ov, x1 + ov, y1 + ov)
            ex = -ov if sides == "x" else rw
            ey = -ov if sides == "y" else rw
            inner = _rrect(x0 + ex, y0 + ey, x1 - ex, y1 - ey, 2.0 if sides == "all" else 0.0)
            ring = outer.difference(inner)
            rail_bands = ring
            for p in _polys(ring):
                for q in _no_holes(p):
                    part.features.append(Feature(kind="pocket", side="bottom", polygon=_coords(q),
                                                 depth=round(T - rt, 2), role="rail",
                                                 note=f"Bậc ray mặt sau rộng {fmt(rw)}, ray dày {fmt(rt)}"))
            self.note(f"Ray mặt sau: rộng {fmt(rw)} mm, dày {fmt(rt)} mm "
                      f"({'4 cạnh' if sides == 'all' else '2 cạnh song song trục ' + sides.upper()}), "
                      f"phay bậc sâu {fmt(T - rt)} từ mặt dưới, chạy dao lố {fmt(ov)} mm.")

        # --- hốc hạ bảng mạch
        bp = self.board_poly
        clr = float(r["board_clearance"])
        seat_b = bp.buffer(clr, join_style="mitre", mitre_limit=10)
        if r.get("seat_slot_fill"):
            seat_b = _close(seat_b, float(r["seat_slot_fill"]) / 2)
        seat_b = max(_polys(seat_b), key=lambda p: p.area)
        seat_b = SPoly(seat_b.exterior)
        seat_b = _corner_reliefs(seat_b, r["pocket_tool_d"] / 2)
        seat = self.T(seat_b)
        seat_d = self.seat_depth()
        part.features.append(Feature(kind="pocket", polygon=_coords(seat), depth=seat_d, role="seat",
                                     tolerance=r.get("seat_tolerance", ""),
                                     note=f"Hốc hạ bảng mạch (khe {fmt(clr)}/cạnh, PCB {fmt(self.tp)})"))
        if rail_bands is not None and seat.intersects(rail_bands.buffer(1.0)):
            self.note("CẢNH BÁO: hốc hạ bảng mạch chạm vùng ray mặt sau (thành mỏng) — tăng kích thước jig.")

        # --- vật cản: linh kiện mặt dưới (+ chân THT nếu có)
        cl = float(r["bottom_comp_clearance"])
        obs = [SPoly(c.footprint_polygon(cl)) for c in b.components_on("bottom")]
        if r.get("tht_leads_present"):
            m = r["tht_lead_margin"]
            obs += [_circle(h.x, h.y, h.d + 2 * m) for h in self.all_tht_pins()]
        obst = unary_union(obs).buffer(0) if obs else SPoly()

        # --- khoét thủng vùng giữa + gân đỡ
        windows: list[SPoly] = []
        if r.get("open_through", True):
            ledge = float(r["through_ledge"])
            open_r = bp.buffer(-ledge, join_style="mitre")
            if not obst.is_empty:
                open_r = open_r.union(obst.buffer(R, quad_segs=_QS).intersection(bp.buffer(-0.3)))
            bx0, by0, bx1, by1 = bp.buffer(-ledge).bounds
            rib_w = float(r["rib_width"])
            srch = float(r.get("rib_search", 0) or 0)
            obst_r = obst.buffer(R, quad_segs=_QS) if not obst.is_empty else SPoly()
            if not r.get("rib_avoid_comps", True):
                obst_r = SPoly()

            def place(a0, a1, pitch, vertical):
                n = max(0, math.ceil((a1 - a0) / float(pitch) - 1e-6) - 1)
                pos = []
                for i in range(1, n + 1):
                    nom = a0 + (a1 - a0) * i / (n + 1)
                    best = (float("inf"), 0.0, nom)
                    k = 0.0
                    while k <= srch + 1e-9:
                        for c in ((nom + k, nom - k) if k else (nom,)):
                            strip = (box(c - rib_w / 2, by0 - 5, c + rib_w / 2, by1 + 5) if vertical
                                     else box(bx0 - 5, c - rib_w / 2, bx1 + 5, c + rib_w / 2))
                            cost = strip.intersection(obst_r).area if not obst_r.is_empty else 0.0
                            if cost < best[0] - 1e-6:
                                best = (cost, k, c)
                        k += 0.5
                    pos.append(best[2])
                return pos

            xs = place(bx0, bx1, r["rib_pitch_x"], True)
            ys = place(by0, by1, r["rib_pitch_y"], False)
            strips = [box(c - rib_w / 2, by0 - 50, c + rib_w / 2, by1 + 50) for c in xs]
            strips += [box(bx0 - 50, c - rib_w / 2, bx1 + 50, c + rib_w / 2) for c in ys]
            ribs = unary_union(strips) if strips else SPoly()
            if not ribs.is_empty and not obst_r.is_empty:
                cut_ribs = ribs.intersection(obst_r).intersection(open_r)
                if cut_ribs.area > 0.01:
                    self.note("Gân đỡ được khoét tránh linh kiện mặt dưới tại "
                              f"{len(_polys(cut_ribs))} vị trí.")
                ribs = ribs.difference(obst_r)
            g = open_r.difference(ribs) if not ribs.is_empty else open_r
            g = _open(g, R)
            islands = 0
            for p in _polys(g):
                if p.area < 4.0:
                    continue
                islands += len(p.interiors)
                windows.append(SPoly(p.exterior))
            if islands:
                self.note(f"{islands} mẩu gân bị cô lập (giữa các linh kiện) — đã khoét bỏ.")
            for w in windows:
                part.features.append(Feature(kind="through_cut", polygon=_coords(self.T(w)), depth=T,
                                             role="window", note="Khoét thủng dưới bảng mạch"))
            self.note(f"Khoét thủng vùng giữa: {len(windows)} cửa sổ, gờ đỡ mép PCB {fmt(ledge)} mm, "
                      f"gân {fmt(rib_w)} mm ({len(xs)} gân dọc, {len(ys)} gân ngang), bo góc R{fmt(R)}.")
        # linh kiện mặt dưới bị đè?
        win_u = unary_union(windows) if windows else SPoly()
        hit = [c.ref for c in b.components_on("bottom")
               if not win_u.buffer(0.01).contains(SPoly(c.footprint_polygon(0.0)))]
        if hit:
            self.note(f"CẢNH BÁO: {len(hit)} linh kiện mặt dưới chưa nằm trọn trong vùng khoét thủng: "
                      f"{', '.join(hit[:10])}{'…' if len(hit) > 10 else ''} — kiểm tra / khoét tay.")

        if r.get("locating_pins"):
            self.add_locating_pins(part, seat_d)

        # --- hốc móc tay chữ nhật giữa 2 cạnh dài
        if r.get("finger_notch"):
            L = float(r["finger_rect_len"])
            fin, fout = float(r["finger_in"]), float(r["finger_out"])
            fd = round(T - float(r["finger_floor"]), 2)
            sx0, sy0, sx1, sy1 = seat.bounds
            horiz = (sx1 - sx0) >= (sy1 - sy0)
            rail_on = sides == "all" or (sides == "x" and horiz) or (sides == "y" and not horiz)
            lim = (rw + 3.0) if rail_on else float(r["min_edge_wall"])
            if horiz:
                cx = (sx0 + sx1) / 2
                o1 = min(fout, sy0 - (y0 + lim))
                o2 = min(fout, (y1 - lim) - sy1)
                rects = [(cx - L / 2, sy0 - o1, cx + L / 2, sy0 + fin), (cx - L / 2, sy1 - fin, cx + L / 2, sy1 + o2)]
            else:
                cy = (sy0 + sy1) / 2
                o1 = min(fout, sx0 - (x0 + lim))
                o2 = min(fout, (x1 - lim) - sx1)
                rects = [(sx0 - o1, cy - L / 2, sx0 + fin, cy + L / 2), (sx1 - fin, cy - L / 2, sx1 + o2, cy + L / 2)]
            fmin = float(r.get("finger_min_out") or 0)
            if min(o1, o2) < fmin - 1e-6:
                self.note(f"CẢNH BÁO: hốc móc tay chỉ ra ngoài mép PCB {fmt(round(min(o1, o2), 1))} mm "
                          f"(< {fmt(fmin)} mm) — không đủ chỗ thò tay móc PCB, cần tăng lề jig hoặc thu hẹp ray.")
            for q in rects:
                if q[2] - q[0] < 6 or q[3] - q[1] < 6:
                    self.note("Lề jig không đủ chỗ làm hốc móc tay.")
                    continue
                g = _rrect(*q, float(r["finger_corner_r"]))
                part.features.append(Feature(kind="pocket", polygon=_coords(g), depth=fd, role="finger",
                                             note="Hốc móc tay lấy bảng mạch"))

        # --- tay cầm (tùy chọn)
        if r.get("handles"):
            hw, hh = r["handle_slot"]
            cy = (y0 + y1) / 2
            room = self.mx - (rw if sides in ("all", "y") else 0) - 2 * r["min_edge_wall"]
            if room >= hh:
                for cx in (x0 + self.mx / 2, x1 - self.mx / 2):
                    g = _rrect(cx - hh / 2, cy - hw / 2, cx + hh / 2, cy + hw / 2, hh / 2)
                    part.features.append(Feature(kind="through_cut", polygon=_coords(g), depth=T,
                                                 role="handle", note="Lỗ tay cầm"))
            else:
                self.note("Lề jig không đủ chỗ khoét lỗ tay cầm.")

        # --- khắc chữ mặt trên (font 1 nét, cao ≥ 4.5 mm)
        if r.get("engrave"):
            from .engrave import ENGRAVE_MIN_HEIGHT
            h = max(float(r["engrave_h"]), ENGRAVE_MIN_HEIGHT)
            ed = float(r.get("engrave_depth") or 0.3)
            gap_b = (seat.bounds[1] - y0)
            gap_t = (y1 - seat.bounds[3])
            band = min(rw if rw > 0 else 10.0, gap_b, gap_t)
            if band < h + 1.0:
                self.note(f"Lề trên/dưới jig ({fmt(round(band, 1))} mm) không đủ khắc chữ cao {fmt(h)} mm.")
            else:
                off = max(h / 2 + 1.0, band * 0.75)
                name = r.get("jig_name") or f"{b.name} SMT Carrier".strip()
                yt, yb = y1 - off, y0 + off
                part.features.append(_engrave_text(x0 + 14.0, yt, h, depth=ed, text=name, align="left",
                                                   role="engrave", note="Khắc tên jig"))
                if r.get("engrave_arrow"):
                    sgn = -1 if str(r.get("flow_dir", "+x")).startswith("-") else 1
                    ax0, alen, hl, sw, hw_ = x1 - 46.0, 28.3, 11.0, 2.4, 7.2
                    pts = [(0, -sw / 2), (alen - hl - 1.2, -sw / 2), (alen - hl - 2.4, -hw_ / 2), (alen, 0),
                           (alen - hl - 2.4, hw_ / 2), (alen - hl - 1.2, sw / 2), (0, sw / 2)]
                    if sgn < 0:
                        pts = [(alen - px, py) for px, py in pts]
                    part.features.append(Feature(kind="engrave", polygon=[(round(ax0 + px, 3), round(yt + py, 3))
                                                                          for px, py in pts],
                                                 depth=ed, role="arrow", note="Khắc mũi tên chiều chạy băng tải"))
                today = _dt.date.today().isoformat()
                code = (r.get("engrave_code") or "").strip()
                size = f"{fmt(r['jig_w'])}x{fmt(r['jig_h'])}x{fmt(T)}mm"
                part.features.append(_engrave_text(x0 + 9.0, yb, h, depth=ed, text=size,
                                                   align="left", role="engrave", note="Khắc kích thước jig"))
                part.features.append(_engrave_text((x0 + x1) / 2, yb, h, depth=ed, text="No: 001", align="center",
                                                   role="engrave_no",
                                                   note=f"Khắc số thứ tự 001 - {self.quantity:03d}"))
                part.features.append(_engrave_text(x1 - 9.0, yb, h, depth=ed,
                                                   text=f"{code}-{today}" if code else today, align="right",
                                                   role="engrave", note="Khắc mã khách + ngày thiết kế"))
        self.note(f"Carrier SMT {fmt(r['jig_w'])}×{fmt(r['jig_h'])}×{fmt(T)} {r['material']}: hốc hạ PCB sâu "
                  f"{fmt(seat_d)} (PCB {fmt(self.tp)} nhô {fmt(round(self.tp - seat_d, 2))}).")
        self.finalize_part(part, ol)

    # ------------------------------------------------------------ pallet hàn sóng
    def _rail_keepout(self, w: float, h: float) -> SPoly | None:
        r = self.r
        k = r.get("rail_keepout", 0) or 0
        if k <= 0:
            return None
        sa = self.sa
        if r.get("conveyor_dir", "x") == "x":
            g = unary_union([box(sa - 1, sa - 1, sa + w + 1, sa + k), box(sa - 1, sa + h - k, sa + w + 1, sa + h + 1)])
        else:
            g = unary_union([box(sa - 1, sa - 1, sa + k, sa + h + 1), box(sa + w - k, sa - 1, sa + w + 1, sa + h + 1)])
        if g.intersects(self.T(self.board_poly)):
            self.note("LỖI: lề không đủ — bảng mạch nằm trong vùng kẹp ray băng tải, tăng margin.")
        return g

    def _clips(self, part: JigPart, n: int, depth: float, occupied: list) -> None:
        """Kẹp xoay giữ PCB: lỗ taro M3 ngoài mép bảng mạch theo 2 cạnh dài."""
        r = self.r
        off = r["clip_offset"]
        xs = [self.bx0 + self.bw * f for f in ((0.25, 0.75) if n <= 4 else (0.2, 0.5, 0.8))]
        pts = []
        for x in xs:
            pts += [(x, self.by0 - off), (x, self.by0 + self.bh + off)]
        pts = pts[:n]
        top_comps = self.board.components_on("top")
        for (bx, by) in pts:
            x, y = self.tpt(bx, by)
            g = _circle(x, y, 6.0)
            if any(g.intersects(o) for o in occupied):
                self.note(f"Kẹp giữ tại ({fmt(x)}, {fmt(y)}) trùng hốc/lỗ khác — dời vị trí khi duyệt.")
            part.features.append(Feature(kind="hole", x=x, y=y, d=2.5, depth=round(min(depth, part.thickness - 1.5), 2),
                                         note="Khoan Ø2.5 taro M3 — bắt kẹp xoay giữ PCB"))
            edge_y = self.by0 if by < self.by0 else self.by0 + self.bh
            for c in top_comps:
                if abs(c.x - bx) < 6 and abs(c.y - edge_y) < 4:
                    self.note(f"Kẹp xoay tại x={fmt(bx)} (PCB) có thể chạm linh kiện {c.ref} sát mép.")
        self.buy("CLIP-ROT-M3", "Kẹp xoay giữ PCB", "clamp",
                 "Kẹp xoay thép không gỉ/Durostone chịu nhiệt, lỗ M3", len(pts))
        self.buy("SCR-M3x8", "Vít M3x8", "screw", "Vít lục giác chìm M3x8 SUS304", len(pts))
        self.buy("SPR-WAS-M3", "Long đen vênh M3", "spring", "Long đen vênh SUS304 M3", len(pts))

    def _build_wave_pallet(self) -> None:
        r, b = self.r, self.board
        T = float(r["thickness"])
        part, ol = self.new_part("Pallet hàn sóng", r["material"], T, self.pw, self.ph)
        rail = self._rail_keepout(self.pw, self.ph)
        seat_d = self.seat_depth()
        seat = self.seat_pocket()
        part.features.append(Feature(kind="pocket", polygon=_coords(seat), depth=seat_d,
                                     note=f"Hốc ôm bảng mạch (khe {fmt(r['board_clearance'])}/cạnh)"))

        # hốc che linh kiện SMD mặt dưới
        smd = [c for c in b.components_on("bottom") if not c.is_tht]
        items = self.comp_pocket_items("bottom", seat_d)
        for c in b.components_on("bottom"):
            if c.is_tht:
                self.note(f"Linh kiện THT {c.ref} nằm ở mặt dưới — không hỗ trợ tự động, cần thiết kế tay.")
        pocket_feats = self.pocket_features(items, ol, T, keepout=rail, wave=True)
        part.features += pocket_feats
        smd_cover = unary_union([SPoly(f.polygon) for f in pocket_feats]) if pocket_feats else SPoly()

        # cửa sổ hàn quanh chân THT
        pins = self.all_tht_pins()
        windows = []
        if pins:
            wm = r["window_margin"]
            g = unary_union([_circle(h.x, h.y, h.d + 2 * wm) for h in pins])
            g = _close(g, r["window_merge"] / 2)
            # hình chữ nhật bao từng cụm (cửa sổ dạng bo góc dễ gia công)
            clusters = []
            for p in _polys(g):
                x0, y0, x1, y1 = p.bounds
                clusters.append(_rrect(x0, y0, x1, y1, max(r["window_tool_d"] / 2, 1.5)))
            g = _close(unary_union(clusters), r["window_merge"] / 2)
            g = self.T(g)
            limit = self.T(self.board_poly.buffer(-r["window_ledge"], join_style="mitre"))
            if not limit.buffer(1e-6).contains(g):
                self.note(f"Cửa sổ hàn bị giới hạn trong mép bảng mạch (chừa gờ đỡ {fmt(r['window_ledge'])} mm).")
            g = g.intersection(limit)
            if not smd_cover.is_empty:
                cut = smd_cover.buffer(r["window_smd_wall"], quad_segs=_QS)
                if g.intersects(cut):
                    self.note("Cửa sổ hàn bị thu hẹp để giữ vách ≥ "
                              f"{fmt(r['window_smd_wall'])} mm với hốc che SMD mặt dưới.")
                g = g.difference(cut)
            g = _open(g, r["window_tool_d"] / 2)
            windows = [q for p in _polys(g) for q in _no_holes(p)]
            win_u = unary_union(windows) if windows else SPoly()
            for h in pins:
                x, y = self.tpt(h.x, h.y)
                if not win_u.contains(_circle(x, y, h.d + 1.0)):
                    ref = next((k for k, v in self.tht_pins.items() if any(h is q for q in v)), "?")
                    self.note(f"CẢNH BÁO: chân THT {ref} tại ({fmt(h.x)}, {fmt(h.y)}) không nằm trọn trong cửa sổ "
                              "hàn — sẽ không ăn thiếc, cần xử lý tay.")
            chamfer = min(r["window_chamfer"], T - seat_d - 1.0)
            for w in windows:
                part.features.append(Feature(kind="through_cut", polygon=_coords(w), depth=T,
                                             note="Cửa sổ hàn sóng quanh chân THT"))
                if chamfer > 0.2:
                    part.features.append(Feature(kind="chamfer", side="bottom", polygon=_coords(w),
                                                 depth=round(chamfer, 2),
                                                 note=f"Vát {fmt(r['chamfer_angle'])}° mặt dưới cửa sổ hàn"))
            self.note(f"Cửa sổ hàn: rộng thêm {fmt(r['window_margin'])} mm quanh chân THT, vát "
                      f"{fmt(r['chamfer_angle'])}°×{fmt(chamfer)} mm ở mặt dưới (lật phôi gia công).")
            # SMD mặt dưới gần chân THT
            dist = r["smd_tht_warn_dist"]
            pin_geoms = [(h, _circle(h.x, h.y, h.d)) for h in pins]
            for c in smd:
                fp = SPoly(c.footprint_polygon(0.0))
                dmin = min(fp.distance(pg) for _, pg in pin_geoms)
                if dmin < dist:
                    self.note(f"CẢNH BÁO: SMD mặt dưới {c.ref} cách chân THT {fmt(round(dmin, 2))} mm (< {fmt(dist)} mm) "
                              "→ nguy cơ bóng thiếc/thiếu thiếc, vách pallet mỏng.")
        else:
            self.note("Không tìm thấy chân THT — pallet không có cửa sổ hàn, kiểm tra lại yêu cầu.")

        occupied = [SPoly(f.polygon) for f in part.features if f.kind in ("through_cut",)]
        occupied += self.add_locating_pins(part, seat_d)
        part.features += self.finger_notch_features(seat_d, avoid=unary_union(occupied) if occupied else None)
        occupied += [SPoly(f.polygon) for f in pocket_feats]
        if not self.plate_only and r.get("holddown") == "clip" and r.get("clip_count", 0) > 0:
            self._clips(part, int(r["clip_count"]), 6.0, occupied)

        # tay cầm: rãnh thủng ở đầu/đuôi pallet
        if r.get("handles"):
            hw, hh = r["handle_slot"]
            along_x = r.get("conveyor_dir", "x") == "x"
            m = self.mx if along_x else self.my
            room = m - 2 * r["min_edge_wall"]
            if room >= hh:
                if along_x:   # tay cầm ở đầu/đuôi pallet (2 cạnh vuông góc chiều chạy)
                    cy = self.sa + self.ph / 2
                    rects = [(cx - hh / 2, cy - hw / 2, cx + hh / 2, cy + hw / 2)
                             for cx in (self.sa + self.mx / 2, self.sa + self.pw - self.mx / 2)]
                else:
                    cx = self.sa + self.pw / 2
                    rects = [(cx - hw / 2, cy - hh / 2, cx + hw / 2, cy + hh / 2)
                             for cy in (self.sa + self.my / 2, self.sa + self.ph - self.my / 2)]
                for x0, y0, x1, y1 in rects:
                    g = _rrect(x0, y0, x1, y1, hh / 2)
                    part.features.append(Feature(kind="through_cut", polygon=_coords(g), depth=T,
                                                 note="Lỗ tay cầm"))
            else:
                self.note("Lề đầu pallet không đủ chỗ khoét lỗ tay cầm.")
        sides = "2 cạnh song song trục X" if r.get("conveyor_dir", "x") == "x" else "2 cạnh song song trục Y"
        self.note(f"Vùng kẹp ray băng tải: {sides}, rộng {fmt(r['rail_keepout'])} mm, không khoét. "
                  f"Bề rộng pallet {fmt(self.ph if r.get('conveyor_dir','x')=='x' else self.pw)} mm "
                  "phải nằm trong dải chỉnh ray của máy hàn sóng.")
        self.finalize_part(part, ol)

    # ------------------------------------------------------------ carrier reflow
    def _build_reflow_carrier(self) -> None:
        r = self.r
        T = float(r["thickness"])
        part, ol = self.new_part("Carrier reflow", r["material"], T, self.pw, self.ph)
        rail = self._rail_keepout(self.pw, self.ph)
        seat_d = self.seat_depth()
        seat = self.seat_pocket()
        part.features.append(Feature(kind="pocket", polygon=_coords(seat), depth=seat_d,
                                     note=f"Hốc ôm bảng mạch (khe {fmt(r['board_clearance'])}/cạnh)"))
        items = self.comp_pocket_items("bottom", seat_d, include_tht_body=True)
        if r.get("tht_leads_present"):
            items += self.tht_lead_items(seat_d)
        pf = self.pocket_features(items, ol, T, keepout=rail)
        part.features += pf
        occupied = [SPoly(f.polygon) for f in pf]
        occupied += self.add_locating_pins(part, seat_d)
        part.features += self.finger_notch_features(seat_d, avoid=unary_union(occupied) if occupied else None)
        occupied += [SPoly(f.polygon) for f in part.features if f.kind == "pocket" and "móc tay" in f.note]

        # giữ PCB
        if self.plate_only:
            pass
        elif r.get("holddown") == "magnet":
            md, mh = r["magnet_d"], r["magnet_h"]
            off = 7.0
            corners = [(self.bx0 - off, self.by0 + self.bh * 0.25), (self.bx0 - off, self.by0 + self.bh * 0.75),
                       (self.bx0 + self.bw + off, self.by0 + self.bh * 0.25),
                       (self.bx0 + self.bw + off, self.by0 + self.bh * 0.75)][: int(r["magnet_count"])]
            for bx, by in corners:
                x, y = self.tpt(bx, by)
                part.features.append(Feature(kind="hole", x=x, y=y, d=md + 0.1, depth=round(mh + 0.1, 2),
                                             note=f"Lỗ tịt gắn nam châm Ø{fmt(md)}×{fmt(mh)} (keo chịu nhiệt)"))
                occupied.append(_circle(x, y, md + 2))
            n = len(corners)
            self.buy(f"MAG-SMCO-D{fmt(md)}x{fmt(mh)}", "Nam châm SmCo chịu nhiệt", "magnet",
                     f"SmCo Ø{fmt(md)}×{fmt(mh)}, chịu ≥300°C (NdFeB mất từ ở nhiệt độ reflow)", n)
            self.buy("CLIP-MAG-FINGER", "Ngón kẹp từ tính giữ PCB", "clamp",
                     "Thanh thép SUS430 mỏng 0.3mm, đầu ép mép PCB", n)
            self.buy("GLUE-HT", "Keo epoxy chịu nhiệt", "other", "Chịu ≥280°C, tuýp nhỏ", 1, unit="tuýp")
        elif r.get("clip_count", 0) > 0:
            self._clips(part, int(r["clip_count"]), min(4.0, T - 1.0), occupied)

        # lỗ thoát nhiệt dạng lưới ở vùng trống
        if r.get("heat_holes"):
            hd, pitch, wall = r["heat_hole_d"], r["heat_hole_pitch"], r["heat_hole_wall"]
            free = self.T(self.board_poly.buffer(-3.0))
            if occupied:
                free = free.difference(unary_union(occupied).buffer(wall))
            thru = [SPoly(f.polygon) for f in part.features if f.kind == "through_cut"]
            if thru:
                free = free.difference(unary_union(thru).buffer(wall))
            x0, y0, x1, y1 = free.bounds if not free.is_empty else (0, 0, 0, 0)
            cnt = 0
            y = y0 + hd / 2
            while y < y1 and cnt < 400:
                x = x0 + hd / 2
                while x < x1:
                    if free.contains(_circle(x, y, hd)):
                        part.features.append(Feature(kind="hole", x=round(x, 3), y=round(y, 3), d=hd, depth=T,
                                                     note="Lỗ thoát nhiệt"))
                        cnt += 1
                    x += pitch
                y += pitch
            self.note(f"Lỗ thoát nhiệt Ø{fmt(hd)} bước {fmt(pitch)} mm: {cnt} lỗ ở vùng trống dưới bảng mạch.")
        self.note("Carrier reflow: dùng Durostone chịu nhiệt; kiểm tra độ cong vênh sau 10 chu kỳ nhiệt.")
        self.finalize_part(part, ol)

    # ------------------------------------------------------------ đỡ in kem
    def _build_print_support(self) -> None:
        r, b = self.r, self.board
        bottom = b.components_on("bottom")
        maxH = max((self.comp_dims(c)[2] for c in bottom), default=0.0)
        need = maxH + r["comp_clearance_z"] + r["base_thickness"]
        T = r.get("thickness")
        if r.get("support_height"):
            T = float(r["support_height"])
            if T < need:
                self.note(f"CẢNH BÁO: chiều cao đỡ yêu cầu {fmt(T)} mm < cần {fmt(need)} mm → hốc sâu nhất sẽ "
                          "khoét thủng.")
        elif not T:
            T = round_up_std(need, r["thickness_std"])
        T = float(T)
        r["thickness"] = T
        part, ol = self.new_part("Khối đỡ in kem", r["material"], T, self.pw, self.ph)
        self.note(f"Khối đỡ dày {fmt(T)} mm = linh kiện mặt dưới cao nhất {fmt(maxH)} + khe "
                  f"{fmt(r['comp_clearance_z'])} + đế ≥ {fmt(r['base_thickness'])}, làm tròn theo dày tấm chuẩn. "
                  f"Vật liệu thay thế: {r.get('alt_material', 'POM')}.")
        self.note(f"Mặt trên phẳng đỡ trực tiếp mặt dưới PCB (không hốc ôm). Hẹp hơn bảng mạch "
                  f"{fmt(r['support_inset_y'])} mm mỗi cạnh Y để chừa ray/kẹp của máy in. "
                  "Mặt trên cần phay phẳng, độ phẳng ≤ 0.05 mm.")
        items = self.comp_pocket_items("bottom", 0.0, include_tht_body=True)
        if r.get("tht_leads_present"):
            items += self.tht_lead_items(0.0)
        pf = self.pocket_features(items, ol, T)
        part.features += pf
        occupied = [SPoly(f.polygon) for f in pf]
        prot = max(0.3, self.tp - r["pin_protrusion_under_top"]) - self.tp
        occ_pins = self.add_locating_pins(part, 0.0, protrusion=prot)
        for g in occ_pins:
            if any(g.buffer(0.5).intersects(o) for o in occupied):
                self.note("CẢNH BÁO: lỗ chốt định vị chạm hốc tránh linh kiện — kiểm tra lại.")
        self.note(f"Đầu chốt định vị thấp hơn mặt trên PCB {fmt(r['pin_protrusion_under_top'])} mm để không chạm "
                  "stencil.")
        occupied += occ_pins
        if r.get("vacuum_holes"):
            vd, pitch = r["vacuum_hole_d"], r["vacuum_pitch"]
            free = ol.buffer(-5.0)
            if occupied:
                free = free.difference(unary_union(occupied).buffer(2.0))
            x0, y0, x1, y1 = free.bounds if not free.is_empty else (0, 0, 0, 0)
            cnt = 0
            y = y0 + pitch / 2
            while y < y1:
                x = x0 + pitch / 2
                while x < x1:
                    if free.contains(_circle(x, y, vd)):
                        part.features.append(Feature(kind="hole", x=round(x, 3), y=round(y, 3), d=vd, depth=T,
                                                     note="Lỗ hút chân không"))
                        cnt += 1
                    x += pitch
                y += pitch
            self.note(f"Lỗ chân không Ø{fmt(vd)}: {cnt} lỗ; mặt dưới cần buồng chân không/đầu nối theo máy in.")
        self.buy("SCR-M4x12", "Vít M4x12", "screw", "Vít lục giác chìm M4x12 — bắt khối đỡ vào bàn máy in", 2)
        self.finalize_part(part, ol)

    # ------------------------------------------------------------ tấm ép trên
    def _top_plate(self, base: JigPart, name: str, material: str, thickness: float,
                   x0: float, x1: float, extra_cuts: list[SPoly] | None = None,
                   extra_holes: list[Feature] | None = None) -> tuple[JigPart, SPoly, float, float]:
        """Tấm ép trên trong dải X [x0, x1] của hệ đế, phủ hết chiều Y của đế.

        Hệ tọa độ tấm = hệ đế dịch đi (dx, dy) để biên tấm bắt đầu tại stock_allowance.
        """
        r = self.r
        w, h = x1 - x0, self.ph
        dx, dy = x0 - self.sa, 0.0
        part, ol = self.new_part(name, material, thickness, w, h)
        self.part_offsets[part.part_no] = [round(self.ox - self.bx0 - dx, 4), round(self.oy - self.by0 - dy, 4)]
        clr = r["top_window_clearance"]
        geoms = []
        for c in self.board.components_on("top"):
            L, W, H = self.comp_dims(c)
            g = _round_pocket_rect(c.x, c.y, L, W, c.rotation, clr, r["pocket_tool_d"] / 2)
            geoms.append(self.T(g, -dx, -dy))
        cuts = [unary_union(geoms)] if geoms else []
        cuts += [affinity.translate(g, -dx, -dy) for g in (extra_cuts or [])]
        if cuts:
            g = _close(unary_union(cuts), r["top_window_merge"] / 2)
            allowed = ol.buffer(-r["min_edge_wall"])
            if not allowed.buffer(1e-6).contains(g):
                self.note(f"{part.part_no}: cửa sổ tấm ép bị cắt bớt do sát mép.")
                g = g.intersection(allowed)
            for p in _polys(g):
                for q in _no_holes(p):
                    part.features.append(Feature(kind="through_cut", polygon=_coords(q), depth=thickness,
                                                 note="Cửa sổ tránh linh kiện mặt trên"))
        for f in extra_holes or []:
            f.x, f.y = round(f.x - dx, 4), round(f.y - dy, 4)
            part.features.append(f)
        for h in self.locating:   # đầu chốt định vị nhô qua PCB → lỗ thoát trên tấm ép
            x, y = self.tpt(h.x, h.y, -dx, -dy)
            part.features.append(Feature(kind="hole", x=x, y=y, d=round(h.d + 1.5, 2), depth=thickness,
                                         note="Lỗ thoát đầu chốt định vị"))
        self.note(f"{part.part_no} ({name}): cửa sổ thủng tránh linh kiện mặt trên, khe {fmt(clr)} mm; "
                  "mặt ép phẳng tựa lên vùng trống của PCB.")
        return part, ol, dx, dy

    def _guide_points(self, x0: float, x1: float) -> list[tuple[float, float]]:
        y0, y1 = self.sa, self.sa + self.ph
        e = max(8.0, self.r["bushing_od"] / 2 + self.r["min_edge_wall"] + 1)
        return [(round(x0 + e, 3), round(y0 + e, 3)), (round(x1 - e, 3), round(y1 - e - 5.0, 3))]

    # ------------------------------------------------------------ router
    def _build_router_fixture(self) -> None:
        r = self.r
        T = float(r["thickness"])
        part, ol = self.new_part("Đế gá router", r["material"], T, self.pw, self.ph)
        rd = r["router_tool_d"]
        sw = rd + r["slot_extra"]
        # đường tâm dao router: biên PCB offset ra ngoài 1/2 dao
        path = self.board_poly.buffer(rd / 2, join_style="round", quad_segs=_QS)
        ring = [self.tpt(x, y) for x, y in orient(_polys(path)[0], 1.0).exterior.coords]
        part.features.append(Feature(kind="slot", polygon=[(round(x, 4), round(y, 4)) for x, y in ring],
                                     width=round(sw, 3), depth=float(r["slot_depth"]),
                                     note=f"Rãnh thoát dao router D{fmt(rd)} (rộng {fmt(sw)}, khép kín)"))
        slot_geom = LineString(ring).buffer(sw / 2)
        self.note(f"Rãnh router dọc toàn bộ biên bảng mạch: rộng {fmt(sw)} = dao D{fmt(rd)} + {fmt(r['slot_extra'])}, "
                  f"sâu {fmt(r['slot_depth'])} mm. Giả định cắt toàn biên; nếu chỉ cắt tab thì vẫn dùng được.")
        self.note("Đế phẳng đỡ cả panel (không hốc ôm) — panel/bảng định vị bằng chốt tại lỗ PCB.")
        items = self.comp_pocket_items("bottom", 0.0, include_tht_body=True)
        if r.get("tht_leads_present"):
            items += self.tht_lead_items(0.0)
        pf = self.pocket_features(items, ol, T)
        for f in pf:
            if SPoly(f.polygon).intersects(slot_geom):
                self.note(f"CẢNH BÁO: hốc '{f.note}' giao rãnh router — linh kiện sát/nhô mép bảng, kiểm tra.")
        part.features += pf
        self.add_locating_pins(part, 0.0)

        # tấm ép trên
        if r.get("top_plate"):
            tpm = r["top_plate_margin_x"]
            x0 = max(self.sa, self.ox - tpm)
            x1 = min(self.sa + self.pw, self.ox + self.bw + tpm)
            # cửa sổ chạy dao: dải quanh biên PCB, chừa cầu nối ở 4 góc khung bao
            aw = rd + r["route_access_extra"]
            band = self.board_poly.buffer(rd / 2 + aw / 2).difference(self.board_poly.buffer(rd / 2 - aw / 2))
            bw = r["bridge_w"]
            bx0, by0, bx1, by1 = self.board_poly.bounds
            corners = unary_union([box(cx - bw, cy - bw, cx + bw, cy + bw)
                                   for cx in (bx0, bx1) for cy in (by0, by1)])
            band = self.T(band.difference(corners))
            top, tol, dx, dy = self._top_plate(part, "Tấm ép trên (router)", r["top_plate_material"],
                                               float(r["top_plate_thickness"]), x0, x1, extra_cuts=[band])
            self.note(f"Tấm ép trên có cửa sổ chạy dao rộng {fmt(aw)} mm dọc biên PCB, cầu nối {fmt(2*bw)} mm ở "
                      "4 góc — vị trí cầu không được trùng tab cần cắt (kiểm tra khi duyệt).")
            pts = self._guide_points(x0, x1)
            self.add_guide_posts(part, top, pts, dx, dy, self.tp + top.thickness)
            n = int(r.get("toggle_clamps", 0))
            if n:
                cy = self.sa + self.ph / 2
                xs = [(self.sa + x0) / 2, (x1 + self.sa + self.pw) / 2][:n]
                for x in xs:
                    for yy in (cy - 10, cy + 10):
                        part.features.append(Feature(kind="hole", x=round(x, 3), y=round(yy, 3), d=3.3,
                                                     depth=round(min(10.0, T - 2.0), 2),
                                                     note="Khoan Ø3.3 taro M4 — bắt kẹp nhanh"))
                self.buy("TGC-201B", "Kẹp nhanh ngang (toggle clamp)", "clamp",
                         "Kẹp nhanh ngang lực kẹp ~90 kg, đế bắt 2 vít M4", n)
                self.buy("SCR-M4x10", "Vít M4x10", "screw", "Vít lục giác chìm M4x10 SUS304", 2 * n)
            self.finalize_part(top, tol)
        self.note("Đế router cần bắt chặt lên bàn máy router (lỗ/kẹp theo máy cụ thể — bổ sung khi duyệt).")
        self.finalize_part(part, ol)

    # ------------------------------------------------------------ lắp ráp
    def _build_assembly_jig(self) -> None:
        r = self.r
        T = float(r["thickness"])
        part, ol = self.new_part("Đế jig lắp ráp", r["material"], T, self.pw, self.ph)
        seat_d = self.seat_depth()
        seat = self.seat_pocket()
        part.features.append(Feature(kind="pocket", polygon=_coords(seat), depth=seat_d,
                                     note=f"Hốc định vị bảng mạch (khe {fmt(r['board_clearance'])}/cạnh)"))
        items = self.comp_pocket_items("bottom", seat_d, include_tht_body=True)
        if r.get("tht_leads_present"):
            items += self.tht_lead_items(seat_d)
        pf = self.pocket_features(items, ol, T)
        part.features += pf
        occupied = [SPoly(f.polygon) for f in pf]
        occupied += self.add_locating_pins(part, seat_d)
        # lỗ thông + khoét bậc đai ốc/đầu vít tại lỗ bắt vít PCB
        driver_holes = []
        for h in self.screw_holes:
            size, cb_d, nut_h = next((s, c, n) for lim, s, c, n in NUT_TABLE if h.d <= lim)
            x, y = self.tpt(h.x, h.y)
            g = _circle(x, y, cb_d)
            if any(g.intersects(o) for o in occupied):
                self.note(f"Khoét bậc đai ốc tại lỗ ({fmt(h.x)}, {fmt(h.y)}) giao hốc khác — kiểm tra.")
            part.features.append(Feature(kind="hole", x=x, y=y, d=round(h.d + r["screw_clearance_add"], 2), depth=T,
                                         note=f"Lỗ thông cho thân vít {size}"))
            part.features.append(Feature(kind="counterbore", x=x, y=y, d=cb_d,
                                         depth=round(seat_d + nut_h + r["nut_cbore_extra_h"], 2),
                                         note=f"Khoét bậc Ø{fmt(cb_d)} chứa đai ốc/đầu vít {size} (sâu tính từ mặt trên)"))
            driver_holes.append(Feature(kind="hole", x=x, y=y, d=r["driver_hole_d"], depth=0.0,
                                        note="Lỗ thông tua vít"))
        if self.screw_holes:
            self.note(f"{len(self.screw_holes)} lỗ bắt vít PCB: jig có lỗ thông + khoét bậc chứa đai ốc/đầu vít.")
        part.features += self.finger_notch_features(seat_d, avoid=unary_union(occupied) if occupied else None)
        if r.get("rubber_feet"):
            self.buy("FOOT-RB-20", "Chân đế cao su", "other", "Chân cao su dán Ø20×5", int(r["rubber_feet"]))
        if r.get("top_plate"):
            x0, x1 = self.sa, self.sa + self.pw
            th = float(r["top_plate_thickness"])
            for f in driver_holes:
                f.depth = th
            top, tol, dx, dy = self._top_plate(part, "Tấm ép trên (lắp ráp)", r["top_plate_material"], th,
                                               x0, x1, extra_holes=driver_holes)
            pts = self._guide_points(x0, x1)
            self.add_guide_posts(part, top, pts, dx, dy, self.tp - seat_d + th)
            self.buy("HDL-U-M4", "Tay nắm chữ U", "handle", "Tay nắm nhôm chữ U, bắt M4", 2)
            self.buy("SCR-M4x16", "Vít M4x16", "screw", "Vít lục giác chìm M4x16 SUS304", 4)
            self.finalize_part(top, tol)
        self.note(f"Jig lắp ráp: vật liệu {r['material']} (thay thế {r.get('alt_material', 'Bakelite')}), "
                  "chốt định vị SUS304 ép lỗ H7.")
        self.finalize_part(part, ol)


def generate_design(board: BoardData, jig_type: str, order_code: str, quantity: int = 1,
                    db=None, params: dict | None = None) -> JigDesign:
    """Sinh thiết kế jig sơ bộ (chờ duyệt) cho bảng mạch.

    board      : dữ liệu bảng mạch (tọa độ hệ bảng mạch, xem models.py)
    jig_type   : khóa trong models.JIG_TYPES
    order_code : mã đơn — part_no = "<order_code>-01", "-02", ...
    quantity   : số bộ jig (lưu ở design.params['quantity']; JigPart.qty là số lượng / 1 bộ)
    db         : Database (tùy chọn) — đọc setting 'pins_make' và danh mục vật liệu
    params     : ghi đè tham số trong rules.py (VD {"thickness": 10, "comp_clearance_xy": 1.0})
    """
    from .dfm import apply_to_design
    design = _Builder(board, jig_type, order_code, quantity, db, params).build()
    apply_to_design(design, db, params)   # kiểm tra quy tắc thiết kế → design.params['dfm'] + ghi chú
    return design
