"""Xuất bản vẽ DXF chi tiết jig theo quy ước xưởng.

Quy ước (theo bản vẽ mẫu KTD002117):
- Hình chi tiết vẽ ĐÚNG KÍCH THƯỚC THẬT (1:1, mm). Chỉ khung tên A3, chữ, mũi tên kích thước
  được phóng theo hệ số `s` để khi in A3 vẫn đọc rõ.
- Tên layer = thông số gia công: F<sâu> hốc mặt trên, B<sâu> hốc mặt dưới, THR phay thủng,
  "cnc khac chu" khắc chữ (font 1 nét, polyline hở), "phoi day <T>" biên jig, "98" đường tâm, DIM kích thước.
- Màu (bảng màu AutoCAD, KHÔNG dùng màu 2):
    biên jig 1 · hạ bảng mạch 7 · phay thủng 6 · đường tâm 8 · ray mặt sau 32 · tay cầm 5 ·
    hạ bậc khác 3, 4 rồi 9, 30, 140, 150, 170, 210 … · kích thước 5 · khắc chữ 11.
- Bên trái hình: bảng thông số độ sâu (mỗi dòng ghi trên đúng layer, có đường dẫn tới hình).
"""
from __future__ import annotations

import datetime as _dt
import math
from pathlib import Path
from typing import Optional

from ..models import Feature, JigDesign, JigPart
from .rules import fmt

__all__ = ["export_part_drawing", "COLOR_FIXED", "COLOR_POOL", "to_bulges"]

COLOR_FIXED = {"outline": 1, "seat": 7, "through": 6, "center": 8, "rail": 32, "handle": 5,
               "dim": 5, "engrave": 11, "frame": 7}
COLOR_POOL = [3, 4, 9, 30, 140, 150, 170, 210, 40, 230, 190, 110]   # không có 2 (quá sáng) và 6 (thủng)

LY_CENTER, LY_DIM, LY_FRAME, LY_ENGRAVE, LY_THR, LY_HANDLE = "98", "DIM", "khung bv", "cnc khac chu", "THR", "TAY CAM"
DIMSTYLE = "SMTJIG"

TECH_NOTES = ("Yêu cầu kỹ thuật:\n"
              "1. Sai lệch kích thước cho phép đối với các kích thước không ghi là ±0.05 mm.\n"
              "2. Tất cả các mép vát không ghi chú mặc định vát C0.1\n"
              "3. Thành phẩm phải không có vết xước, ba via và các khuyết tật khác.")

# Bố cục theo khổ giấy (đơn vị mm trên giấy in, model = giấy × s).
# Cỡ chữ chọn để IN RA vẫn đọc rõ: kích thước ≥3 mm, bảng độ sâu ≥4.5 mm, khung tên ≥2.2 mm.
PAPERS = {
    "A4": dict(W=297.0, H=210.0, m=5.0, cx=150.0, cy=124.0, fit_w=205.0, fit_h=130.0,
               dim_txt=3.2, dim_asz=2.5, dim_gap=0.8, lbl_h=4.8, lbl_gap=8.5, lbl_x=4.0,
               d_w=16.0, d_h=16.0, d_seat=6.0, d_rail=7.0, sec_x=27.0, sec_dim=10.0, serial_y=11.0,
               tb_w=130.0, tb_cols=[0, 22.0, 62.0, 84.0, 108.0, 130.0], tb_rows=[0, 6.5, 13.0, 19.5, 26.0, 34.0],
               tb_lbl=2.0, tb_val=2.6, tb_co=3.4, note_h=2.4, red_h=3.6, ticks=(4, 3)),
    "A3": dict(W=420.0, H=297.0, m=7.0, cx=222.0, cy=170.0, fit_w=200.0, fit_h=170.0,
               dim_txt=4.5, dim_asz=3.5, dim_gap=1.2, lbl_h=8.5, lbl_gap=16.5, lbl_x=33.0,
               d_w=26.0, d_h=26.0, d_seat=9.0, d_rail=11.0, sec_x=48.0, sec_dim=20.0, serial_y=14.0,
               tb_w=167.6, tb_cols=[0, 27.5, 81.4, 108.1, 141.7, 167.6], tb_rows=[0, 9.2, 16.7, 27.6, 36.8, 48.9],
               tb_lbl=2.6, tb_val=3.4, tb_co=4.2, note_h=3.4, red_h=5.0, ticks=(4, 3)),
}


