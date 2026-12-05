"""Khung bản vẽ + khung tên theo mẫu công ty (file DXF người dùng cung cấp).

Mẫu gốc: `resources/templates/khung_ban_ve_mau.dxf` (có thể thay bằng file khác qua cài đặt
`drawing_template_path`). Trong mẫu:
- PHẦN CỐ ĐỊNH: tên công ty, nhãn song ngữ, ký hiệu phép chiếu, khối "Yêu cầu kỹ thuật" → giữ nguyên.
- Ô THAY ĐỔI theo dự án: nhận biết bằng chữ giữ chỗ (placeholder) trong mẫu, xem `FIELD_PLACEHOLDERS`.

Khung (viền ngoài, viền trong, vạch chia vùng) được vẽ lại theo khổ giấy chọn (A4…A0, nằm ngang).
Khối khung tên giữ đúng kích thước mẫu, đặt sát góc dưới-phải viền trong. Bản vẽ chi tiết lớn
hơn khổ giấy → phóng cả khung theo tỷ lệ 1:k (chi tiết luôn vẽ 1:1 trong model space).
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

TEMPLATE_PATH = Path(__file__).resolve().parents[1] / "resources" / "templates" / "khung_ban_ve_mau.dxf"

PAPER_SIZES: dict[str, tuple[float, float]] = {   # mm, khổ ngang
    "A4": (297.0, 210.0), "A3": (420.0, 297.0), "A2": (594.0, 420.0),
    "A1": (841.0, 594.0), "A0": (1189.0, 841.0),
}
BORDER = 10.0           # lề viền trong (mm)
SCALES = [1, 2, 5, 10, 20]

# khóa ô → chữ giữ chỗ trong mẫu (so khớp không dấu, không phân biệt hoa thường)
FIELD_PLACEHOLDERS: dict[str, str] = {
    "material": "vat lieu",
    "surface": "phuong phap xu ly",
    "qty": "so luong",
    "date": "ngay thang",
    "drawing_code": "ma ban ve",
    "project": "ma hang muc",
    "designer": "nguyen vuong",
}
FIELD_LABELS = {
    "material": "Vật liệu", "surface": "Xử lý bề mặt", "qty": "Số lượng", "date": "Ngày",
    "drawing_code": "Mã bản vẽ", "project": "Mã hạng mục", "designer": "Người thiết kế",
}

# Gợi ý xử lý bề mặt theo vật liệu (khóa không dấu, so khớp "chứa")
DEFAULT_SURFACE: list[tuple[str, str]] = [
    ("nhom", "Anode"), ("al", "Anode"),
    ("sus", "Không"), ("thep", "Nhuộm đen"),
    ("durostone", "Không"), ("fr4", "Không"), ("bakelite", "Không"), ("pom", "Không"),
]


def _ascii(s: str) -> str:
    s = s.replace("Đ", "D").replace("đ", "d")
    s = unicodedata.normalize("NFD", s)
    return "".join(c for c in s if unicodedata.category(c) != "Mn").lower()


def _decode(raw: str) -> str:
    """Bỏ mã định dạng MTEXT và giải \\U+XXXX → chuỗi thường."""
    s = re.sub(r"\\U\+([0-9A-Fa-f]{4})", lambda m: chr(int(m.group(1), 16)), raw)
    s = re.sub(r"\\[fFHWTQACp][^;]*;", "", s)
    s = s.replace("\\P", "\n").replace("{", "").replace("}", "")
    return re.sub(r"[ \t]+", " ", s).strip()


def suggest_surface(material: str, db=None) -> str:
    """Xử lý bề mặt mặc định theo vật liệu. Cài đặt `surface_treatment_map` dạng
    'Nhôm=Anode đen;POM=Không' ghi đè bảng mặc định."""
    rules = list(DEFAULT_SURFACE)
    if db is not None:
        try:
            custom = db.get_setting("surface_treatment_map", "") or ""
            extra = [tuple(x.split("=", 1)) for x in custom.split(";") if "=" in x]
            rules = [(_ascii(k).strip(), v.strip()) for k, v in extra] + rules
        except Exception:  # noqa: BLE001
            pass
    m = _ascii(material)
    for key, val in rules:
        if key and (key in m.replace(" ", "") or key in m.split()):
            return val
    return "Không"


# ================================================================ mẫu
@dataclass
class TBText:
    key: str | None          # None = chữ cố định
    text: str                # chuỗi raw MTEXT (cố định) hoặc giá trị đã điền
    x: float                 # điểm chèn (hệ khung tên: gốc = góc dưới-phải, x âm)
    y: float
    height: float
    attach: int
    width: float
    cell: tuple[float, float, float, float] | None = None   # (x0,y0,x1,y1) ô chứa


@dataclass
class TitleBlockTemplate:
    """Hình học khung tên (gốc tọa độ = góc dưới-phải viền trong của mẫu)."""
    lines: list[tuple[tuple[float, float], tuple[float, float]]] = field(default_factory=list)
    polylines: list[list[tuple[float, float]]] = field(default_factory=list)
    circles: list[tuple[float, float, float]] = field(default_factory=list)
    texts: list[TBText] = field(default_factory=list)
    width: float = 0.0
    height: float = 0.0
    notes: TBText | None = None     # khối "Yêu cầu kỹ thuật"
    notes_h: float = 0.0
    source: str = ""


_CACHE: dict[str, TitleBlockTemplate] = {}


def template_path(db=None) -> Path:
    if db is not None:
        try:
            p = (db.get_setting("drawing_template_path", "") or "").strip()
            if p and Path(p).exists():
                return Path(p)
        except Exception:  # noqa: BLE001
            pass
    return TEMPLATE_PATH


def _pl_points(e) -> list[tuple[float, float]]:
    pts = [(float(x), float(y)) for x, y in e.get_points("xy")]
    if e.closed and pts and pts[0] != pts[-1]:
        pts.append(pts[0])
    return pts


def load_template(path: Path | None = None) -> TitleBlockTemplate:
    """Đọc mẫu DXF → TitleBlockTemplate (có cache)."""
    import ezdxf
    path = Path(path or TEMPLATE_PATH)
    key = f"{path}:{path.stat().st_mtime}"
    if key in _CACHE:
        return _CACHE[key]
    doc = ezdxf.readfile(str(path))
    msp = doc.modelspace()
    # viền trong = polyline kín 4-5 đỉnh nhỏ thứ 2 trong 2 polyline lớn nhất
    rects = []
    for e in msp.query("LWPOLYLINE"):
        p = _pl_points(e)
        if e.closed and 4 <= len(p) <= 5:
            xs, ys = [a for a, _ in p], [b for _, b in p]
            rects.append(((max(xs) - min(xs)) * (max(ys) - min(ys)), min(xs), min(ys), max(xs), max(ys)))
    rects.sort(reverse=True)
    if not rects:
        raise ValueError("Mẫu khung bản vẽ không có viền (polyline kín)")
    inner = rects[1] if len(rects) > 1 else rects[0]
    _, ix0, iy0, ix1, iy1 = inner
    ox, oy = ix1, iy0           # gốc = góc dưới-phải viền trong
    eps = 0.3

    def on_border(a, b) -> bool:
        (x0, y0), (x1, y1) = a, b
        if abs(x0 - x1) < eps and (abs(x0 - ix0) < eps or abs(x0 - ix1) < eps):
            return True
        if abs(y0 - y1) < eps and (abs(y0 - iy0) < eps or abs(y0 - iy1) < eps):
            return True
        return False

    # vùng khung tên = khung bao của các đoạn thẳng chạm góc dưới-phải: tìm đường đứng trái nhất
    segs: list[tuple[tuple[float, float], tuple[float, float]]] = []
    for e in msp:
        t = e.dxftype()
        if t == "LINE":
            segs.append(((e.dxf.start.x, e.dxf.start.y), (e.dxf.end.x, e.dxf.end.y)))
        elif t == "LWPOLYLINE" and not e.closed:
            p = _pl_points(e)
            segs += list(zip(p[:-1], p[1:]))
    inside = [s for s in segs if all(ix0 - eps <= x <= ix1 + eps and iy0 - eps <= y <= iy1 + eps for x, y in s)]
    # đường ngang trên cùng của khung tên: đoạn ngang chạm viền phải, y nhỏ nhất > iy0
    tops = [max(a[1], b[1]) for a, b in inside if abs(a[1] - b[1]) < eps and max(a[0], b[0]) > ix1 - eps
            and a[1] > iy0 + 5 and not on_border(a, b)]
    tb_top = max([t for t in tops if t < iy0 + 0.4 * (iy1 - iy0)], default=iy0 + 70)
    lefts = [min(a[0], b[0]) for a, b in inside if abs(a[0] - b[0]) < eps and min(a[1], b[1]) < iy0 + eps
             and max(a[1], b[1]) >= tb_top - eps and not on_border(a, b)]
    tb_left = min(lefts, default=ix1 - 180)

    def in_tb(x, y) -> bool:
        return tb_left - eps <= x <= ix1 + eps and iy0 - eps <= y <= tb_top + eps

    tpl = TitleBlockTemplate(width=ix1 - tb_left, height=tb_top - iy0, source=str(path))
    for a, b in inside:
        if on_border(a, b) or not (in_tb(*a) and in_tb(*b)):
            continue
        tpl.lines.append(((a[0] - ox, a[1] - oy), (b[0] - ox, b[1] - oy)))
    # viền khối khung tên (cạnh phải + cạnh dưới trùng viền trong → vẽ lại)
    tpl.lines += [((-tpl.width, 0), (0, 0)), ((0, 0), (0, tpl.height))]
    for e in msp.query("LWPOLYLINE"):
        p = _pl_points(e)
        if len(p) > 2 and not e.closed and all(in_tb(x, y) for x, y in p):
            tpl.polylines.append([(x - ox, y - oy) for x, y in p])
    # bỏ đoạn 2 điểm đã thêm ở trên mà thực ra thuộc polyline nhiều đỉnh
    poly_segs = {(a, b) for pl in tpl.polylines for a, b in zip(pl[:-1], pl[1:])}
    tpl.lines = [s for s in tpl.lines if s not in poly_segs]
    for e in msp.query("CIRCLE"):
        c = e.dxf.center
        if in_tb(c.x, c.y):
            tpl.circles.append((c.x - ox, c.y - oy, e.dxf.radius))

    hsegs = [(min(a[0], b[0]), max(a[0], b[0]), a[1]) for a, b in tpl.lines if abs(a[1] - b[1]) < eps]
    vsegs = [(min(a[1], b[1]), max(a[1], b[1]), a[0]) for a, b in tpl.lines if abs(a[0] - b[0]) < eps]
    hsegs.append((-tpl.width, 0, tpl.height))
    vsegs.append((0, tpl.height, -tpl.width))

    def cell_of(px, py):
        x0 = max([x for y0, y1, x in vsegs if x < px and y0 - eps <= py <= y1 + eps], default=-tpl.width)
        x1 = min([x for y0, y1, x in vsegs if x > px and y0 - eps <= py <= y1 + eps], default=0.0)
        y0 = max([y for a, b, y in hsegs if y < py and a - eps <= px <= b + eps], default=0.0)
        y1 = min([y for a, b, y in hsegs if y > py and a - eps <= px <= b + eps], default=tpl.height)
        return (x0, y0, x1, y1)

    for e in msp.query("MTEXT TEXT"):
        ins = e.dxf.insert
        if e.dxftype() == "MTEXT":
            raw, h, att, w = e.text, e.dxf.char_height, e.dxf.attachment_point, e.dxf.get("width", 0.0)
        else:
            raw, h, att, w = e.dxf.text, e.dxf.height, 7, 0.0
        plain = _decode(raw)
        if in_tb(ins.x, ins.y):
            k = next((k for k, ph in FIELD_PLACEHOLDERS.items() if _ascii(plain).strip() == ph), None)
            t = TBText(k, raw if k is None else plain, ins.x - ox, ins.y - oy, h, att, w)
            if k:
                # tâm chữ giữ chỗ (ước lượng) → ô chứa; chữ mẫu có thể lấn sang ô bên cạnh
                t.cell = cell_of(t.x + 0.3 * h * len(plain), t.y - h / 2)
            tpl.texts.append(t)
        elif ix0 <= ins.x <= ix1 and iy0 <= ins.y <= iy1 and "yeu cau ky thuat" in _ascii(plain):
            # khối yêu cầu kỹ thuật: lưu tương đối góc dưới-trái viền trong
            tpl.notes = TBText(None, raw, ins.x - ix0, ins.y - iy0, h, att, w)
            tpl.notes_h = notes_height(tpl.notes, h, w)
    _CACHE[key] = tpl
    return tpl


def notes_height(n: TBText, h: float, w: float) -> float:
    """Chiều cao ước lượng của khối ghi chú nhiều dòng (chữ cao h, khổ rộng w)."""
    import math
    pars = _decode(n.text).split("\n")
    lines = sum(max(1, math.ceil(0.6 * h * len(p) / max(w, 10))) for p in pars)
    return lines * h * 1.67


def unescape_unicode(raw: str) -> str:
    """\\U+XXXX → ký tự thật (DXF R2010 lưu UTF-8), giữ nguyên mã định dạng MTEXT."""
    return re.sub(r"\\U\+([0-9A-Fa-f]{4})", lambda m: chr(int(m.group(1), 16)), raw)


def _h_factor(raw: str) -> float:
    m = re.search(r"\\H([\d.]+)x;", raw)
    return float(m.group(1)) if m else 1.0


# ================================================================ giá trị điền
def title_values(design, part=None, db=None, overrides: dict | None = None) -> dict[str, str]:
    """Giá trị ô khung tên cho 1 chi tiết (hoặc trang tổng quan khi part=None)."""
    p = design.params or {}
    sets = int(p.get("quantity", 1) or 1)
    designer = "Nguyễn Vương"
    if db is not None:
        try:
            designer = db.get_setting("drawing_designer", designer) or designer
        except Exception:  # noqa: BLE001
            pass
    if part is not None:
        mat = f"{part.material} dày {part.thickness:g}mm"
        surface = p.get("surface_treatment") or suggest_surface(part.material, db)
        qty = f"{part.qty * sets} ({part.qty}/bộ x {sets})" if sets > 1 else str(part.qty)
        code = part.part_no
    else:
        mats = sorted({x.material for x in design.parts if x.make == "cnc"})
        mat = ", ".join(mats) or "—"
        surface = p.get("surface_treatment") or ", ".join(
            sorted({suggest_surface(m, db) for m in mats})) or "Không"
        qty = f"{sets} bộ"
        code = f"{design.order_code}-00"
    v = {
        "material": mat, "surface": surface, "qty": qty,
        "date": p.get("drawing_date") or date.today().strftime("%d/%m/%Y"),
        "drawing_code": code,
        "project": p.get("project_code") or design.order_code,
        "designer": designer,
    }
    if overrides:
        v.update({k: str(x) for k, x in overrides.items() if x not in (None, "")})
    return v


def fit_height(text: str, h0: float, cell_w: float) -> float:
    """Thu nhỏ chiều cao chữ để vừa ô (ước lượng bề rộng ký tự ≈ 0.62h)."""
    w = 0.62 * h0 * max(1, len(text))
    avail = max(cell_w - 2.0, 5.0)
    return h0 if w <= avail else max(1.5, h0 * avail / w)


# ================================================================ chọn khổ giấy
def choose_sheet(part_w: float, part_h: float, tpl: TitleBlockTemplate, paper: str = "auto") -> tuple[str, int]:
    """Khổ giấy + tỷ lệ phóng khung (1:k) để chi tiết w×h (mm, kèm chú thích) lọt vùng vẽ."""
    names = list(PAPER_SIZES) if paper in ("", "auto", None) else [paper.upper()]
    names = [n for n in names if n in PAPER_SIZES] or ["A3"]
    for k in SCALES:
        for n in names:
            W, H = PAPER_SIZES[n]
            aw, ah = drawing_area(W, H, tpl)
            if part_w <= aw * k and part_h <= ah * k:
                return n, k
    return names[-1], SCALES[-1]


def _notes_above(W: float, tpl: TitleBlockTemplate) -> bool:
    return tpl.notes is not None and (W - 2 * BORDER - tpl.width) < (tpl.notes.width + 15)


NOTES_ABOVE_H = 3.5     # cỡ chữ ghi chú khi đặt phía trên khung tên (khổ nhỏ)


def _notes_above_h(tpl: TitleBlockTemplate) -> float:
    return notes_height(tpl.notes, min(tpl.notes.height, NOTES_ABOVE_H), tpl.width - 4) if tpl.notes else 0.0


def drawing_area(W: float, H: float, tpl: TitleBlockTemplate) -> tuple[float, float]:
    """Vùng vẽ (rộng, cao) còn lại sau khi trừ dải khung tên ở dưới."""
    band = tpl.height + (_notes_above_h(tpl) + 6 if _notes_above(W, tpl) else 0) + 8
    if tpl.notes and not _notes_above(W, tpl):
        band = max(band, tpl.notes.y + 6)
    return W - 2 * BORDER - 16, H - 2 * BORDER - band - 8


# ================================================================ DXF
def add_frame_dxf(doc, values: dict[str, str], paper: str, k: float, origin: tuple[float, float],
                  tpl: TitleBlockTemplate, layer: str = "KHUNG") -> None:
    """Vẽ khung + khung tên vào modelspace: góc dưới-trái tờ giấy tại `origin`, phóng k lần."""
    msp = doc.modelspace()
    if layer not in doc.layers:
        doc.layers.add(layer, color=7)
    if "KHUNG_TEN" not in doc.styles:
        doc.styles.new("KHUNG_TEN", dxfattribs={"font": "arial.ttf"})
    W, H = PAPER_SIZES[paper]
    X0, Y0 = origin
    at = {"layer": layer}

    def P(x, y):
        return (X0 + x * k, Y0 + y * k)

    msp.add_lwpolyline([P(0, 0), P(W, 0), P(W, H), P(0, H)], close=True, dxfattribs=at)
    msp.add_lwpolyline([P(BORDER, BORDER), P(W - BORDER, BORDER), P(W - BORDER, H - BORDER),
                        P(BORDER, H - BORDER)], close=True, dxfattribs={**at, "const_width": 0.5 * k})
    nx, ny = max(2, round(W / 100)), max(2, round(H / 100))
    for i in range(1, nx):
        x = W * i / nx
        msp.add_line(P(x, 0), P(x, BORDER), dxfattribs=at)
        msp.add_line(P(x, H - BORDER), P(x, H), dxfattribs=at)
    for j in range(1, ny):
        y = H * j / ny
        msp.add_line(P(0, y), P(BORDER, y), dxfattribs=at)
        msp.add_line(P(W - BORDER, y), P(W, y), dxfattribs=at)

    ax, ay = W - BORDER, BORDER          # gốc khung tên trên tờ giấy

    def Q(x, y):
        return P(ax + x, ay + y)

    for a, b in tpl.lines:
        msp.add_line(Q(*a), Q(*b), dxfattribs=at)
    for pl in tpl.polylines:
        msp.add_lwpolyline([Q(*p) for p in pl], dxfattribs=at)
    for cx, cy, r in tpl.circles:
        msp.add_circle(Q(cx, cy), r * k, dxfattribs=at)
    for t in tpl.texts:
        if t.key is None:
            m = msp.add_mtext(unescape_unicode(t.text), dxfattribs={**at, "char_height": t.height * k, "width": t.width * k,
                                                   "attachment_point": t.attach})
            m.dxf.insert = Q(t.x, t.y)
        else:
            val = values.get(t.key, "")
            x0, y0, x1, y1 = t.cell
            h = fit_height(val, t.height, x1 - x0)
            m = msp.add_mtext(val, dxfattribs={**at, "char_height": h * k, "attachment_point": 5,
                                                "style": "KHUNG_TEN"})
            m.dxf.insert = Q((x0 + x1) / 2, (y0 + y1) / 2)
    if tpl.notes is not None:
        n = tpl.notes
        if _notes_above(W, tpl):
            x, y, w = ax - tpl.width + 2, ay + tpl.height + _notes_above_h(tpl) + 4, tpl.width - 4
            m = msp.add_mtext(unescape_unicode(n.text), dxfattribs={**at, "char_height": min(n.height, NOTES_ABOVE_H) * k,
                                                   "width": w * k, "attachment_point": 1})
            m.dxf.insert = P(x, y)
        else:
            m = msp.add_mtext(unescape_unicode(n.text), dxfattribs={**at, "char_height": n.height * k, "width": n.width * k,
                                                   "attachment_point": n.attach})
            m.dxf.insert = P(BORDER + n.x, BORDER + n.y)
    scale = f"TỶ LỆ 1:{k:g}" if k != 1 else "TỶ LỆ 1:1"
    m = msp.add_mtext(f"{paper} · {scale}", dxfattribs={**at, "char_height": 3.0 * k, "attachment_point": 3,
                                                       "style": "KHUNG_TEN"})
    m.dxf.insert = P(W - BORDER - 1, H - BORDER - 1)


# ================================================================ PDF (matplotlib)
def draw_title_block_mpl(fig, values: dict[str, str], tpl: TitleBlockTemplate, rect_x1: float,
                         rect_y0: float, page_mm: tuple[float, float], scale: float = 1.0) -> tuple[float, float]:
    """Vẽ khung tên lên figure matplotlib. (rect_x1, rect_y0) = góc dưới-phải (phân số figure).
    scale = tỷ lệ thu nhỏ khối so với kích thước thật. Trả (rộng, cao) theo phân số figure."""
    from matplotlib.patches import Circle
    PW, PH = page_mm
    w_f, h_f = tpl.width * scale / PW, tpl.height * scale / PH
    ax = fig.add_axes([rect_x1 - w_f, rect_y0, w_f, h_f])
    ax.set_xlim(-tpl.width, 0)
    ax.set_ylim(0, tpl.height)
    ax.axis("off")
    ink = "#1f2a36"
    lw = 0.8
    for a, b in tpl.lines:
        ax.plot([a[0], b[0]], [a[1], b[1]], color=ink, lw=lw, solid_capstyle="butt")
    for pl in tpl.polylines:
        ax.plot([p[0] for p in pl], [p[1] for p in pl], color=ink, lw=lw)
    for cx, cy, r in tpl.circles:
        ax.add_patch(Circle((cx, cy), r, fill=False, ec=ink, lw=lw))
    pt_per_mm = 72 / 25.4 * scale
    for t in tpl.texts:
        if t.key is None:
            s = _decode(t.text)
            ax.text(t.x, t.y, s, ha="left", va="top", fontsize=t.height * _h_factor(t.text) * pt_per_mm * 0.9,
                    color=ink,
                    linespacing=1.1)
        else:
            val = values.get(t.key, "")
            x0, y0, x1, y1 = t.cell
            h = fit_height(val, t.height, x1 - x0)
            ax.text((x0 + x1) / 2, (y0 + y1) / 2, val, ha="center", va="center",
                    fontsize=h * pt_per_mm * 0.95, color=ink, weight="bold")
    ax.plot([-tpl.width, 0, 0, -tpl.width, -tpl.width], [0, 0, tpl.height, tpl.height, 0], color=ink, lw=1.4)
    return w_f, h_f


def notes_text(tpl: TitleBlockTemplate) -> str:
    return _decode(tpl.notes.text) if tpl.notes else ""