# ================================================================ hình học
def _circle3(a, b, c):
    ax, ay = a
    bx, by = b
    cx, cy = c
    d = 2 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by))
    if abs(d) < 1e-12:
        return None
    ux = ((ax * ax + ay * ay) * (by - cy) + (bx * bx + by * by) * (cy - ay) + (cx * cx + cy * cy) * (ay - by)) / d
    uy = ((ax * ax + ay * ay) * (cx - bx) + (bx * bx + by * by) * (ax - cx) + (cx * cx + cy * cy) * (bx - ax)) / d
    return ux, uy, math.hypot(ax - ux, ay - uy)


def _sweep(pts, cx, cy) -> float:
    tot = 0.0
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        a0 = math.atan2(y0 - cy, x0 - cx)
        a1 = math.atan2(y1 - cy, x1 - cx)
        da = (a1 - a0 + math.pi) % (2 * math.pi) - math.pi
        tot += da
    return tot


def _fits(pts, tol):
    if len(pts) < 3:
        return None
    c = _circle3(pts[0], pts[len(pts) // 2], pts[-1])
    if c is None:
        return None
    cx, cy, r = c
    if r > 500 or r < 0.05:
        return None
    if any(abs(math.hypot(x - cx, y - cy) - r) > tol for x, y in pts):
        return None
    # mỗi đoạn ≤ 30°, cùng chiều quay
    sgn = 0
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        a0 = math.atan2(y0 - cy, x0 - cx)
        a1 = math.atan2(y1 - cy, x1 - cx)
        da = (a1 - a0 + math.pi) % (2 * math.pi) - math.pi
        if abs(da) > math.radians(30) or abs(da) < 1e-9:
            return None
        s = 1 if da > 0 else -1
        if sgn and s != sgn:
            return None
        sgn = s
    sw = _sweep(pts, cx, cy)
    if abs(sw) >= 2 * math.pi - 1e-6:
        return None
    return sw


def to_bulges(poly, tol: float = 0.01) -> list[tuple[float, float, float]]:
    """Đa giác (cung đã chia đoạn) → đỉnh LWPOLYLINE (x, y, bulge) với cung tròn thật."""
    pts = [tuple(p) for p in poly]
    if len(pts) > 1 and pts[0] == pts[-1]:
        pts = pts[:-1]
    n = len(pts)
    if n < 4:
        return [(x, y, 0.0) for x, y in pts]
    # bắt đầu ở đầu cạnh dài nhất (thường là cạnh thẳng) để cung không bị cắt đôi
    k = max(range(n), key=lambda i: math.dist(pts[i], pts[(i + 1) % n]))
    pts = pts[k:] + pts[:k]
    ring = pts + [pts[0]]
    out: list[tuple[float, float, float]] = []
    i = 0
    while i < n:
        best_j, best_sw = None, 0.0
        j = i + 2
        while j <= n:
            sw = _fits(ring[i:j + 1], tol)
            if sw is None:
                break
            best_j, best_sw = j, sw
            j += 1
        if best_j is not None:
            out.append((ring[i][0], ring[i][1], math.tan(best_sw / 4)))
            i = best_j
        else:
            out.append((ring[i][0], ring[i][1], 0.0))
            i += 1
    return [(round(x, 4), round(y, 4), round(b, 6)) for x, y, b in out]


def dfmt(d: float) -> str:
    """Độ sâu trong tên layer: luôn ≥1 chữ số thập phân (3 → 3.0, 0.9 → 0.9, 1.47 → 1.47)."""
    t = f"{float(d):.2f}".rstrip("0")
    return t + "0" if t.endswith(".") else t


def _bounds(pts):
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return min(xs), min(ys), max(xs), max(ys)


# ================================================================ xuất
class _Drawing:
    def __init__(self, part: JigPart, design: Optional[JigDesign], info: dict):
        import ezdxf
        self.part, self.design, self.info = part, design, info
        self.doc = ezdxf.new("R2010", setup=True)
        self.doc.header["$INSUNITS"] = 4
        self.doc.header["$MEASUREMENT"] = 1
        if "VN" not in self.doc.styles:
            self.doc.styles.new("VN", dxfattribs={"font": "arial.ttf"})
        self.msp = self.doc.modelspace()
        x0, y0, x1, y1 = _bounds(part.outline)
        self.jb = (x0, y0, x1, y1)
        w, h = x1 - x0, y1 - y0
        paper = str(info.get("paper") or "A4").upper()
        self.paper = paper if paper in PAPERS else "A4"
        P = self.P = PAPERS[self.paper]
        # hệ số phóng khung: hình vừa vùng vẽ; làm tròn lên 0.05 cho dễ ghi "tỉ lệ in"
        self.s = max(1.0, math.ceil(max(w / P["fit_w"], h / P["fit_h"]) * 20 - 1e-9) / 20)
        s = self.s
        jcx, jcy = (x0 + x1) / 2, (y0 + y1) / 2
        self.fx0, self.fy0 = jcx - P["cx"] * s, jcy - P["cy"] * s      # gốc khung giấy trong model
        self.pool = list(COLOR_POOL)
        self.labels: list[tuple[str, str, tuple[float, float]]] = []   # (layer, nhãn, điểm chỉ tới)
        self._setup_dimstyle()

    # ------------------------------------------------------------ tiện ích
    def u(self, x, y):
        """Tọa độ trên giấy (mm) → model."""
        return self.fx0 + x * self.s, self.fy0 + y * self.s

    def layer(self, name: str, color: int) -> str:
        if name not in self.doc.layers:
            self.doc.layers.add(name, color=color)
        return name

    def pool_color(self) -> int:
        return self.pool.pop(0) if self.pool else 9

    def poly(self, pts, layer: str, close: bool = True, **kw):
        v = to_bulges(pts) if close else [(x, y, 0.0) for x, y in pts]
        pl = self.msp.add_lwpolyline(v, format="xyb", close=close, dxfattribs={"layer": layer, **kw})
        return pl

    def mtext(self, s: str, x: float, y: float, h: float, layer: str, attach: int = 7, **kw):
        """attach: 1 trên-trái, 4 giữa-trái, 5 giữa, 6 giữa-phải, 7 dưới-trái …"""
        mt = self.msp.add_mtext(s, dxfattribs={"layer": layer, "char_height": h, "style": "VN",
                                               "attachment_point": attach, **kw})
        mt.dxf.insert = (x, y)
        return mt

    def _setup_dimstyle(self):
        s, P = self.s, self.P
        ds = self.doc.dimstyles.new(DIMSTYLE) if DIMSTYLE not in self.doc.dimstyles else self.doc.dimstyles.get(DIMSTYLE)
        ds.dxf.dimtxt = round(P["dim_txt"] * s, 3)
        ds.dxf.dimasz = round(P["dim_asz"] * s, 3)
        ds.dxf.dimgap = round(P["dim_gap"] * s, 3)
        ds.dxf.dimexo = round(1.0 * s, 3)
        ds.dxf.dimexe = round(1.5 * s, 3)
        ds.dxf.dimdec = 2
        ds.dxf.dimzin = 8                 # bỏ số 0 thừa: 196.40 → 196.4
        ds.dxf.dimtad = 1
        ds.dxf.dimtih = 0
        ds.dxf.dimtoh = 0
        ds.dxf.dimtxsty = "VN"
        ds.dxf.dimclrd = 256
        ds.dxf.dimclre = 256
        ds.dxf.dimclrt = 256
        ds.dxf.dimscale = 1.0

    def dim_lin(self, p1, p2, base, angle=0, text="<>"):
        d = self.msp.add_linear_dim(base=base, p1=p1, p2=p2, angle=angle, text=text, dimstyle=DIMSTYLE,
                                    dxfattribs={"layer": LY_DIM})
        d.render()

    def leader(self, pts):
        try:
            self.msp.add_leader(pts, dimstyle=DIMSTYLE, dxfattribs={"layer": LY_DIM})
        except Exception:  # noqa: BLE001 — bản ezdxf cũ: vẽ đường thẳng
            self.msp.add_lwpolyline(pts, dxfattribs={"layer": LY_DIM})

    # ------------------------------------------------------------ nội dung
    def build(self):
        p = self.part
        T = p.thickness
        self.layer(LY_CENTER, COLOR_FIXED["center"])
        self.layer(LY_DIM, COLOR_FIXED["dim"])
        self.layer(LY_FRAME, COLOR_FIXED["frame"])
        lo = self.layer(f"phoi day {fmt(T)}", COLOR_FIXED["outline"])
        self.poly(p.outline, lo)
        self._features()
        self._centerlines()
        self._dims()
        self._section()
        self._depth_table()
        self._frame()
        return self.doc

    def _feat_layer(self, f: Feature) -> tuple[str, str]:
        """(layer, nhãn bảng độ sâu)."""
        T = self.part.thickness
        thr = (f.kind in ("through_cut",) or (f.kind in ("hole", "pocket") and f.depth >= T - 1e-6))
        if f.role == "handle":
            return self.layer(LY_HANDLE, COLOR_FIXED["handle"]), "TAY CAM (THR)"
        if thr:
            return self.layer(LY_THR, COLOR_FIXED["through"]), "THR"
        if f.kind == "engrave":
            return self.layer(LY_ENGRAVE, COLOR_FIXED["engrave"]), LY_ENGRAVE
        if f.kind == "chamfer":
            name = f"VAT{dfmt(f.depth)}"
            return (name if name in self.doc.layers else self.layer(name, self.pool_color())), \
                f"VAT C{fmt(f.depth)} mặt dưới"
        pre = "B" if f.side == "bottom" else "F"
        name = f"{pre}{dfmt(f.depth)}"
        label = name + (f.tolerance if f.role == "seat" and f.tolerance else "")
        if f.role == "seat":
            if name not in self.doc.layers:
                self.layer(name, COLOR_FIXED["seat"])
            return name, label
        if f.role == "rail":
            if name not in self.doc.layers:
                self.layer(name, COLOR_FIXED["rail"])
            return name, label
        if name not in self.doc.layers:
            self.layer(name, self.pool_color())
        return name, label

    def _add_label(self, layer: str, label: str, geom):
        """geom: điểm (x, y) hoặc danh sách điểm đa giác — leader chỉ tới điểm gần nhãn nhất."""
        pts = [tuple(geom)] if isinstance(geom, tuple) and len(geom) == 2 and not isinstance(geom[0], tuple) \
            else [tuple(q) for q in geom]
        for i, (L, lab, old) in enumerate(self.labels):
            if L == layer:
                old.extend(pts)
                return
        self.labels.append((layer, label, pts))

    def _features(self):
        from shapely.geometry import Polygon as SP
        from shapely.ops import unary_union
        p = self.part
        feats = [f for f in p.features if f.kind != "profile"]
        # thứ tự tạo layer: hạ PCB, ray trước để giữ màu cố định; các hốc khác theo độ sâu giảm dần
        feats.sort(key=lambda f: (f.role not in ("seat", "rail"), f.kind == "engrave", -f.depth))
        rails = [f for f in feats if f.role == "rail"]
        if rails:
            ly, lab = self._feat_layer(rails[0])
            u = unary_union([SP(f.polygon).buffer(0) for f in rails])
            for g in getattr(u, "geoms", [u]):
                for ring in [g.exterior, *g.interiors]:
                    self.poly(list(ring.coords), ly)
                self._add_label(ly, lab, [tuple(q) for q in g.exterior.coords])
        for f in feats:
            if f.role == "rail":
                continue
            ly, lab = self._feat_layer(f)
            if f.kind == "engrave":
                if f.text:                       # font 1 nét: polyline hở = đường chạy dao khắc
                    from .engrave import text_strokes
                    for st in text_strokes(f.text, f.x, f.y, f.width or 5.0, f.d):
                        self.msp.add_lwpolyline(st, close=False, dxfattribs={"layer": ly})
                    self._add_label(ly, lab, (f.x, f.y + (f.width or 5.0) / 2))
                elif f.polygon:
                    self.msp.add_lwpolyline(f.polygon, close=True, dxfattribs={"layer": ly})
                continue
            if f.kind in ("hole", "counterbore"):
                self.msp.add_circle((f.x, f.y), f.d / 2, dxfattribs={"layer": ly})
                self._add_label(ly, lab, (f.x + f.d / 2, f.y))
                if f.tolerance and f.kind == "hole":
                    self.mtext(f"Ø{fmt(f.d)}{f.tolerance}", f.x + f.d / 2 + 1.0 * self.s, f.y + 1.0 * self.s,
                               2.5 * self.s, LY_DIM)
                continue
            if f.kind == "slot":
                from shapely.geometry import LineString
                g = LineString(f.polygon).buffer(f.width / 2, quad_segs=8)
                self.poly(list(g.exterior.coords), ly)
                self._add_label(ly, lab, [tuple(q) for q in g.exterior.coords])
                continue
            if f.kind == "chamfer":
                g = SP(f.polygon).buffer(f.depth, quad_segs=8)
                self.poly(list(g.exterior.coords), ly)
                self._add_label(ly, lab, [tuple(q) for q in g.exterior.coords])
                continue
            if f.polygon:
                self.poly(f.polygon, ly)
                self._add_label(ly, lab, list(f.polygon))
        # số thứ tự khắc: ghi chú dải số
        qty = int(self.info.get("quantity") or 1)
        for f in feats:
            if f.role == "engrave_no" and qty > 1:
                s, P = self.s, self.P
                a = (f.x + 2 * s, f.y - 1.5 * s)
                b = (f.x + 12 * s, self.jb[1] - P["serial_y"] * s)
                self.leader([a, b, (b[0] + 3 * s, b[1])])
                self.mtext(f"001 - {qty:03d}", b[0] + 4 * s, b[1], P["dim_txt"] * s, LY_DIM, attach=4)

    def _centerlines(self):
        x0, y0, x1, y1 = self.jb
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        self.msp.add_line((cx, y0), (cx, y1), dxfattribs={"layer": LY_CENTER})
        self.msp.add_line((x0, cy), (x1, cy), dxfattribs={"layer": LY_CENTER})

    def _dims(self):
        s, P = self.s, self.P
        x0, y0, x1, y1 = self.jb
        self.dim_lin((x0, y0), (x1, y0), (x0, y0 - P["d_w"] * s))
        self.dim_lin((x1, y0), (x1, y1), (x1 + P["d_h"] * s, y0), angle=90)
        seat = next((f for f in self.part.features if f.role == "seat" and f.polygon), None)
        if seat:
            a0, b0, a1, b1 = _bounds(seat.polygon)
            tol = seat.tolerance.replace("±", "%%P") if seat.tolerance else ""
            par = self.design.params if self.design else {}
            c = float(par.get("board_clearance", 0) or 0)
            tw = th = "<>"
            if self.design and self.design.board_w:      # kích thước hốc = PCB + 2×khe (bỏ phần khoét góc)
                tw, th = fmt(round(self.design.board_w + 2 * c, 2)), fmt(round(self.design.board_h + 2 * c, 2))
            self.dim_lin((a0, b0), (a1, b0), (a0, y0 - P["d_seat"] * s), text=tw + tol)
            self.dim_lin((a1, b0), (a1, b1), (x1 + P["d_seat"] * s, b0), angle=90, text=th + tol)
        rails = [f for f in self.part.features if f.role == "rail"]
        if rails:
            rw = float((self.design.params if self.design else {}).get("rail_width", 0) or 0)
            if rw > 0:
                sides = str((self.design.params if self.design else {}).get("rail_sides", "all"))
                if sides in ("all", "x"):
                    self.dim_lin((x1, y1), (x1, y1 - rw), (x1 + P["d_seat"] * s, y1), angle=90)
                if sides in ("all", "y"):
                    self.dim_lin((x1 - rw, y1), (x1, y1), (x1, y1 + P["d_rail"] * s))

    def _section(self):
        """Mặt cắt dọc trục Y qua tâm (bên phải hình): độ dày jig + bậc ray."""
        s, P = self.s, self.P
        x0, y0, x1, y1 = self.jb
        T = self.part.thickness
        par = self.design.params if self.design else {}
        rails = [f for f in self.part.features if f.role == "rail"]
        sides = str(par.get("rail_sides", "all"))
        rw = float(par.get("rail_width", 0) or 0) if rails and sides in ("all", "x") else 0.0
        rt = float(par.get("rail_thickness", T) or T) if rw else T
        sx = x1 + P["sec_x"] * s                       # mặt trên của mặt cắt
        pts = [(sx, y1), (sx, y0), (sx - rt, y0)]
        if rw:
            pts += [(sx - rt, y0 + rw), (sx - T, y0 + rw), (sx - T, y1 - rw), (sx - rt, y1 - rw)]
        else:
            pts += [(sx - T, y0), (sx - T, y1)]
        pts += [(sx - rt, y1)]
        lo = f"phoi day {fmt(T)}"
        self.msp.add_lwpolyline(pts, close=True, dxfattribs={"layer": lo})
        cy = (y0 + y1) / 2
        self.dim_lin((sx - T, cy), (sx, cy), (sx - T, cy + P["sec_dim"] * s))
        if rw:
            self.dim_lin((sx - rt, y0), (sx, y0), (sx - rt, y0 - 0.6 * P["sec_dim"] * s))
        self.mtext("MẶT CẮT A-A", sx - T / 2, y0 - P["d_w"] * s, P["dim_txt"] * s, LY_FRAME, attach=2)

    def _depth_table(self):
        s, P = self.s, self.P
        h = P["lbl_h"] * s
        lx = self.fx0 + (P["m"] + P["lbl_x"]) * s
        ty = self.jb[3] - 4 * s
        order = {"F": 0, "B": 1}
        rows = sorted(self.labels, key=lambda t: (
            0 if t[0][:1] in order and t[0][1:2].isdigit() and t[0][0] == "F" else
            1 if t[0][:1] == "B" and t[0][1:2].isdigit() else
            2 if t[0] == LY_THR else 3 if t[0] == LY_HANDLE else 4 if t[0] == LY_ENGRAVE else 5,
            -float(t[0][1:]) if t[0][1:].replace(".", "", 1).isdigit() else 0))
        for i, (ly, lab, pts) in enumerate(rows):
            y = ty - i * P["lbl_gap"] * s
            self.mtext(lab, lx, y, h, ly, attach=7)
            tw = 0.62 * h * len(lab)
            a = (lx + tw + 2 * s, y + h / 2)
            # điểm đích: điểm trên hình gần nhãn nhất, ưu tiên điểm phía bên trái hình
            pt = min(pts, key=lambda q: math.dist(q, a) + 0.5 * abs(q[1] - a[1]))
            self.leader([pt, a])

    def _frame(self):
        s = self.s
        u = self.u
        ly = LY_FRAME
        P = self.P
        W, H, m = P["W"], P["H"], P["m"]
        self.msp.add_lwpolyline([u(0, 0), u(W, 0), u(W, H), u(0, H)], close=True, dxfattribs={"layer": ly})
        self.msp.add_lwpolyline([u(m, m), u(W - m, m), u(W - m, H - m), u(m, H - m)], close=True,
                                dxfattribs={"layer": ly})
        nx, ny = P["ticks"]
        for k in range(1, nx):
            x = m + (W - 2 * m) * k / nx
            self.msp.add_line(u(x, 0), u(x, m), dxfattribs={"layer": ly})
            self.msp.add_line(u(x, H - m), u(x, H), dxfattribs={"layer": ly})
        for k in range(1, ny):
            y = m + (H - 2 * m) * k / ny
            self.msp.add_line(u(0, y), u(m, y), dxfattribs={"layer": ly})
            self.msp.add_line(u(W - m, y), u(W, y), dxfattribs={"layer": ly})
        # khung tên ở góc dưới phải
        info = self.info
        bx1, by0 = W - m, m
        bx0 = bx1 - P["tb_w"]
        cols = [bx0 + c for c in P["tb_cols"]]
        rows = [by0 + r for r in P["tb_rows"]]

        def L(xa, ya, xb, yb):
            self.msp.add_line(u(xa, ya), u(xb, yb), dxfattribs={"layer": ly})

        L(bx0, rows[5], bx1, rows[5])
        L(bx0, by0, bx0, rows[5])
        for y in rows[1:5]:
            L(bx0, y, bx1, y) if y != rows[1] else (L(bx0, y, cols[2], y), L(cols[4], y, bx1, y))
        L(cols[1], by0, cols[1], rows[4])
        L(cols[2], by0, cols[2], rows[4])
        L(cols[3], by0, cols[3], rows[4])
        L(cols[4], by0, cols[4], rows[2])
        th, tv = P["tb_lbl"] * s, P["tb_val"] * s

        def cell(t, c0, c1, r0, r1, hh=th, color=None):
            if not t:
                return
            wmax = (cols[c1] - cols[c0] - 2) * s
            longest = max(len(x) for x in t.split("\n"))
            hh = min(hh, wmax / max(1, 0.62 * longest))          # chữ dài → thu nhỏ cho vừa ô
            kw = {"color": color} if color else {}
            mt = self.mtext(t, *u((cols[c0] + cols[c1]) / 2, (rows[r0] + rows[r1]) / 2), hh, ly, attach=5, **kw)
            mt.dxf.width = (cols[c1] - cols[c0] - 2) * s

        cell(info.get("company", ""), 0, 5, 4, 5, P["tb_co"] * s)
        cell("VẬT LIỆU", 0, 1, 3, 4)
        cell(info.get("material", self.part.material), 1, 2, 3, 4, tv)
        cell("MÃ BẢN VẼ", 2, 3, 3, 4)
        cell(info.get("drawing_code", self.part.part_no), 3, 5, 3, 4, tv)
        cell("XỬ LÝ BM", 0, 1, 2, 3)
        cell(info.get("surface", ""), 1, 2, 2, 3, tv)
        cell("MÃ DỰ ÁN", 2, 3, 2, 3)
        cell(info.get("project", ""), 3, 5, 2, 3, tv)
        cell("SỐ LƯỢNG", 0, 1, 1, 2)
        cell(f"{info.get('quantity', 1)} pcs", 1, 2, 1, 2, tv)
        cell("NGÀY", 0, 1, 0, 1)
        cell(info.get("date", _dt.date.today().isoformat()), 1, 2, 0, 1, tv)
        cell("THIẾT KẾ", 2, 3, 0, 2)
        cell(info.get("designer", ""), 3, 4, 0, 2, tv)
        cell(f"{self.paper} 1:{fmt(self.s)}", 4, 5, 1, 2)
        # ký hiệu chiếu góc thứ nhất
        k = (rows[1] - rows[0]) / 9.2
        cx, cy = (cols[4] + cols[5]) / 2 - 5 * k, (rows[0] + rows[1]) / 2
        self.msp.add_circle(u(cx, cy), 2.2 * k * s, dxfattribs={"layer": ly})
        self.msp.add_circle(u(cx, cy), 1.2 * k * s, dxfattribs={"layer": ly})
        self.msp.add_lwpolyline([u(cx + 6 * k, cy - 2.2 * k), u(cx + 13 * k, cy - 3.5 * k),
                                 u(cx + 13 * k, cy + 3.5 * k), u(cx + 6 * k, cy + 2.2 * k)], close=True,
                                dxfattribs={"layer": ly})
        # yêu cầu kỹ thuật + ghi chú đỏ (góc dưới trái, ngang khung tên)
        top = rows[5] - 1.0
        tn = self.mtext(info.get("tech_notes") or TECH_NOTES, *u(m + 3, top), P["note_h"] * s, ly, attach=1)
        tn.dxf.width = (bx0 - m - 6) * s
        if info.get("drawing_note"):
            self.mtext(info["drawing_note"], *u(m + 3, rows[5] + 1.5), P["red_h"] * s, ly, attach=7, color=1)


def export_part_drawing(part: JigPart, path: Path, design: Optional[JigDesign] = None,
                        info: Optional[dict] = None) -> Path:
    """Ghi bản vẽ DXF 1 chi tiết (hình 1:1 + khung A4/A3 phóng theo hệ số s; info['paper'] = 'A4'|'A3').

    In: chọn khổ giấy đúng khổ khung, Plot scale = 1:s (ghi trong khung tên), hoặc "Fit to paper"
    với Plot area = Extents/Window theo khung ngoài.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    info = dict(info or {})
    if design is not None:
        info.setdefault("quantity", design.params.get("quantity", 1))
        info.setdefault("project", design.order_code)
        info.setdefault("drawing_note", design.params.get("drawing_note", ""))
    info.setdefault("drawing_code", part.part_no)
    doc = _Drawing(part, design, info).build()
    doc.saveas(str(path))
    return path
