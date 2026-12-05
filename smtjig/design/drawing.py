"""Bản vẽ sơ bộ (PDF/PNG khổ A3 ngang) và xuất DXF cho thiết kế jig.

- `render_preview(design, board, out_pdf, out_png=None, db=None)`
- `export_part_dxf(part, path)`
- `export_design_dxf(design, out_dir)`

Toàn bộ tọa độ vẽ theo hệ CHI TIẾT (gốc = góc dưới-trái phôi, xem models.py).
"""
from __future__ import annotations

import math
import textwrap
from datetime import date
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib import font_manager  # noqa: E402
from matplotlib.backends.backend_pdf import PdfPages  # noqa: E402
from matplotlib.lines import Line2D  # noqa: E402
from matplotlib.patches import Circle, Patch, Polygon as MPoly, Rectangle  # noqa: E402

from ..models import JIG_TYPES, BoardData, JigDesign, JigPart  # noqa: E402
from .rules import fmt  # noqa: E402

__all__ = ["render_preview", "export_part_dxf", "export_design_dxf"]

A3 = (16.535, 11.693)   # inch, ngang
A3_MM = (420.0, 297.0)
INK = "#1f2a36"
GRID = "#c9d1da"
BOARD_C = "#1d8a4a"
THRU_C = "#b3261e"
HOLE_C = "#111111"
PIN_C = "#c2410c"
SLOT_C = "#e08e0b"
CHAMF_C = "#8e44ad"
ENGR_C = "#0b5394"     # chữ khắc
WARN_C = "#b3261e"

_FONT_READY = False


def _setup_font() -> None:
    """Ưu tiên Arial trên Windows, fallback DejaVu Sans (đủ dấu tiếng Việt)."""
    global _FONT_READY
    if _FONT_READY:
        return
    family = "DejaVu Sans"
    for path in (Path("C:/Windows/Fonts/arial.ttf"), Path("/usr/share/fonts/truetype/msttcorefonts/Arial.ttf")):
        if path.exists():
            try:
                font_manager.fontManager.addfont(str(path))
                bold = path.with_name("arialbd.ttf")
                if bold.exists():
                    font_manager.fontManager.addfont(str(bold))
                family = font_manager.FontProperties(fname=str(path)).get_name()
                break
            except Exception:  # noqa: BLE001
                pass
    fams = [family]
    # font chữ Hán cho nhãn song ngữ trong khung tên (matplotlib tự chuyển font khi thiếu glyph)
    for path in (Path("C:/Windows/Fonts/simsun.ttc"), Path("C:/Windows/Fonts/msyh.ttc"),
                 Path("/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc"),
                 Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc")):
        if path.exists():
            try:
                font_manager.fontManager.addfont(str(path))
                fams.append(font_manager.FontProperties(fname=str(path)).get_name())
                break
            except Exception:  # noqa: BLE001
                pass
    if "DejaVu Sans" not in fams:
        fams.insert(1, "DejaVu Sans")
    plt.rcParams.update({"font.family": fams, "font.sans-serif": fams,
                         "pdf.fonttype": 42, "axes.unicode_minus": False})
    _FONT_READY = True


# ================================================================ tiện ích vẽ
def _depth_color(depth: float, thickness: float):
    t = max(0.0, min(1.0, depth / max(thickness, 1e-6)))
    return plt.get_cmap("YlGnBu")(0.12 + 0.8 * t)


def _slot_polygon(f, ) -> list:
    from shapely.geometry import LineString
    g = LineString(f.polygon).buffer(f.width / 2, quad_segs=6)
    polys = [g] if g.geom_type == "Polygon" else list(g.geoms)
    return polys


def _shape_patch(g, **kw):
    """Patch cho đa giác shapely có lỗ (VD rãnh router khép kín)."""
    from matplotlib.path import Path as MPath
    from matplotlib.patches import PathPatch
    verts, codes = [], []
    for ring in [g.exterior, *g.interiors]:
        pts = list(ring.coords)
        verts += pts
        codes += [MPath.MOVETO] + [MPath.LINETO] * (len(pts) - 2) + [MPath.CLOSEPOLY]
    return PathPatch(MPath(verts, codes), **kw)


def _dim(ax, p0, p1, offset, text, horizontal=True, fs=8):
    """Đường kích thước với đường gióng."""
    (x0, y0), (x1, y1) = p0, p1
    kw = dict(color=INK, lw=0.6)
    if horizontal:
        y = offset
        ax.plot([x0, x0], [y0, y], **kw)
        ax.plot([x1, x1], [y1, y], **kw)
        ax.annotate("", xy=(x0, y), xytext=(x1, y), arrowprops=dict(arrowstyle="<|-|>", color=INK, lw=0.6,
                                                                      shrinkA=0, shrinkB=0, mutation_scale=7))
        ax.text((x0 + x1) / 2, y, text, ha="center", va="bottom", fontsize=fs, color=INK,
                bbox=dict(fc="white", ec="none", pad=0.6))
    else:
        x = offset
        ax.plot([x0, x], [y0, y0], **kw)
        ax.plot([x1, x], [y1, y1], **kw)
        ax.annotate("", xy=(x, y0), xytext=(x, y1), arrowprops=dict(arrowstyle="<|-|>", color=INK, lw=0.6,
                                                                      shrinkA=0, shrinkB=0, mutation_scale=7))
        ax.text(x, (y0 + y1) / 2, text, ha="right", va="center", fontsize=fs, color=INK, rotation=90,
                bbox=dict(fc="white", ec="none", pad=0.6))


def _bounds(pts):
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return min(xs), min(ys), max(xs), max(ys)


def _part_board_offset(design: JigDesign, part: JigPart):
    offs = design.params.get("part_board_offsets", {})
    if part.part_no in offs:
        return offs[part.part_no]
    return design.params.get("board_offset", [0.0, 0.0])


def _draw_board(ax, board: BoardData | None, off, side_show: str | None, labels: bool = True):
    if board is None or not board.outline:
        return
    bx0 = min(p[0] for p in board.outline)
    by0 = min(p[1] for p in board.outline)
    dx, dy = off[0], off[1]
    # off = dịch tính từ gốc bảng mạch (đã trừ xmin) → cộng thẳng
    pts = [(x + dx, y + dy) for x, y in board.outline]
    ax.add_patch(MPoly(pts, closed=True, fill=False, ec=BOARD_C, lw=1.0, ls=(0, (6, 3)), zorder=6))
    if side_show:
        for c in board.components_on(side_show):
            poly = [(x + dx, y + dy) for x, y in c.footprint_polygon(0.0)]
            ax.add_patch(MPoly(poly, closed=True, fc="#7a7a7a", ec="#555555", alpha=0.28, lw=0.4, zorder=5))
            if labels:
                ax.text(c.x + dx, c.y + dy, c.ref, fontsize=5.5, color="#333333", ha="center", va="center",
                        zorder=7, alpha=0.9)
    _ = (bx0, by0)


def _draw_part(ax, part: JigPart, design: JigDesign, board: BoardData | None, detail: bool = True):
    T = part.thickness
    sx, sy = part.stock_x, part.stock_y
    # phôi
    ax.add_patch(Rectangle((0, 0), sx, sy, fill=False, ec="#8a96a3", lw=0.6, ls=(0, (8, 3, 2, 3)), zorder=1))
    ax.add_patch(MPoly(part.outline, closed=True, fc="#f4f1ea", ec=INK, lw=1.4, zorder=2))
    feats = part.features
    pockets = sorted([f for f in feats if f.kind == "pocket"], key=lambda f: f.depth)
    for f in pockets:
        ax.add_patch(MPoly(f.polygon, closed=True, fc=_depth_color(f.depth, T), ec="#2b4c6f", lw=0.5, zorder=3))
    for f in feats:
        if f.kind == "through_cut":
            ax.add_patch(MPoly(f.polygon, closed=True, fc="white", ec=THRU_C, lw=0.9, hatch="xxx", zorder=4))
    for f in feats:
        if f.kind == "slot":
            for g in _slot_polygon(f):
                ax.add_patch(_shape_patch(g, fc=SLOT_C, ec="#9a5b00", lw=0.4, alpha=0.8, zorder=4))
        elif f.kind == "chamfer":
            # mép vát trên mặt dưới = cửa sổ nở thêm depth (45°) — nét khuất
            from shapely.geometry import Polygon as SPoly
            g = SPoly(f.polygon).buffer(f.depth, quad_segs=6)
            ax.add_patch(MPoly(list(g.exterior.coords), closed=True, fill=False, ec=CHAMF_C, lw=0.8,
                               ls=(0, (3, 2)), zorder=5))
        elif f.kind == "counterbore":
            ax.add_patch(Circle((f.x, f.y), f.d / 2, fc=_depth_color(f.depth, T), ec=INK, lw=0.6, zorder=5))
        elif f.kind == "engrave" and f.text:
            from .engrave import text_strokes
            for st in text_strokes(f.text, f.x, f.y, f.width, f.d):
                ax.plot([q[0] for q in st], [q[1] for q in st], color=ENGR_C, lw=0.9, solid_capstyle="round",
                        zorder=6)
    rk = design.params.get("rail_keepout") or 0
    if rk and design.jig_type in ("wave_pallet", "reflow_carrier") and part is design.parts[0]:
        x0, y0, x1, y1 = _bounds(part.outline)
        bands = ([(x0, y0, x1 - x0, rk), (x0, y1 - rk, x1 - x0, rk)]
                 if design.params.get("conveyor_dir", "x") == "x"
                 else [(x0, y0, rk, y1 - y0), (x1 - rk, y0, rk, y1 - y0)])
        for bx, by, bw, bh in bands:
            ax.add_patch(Rectangle((bx, by), bw, bh, fc="none", ec="#9aa5b1", lw=0.0, hatch="////", zorder=2.5))
            if detail:
                ax.text(bx + bw / 2, by + bh / 2, f"VÙNG KẸP RAY {fmt(rk)} — KHÔNG KHOÉT", fontsize=6.5,
                        ha="center", va="center", color="#55606b", zorder=3,
                        bbox=dict(fc="#f4f1ea", ec="none", pad=0.5))
    # chỉ thể hiện linh kiện MẶT SAU (bottom) của bảng mạch — mặt jig tiếp xúc
    _draw_board(ax, board, _part_board_offset(design, part), "bottom", labels=detail)
    for f in feats:
        if f.kind == "hole":
            through = f.depth >= T - 1e-6
            col = PIN_C if f.tolerance else HOLE_C
            ax.add_patch(Circle((f.x, f.y), f.d / 2, fc="white" if through else "#d9d9d9", ec=col,
                                lw=0.9 if f.tolerance else 0.5, zorder=8))
            if f.tolerance:
                r = f.d / 2 + 1.2
                ax.plot([f.x - r, f.x + r], [f.y, f.y], color=col, lw=0.4, zorder=9)
                ax.plot([f.x, f.x], [f.y - r, f.y + r], color=col, lw=0.4, zorder=9)
                if detail:
                    ax.annotate(f"Ø{fmt(f.d)} {f.tolerance}\n({fmt(f.x)}, {fmt(f.y)})", (f.x, f.y),
                                xytext=(f.x + 6, f.y + 6), fontsize=6.5, color=col, zorder=10,
                                arrowprops=dict(arrowstyle="-", color=col, lw=0.5),
                                bbox=dict(fc="white", ec=col, lw=0.4, pad=1.0, alpha=0.9))
    # gốc phôi
    if detail:
        ax.plot([0], [0], marker="+", ms=12, color="#c0392b", mew=1.2, zorder=10)
        ax.text(1.5, -1.5, "G54 (0,0)", fontsize=6.5, color="#c0392b", va="top", zorder=10)
    ax.set_aspect("equal")
    if detail:   # chừa chỗ ghi kích thước
        ax.set_xlim(-0.12 * sx, sx * 1.04)
        ax.set_ylim(-0.12 * sy, sy * 1.06)
    else:        # tổng quan: sát biên phôi, không chừa trống
        ax.set_xlim(-0.01 * sx, sx * 1.01)
        ax.set_ylim(-0.01 * sy, sy * 1.01)
    ax.axis("off")


def _depth_legend(part: JigPart) -> list[tuple]:
    rows: dict[tuple, int] = {}
    for f in part.features:
        if f.kind == "profile":
            continue
        if f.kind == "hole":
            key = ("hole", f.d, f.depth >= part.thickness - 1e-6, f.tolerance)
        elif f.kind == "counterbore":
            key = ("counterbore", f.d, f.depth, "")
        elif f.kind == "slot":
            key = ("slot", f.width, f.depth, "")
        elif f.kind == "engrave":
            key = ("engrave", f.width, f.depth, "")
        else:
            key = (f.kind, f.depth, None, "")
        rows[key] = rows.get(key, 0) + 1
    order = {"pocket": 0, "through_cut": 1, "slot": 2, "chamfer": 3, "counterbore": 4, "hole": 5, "engrave": 6}
    return sorted(((k, n) for k, n in rows.items()), key=lambda kn: (order.get(kn[0][0], 9), kn[0][1] or 0))


def _legend_text(key, n, T):
    kind = key[0]
    if kind == "pocket":
        return f"Hốc sâu {fmt(key[1])} (đáy còn {fmt(T - key[1])})", n
    if kind == "through_cut":
        return "Khoét thủng / cửa sổ", n
    if kind == "slot":
        return f"Rãnh rộng {fmt(key[1])} sâu {fmt(key[2])}", n
    if kind == "chamfer":
        return f"Vát mép mặt dưới {fmt(key[1])}×45°", n
    if kind == "counterbore":
        return f"Khoét bậc Ø{fmt(key[1])} sâu {fmt(key[2])}", n
    if kind == "engrave":
        return f"Khắc chữ 1 nét cao {fmt(key[1])} sâu {fmt(key[2])}", n
    d, thru, tol = key[1], key[2], key[3]
    return f"Lỗ Ø{fmt(d)} {tol + ' ' if tol else ''}{'thủng' if thru else 'tịt'}", n


def _legend_patch(key, T):
    kind = key[0]
    if kind == "pocket":
        return dict(fc=_depth_color(key[1], T), ec="#2b4c6f", hatch=None)
    if kind == "through_cut":
        return dict(fc="white", ec=THRU_C, hatch="xxx")
    if kind == "slot":
        return dict(fc=SLOT_C, ec="#9a5b00", hatch=None)
    if kind == "chamfer":
        return dict(fc="white", ec=CHAMF_C, hatch=None, ls="--")
    if kind == "counterbore":
        return dict(fc=_depth_color(key[2], T), ec=INK, hatch=None)
    if kind == "engrave":
        return dict(fc="white", ec=ENGR_C, hatch=None)
    return dict(fc="white", ec=PIN_C if key[3] else HOLE_C, hatch=None)


def _section(ax, part: JigPart, y_cut: float):
    """Mặt cắt A-A song song trục X tại y = y_cut."""
    from shapely.geometry import LineString, Point, Polygon
    T = part.thickness
    x0, _, x1, _ = _bounds(part.outline)
    n = 700
    xs = [x0 + (x1 - x0) * i / (n - 1) for i in range(n)]
    shapes = []
    for f in part.features:
        if f.kind in ("pocket", "through_cut"):
            shapes.append((Polygon(f.polygon), f.depth))
        elif f.kind == "slot":
            shapes.append((LineString(f.polygon).buffer(f.width / 2), f.depth))
        elif f.kind in ("hole", "counterbore"):
            shapes.append((Point(f.x, f.y).buffer(f.d / 2), f.depth))
    ol = Polygon(part.outline)
    line = LineString([(x0 - 1, y_cut), (x1 + 1, y_cut)])
    shapes = [(g, d) for g, d in shapes if g.intersects(line)]
    depth = []
    for x in xs:
        p = Point(x, y_cut)
        if not ol.contains(p):
            depth.append(T)
            continue
        d = 0.0
        for g, dd in shapes:
            if dd > d and g.contains(p):
                d = dd
        depth.append(min(d, T))
    top = [-d for d in depth]
    ax.fill_between(xs, [-T] * n, top, where=[d < T - 1e-6 for d in depth], color="#d8d2c4", ec=INK,
                    lw=0.6, hatch="////", interpolate=False)
    ax.plot(xs, [t if t > -T + 1e-6 else math.nan for t in top], color=INK, lw=0.8)
    ax.axhline(0, color="#999999", lw=0.4, ls=":")
    ax.set_xlim(-0.12 * part.stock_x, part.stock_x * 1.04)
    ax.set_ylim(-T * 1.35, T * 0.45)
    ax.set_yticks([0, -T])
    ax.set_yticklabels(["Z0", f"−{fmt(T)}"], fontsize=7)
    ax.tick_params(axis="x", labelsize=7)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    ax.set_title(f"MẶT CẮT A–A (Y = {fmt(round(y_cut, 1))}) — tỉ lệ đứng phóng đại", fontsize=8, loc="left",
                 color=INK)


def _title_block(fig, rect, rows: list[tuple[str, str]], company: str | None, page: str):
    """Bảng thông tin. company=None → không có dòng tên công ty (đã có khung tên mẫu bên dưới)."""
    ax = fig.add_axes(rect)
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.axis("off")
    ax.add_patch(Rectangle((0, 0), 1, 1, fill=False, ec=INK, lw=1.4))
    top = 1 if company is None else 0
    nh = len(rows) + 1 + (1 - top)
    h = 1 / nh
    if company is not None:
        ax.add_patch(Rectangle((0, 1 - h), 1, h, fc="#1f2a36", ec=INK, lw=1.0))
        ax.text(0.5, 1 - h / 2, company, ha="center", va="center", fontsize=10, color="white", weight="bold")
    hs = 1 - (1 - top) * h          # mép trên dòng "sơ bộ"
    ax.add_patch(Rectangle((0, hs - h), 1, h, fc="#fdecea", ec=INK, lw=0.8))
    ax.text(0.5, hs - h / 2, "BẢN VẼ SƠ BỘ – CHỜ DUYỆT", ha="center", va="center", fontsize=10.5,
            color=WARN_C, weight="bold")
    for i, (k, v) in enumerate(rows):
        y = hs - (i + 1.5) * h
        ax.plot([0, 1], [y - h / 2, y - h / 2], color=INK, lw=0.5)
        ax.text(0.02, y, k, ha="left", va="center", fontsize=7.5, color="#55606b")
        ax.text(0.34, y, v, ha="left", va="center", fontsize=8.5, color=INK, weight="bold")
    ax.plot([0.32, 0.32], [0, hs - h], color=INK, lw=0.5)
    ax.text(0.98, 0.5 * h, page, ha="right", va="center", fontsize=7.5, color=INK)


def _frame(fig):
    """Viền trong cách mép giấy 10 mm + vạch chia vùng (giống khung mẫu công ty)."""
    ax = fig.add_axes([0, 0, 1, 1], zorder=-10)
    ax.axis("off")
    W, H = A3_MM
    b = 10.0
    ax.add_patch(Rectangle((b / W, b / H), 1 - 2 * b / W, 1 - 2 * b / H, fill=False, ec=INK, lw=1.6,
                           transform=ax.transAxes))
    nx, ny = max(2, round(W / 100)), max(2, round(H / 100))
    for i in range(1, nx):
        ax.plot([i / nx] * 2, [0, b / H], color=INK, lw=0.6, transform=ax.transAxes)
        ax.plot([i / nx] * 2, [1 - b / H, 1], color=INK, lw=0.6, transform=ax.transAxes)
    for j in range(1, ny):
        ax.plot([0, b / W], [j / ny] * 2, color=INK, lw=0.6, transform=ax.transAxes)
        ax.plot([1 - b / W, 1], [j / ny] * 2, color=INK, lw=0.6, transform=ax.transAxes)
    return ax


def _info_and_title(fig, x0: float, x1: float, top: float, rows, company, page, design, part, db):
    """Khung tên mẫu công ty ở góc dưới-phải + bảng thông tin sơ bộ phía trên.
    Không đọc được mẫu → quay về bảng thông tin cũ (có tên công ty)."""
    y0 = 0.04
    try:
        from .titleblock import draw_title_block_mpl, load_template, template_path, title_values
        tpl = load_template(template_path(db))
        scale = min(1.0, (x1 - x0) * A3_MM[0] / tpl.width)
        _, h_f = draw_title_block_mpl(fig, title_values(design, part, db), tpl, x1, y0, A3_MM, scale)
        fig.text(x1, y0 - 0.008, page, ha="right", va="top", fontsize=7, color=INK)
        _title_block(fig, [x0, y0 + h_f + 0.01, x1 - x0, top - (y0 + h_f + 0.01)], rows, None, "")
    except Exception:  # noqa: BLE001
        _title_block(fig, [x0, y0, x1 - x0, top - y0], rows, company, page)


def _wrap_notes(notes: list[str], width: int) -> list[tuple[str, bool]]:
    out = []
    for i, n in enumerate(notes, 1):
        warn = n.startswith(("CẢNH BÁO", "LỖI"))
        lines = textwrap.wrap(f"{i}. {n}", width=width, subsequent_indent="    ")
        out += [(ln, warn) for ln in lines]
    return out


def _notes_box(fig, rect, notes: list[str]) -> None:
    """Khung ghi chú nhỏ: CẢNH BÁO trước, cắt bớt; ghi chú đầy đủ ở trang cuối PDF."""
    axn = fig.add_axes(rect)
    axn.set_xticks([])
    axn.set_yticks([])
    for sp in axn.spines.values():
        sp.set_color("#8a96a3")
        sp.set_linewidth(0.8)
    axn.set_xlim(0, 1)
    axn.set_ylim(0, 1)
    warns = [n for n in notes if n.startswith(("CẢNH BÁO", "LỖI"))]
    n_warn = len(warns)
    fw, fh = fig.get_size_inches()
    fs = 6.6
    chars = max(30, int(rect[2] * fw * 72 * 0.94 / (fs * 0.56)))     # số ký tự / dòng theo bề rộng khung
    lh = fs * 1.45 / 72 / (rect[3] * fh)                              # chiều cao 1 dòng (đơn vị khung)
    axn.text(0.03, 0.97, f"GHI CHÚ / CẢNH BÁO ({len(notes)} mục, {n_warn} cảnh báo)", fontsize=8.5,
             weight="bold", color=WARN_C if n_warn else INK, va="top")
    order = warns + [n for n in notes if n not in warns]
    lines = []
    for n in order:
        warn = n.startswith(("CẢNH BÁO", "LỖI"))
        lines += [(ln, warn) for ln in textwrap.wrap("• " + n, chars, subsequent_indent="  ")]
    yy = 0.97 - 2.2 * lh
    max_lines = int((yy - 0.06) / lh)
    for ln, warn in lines[:max_lines]:
        axn.text(0.03, yy, ln, fontsize=6.6, color=WARN_C if warn else INK, va="top", clip_on=True)
        yy -= lh
    if len(lines) > max_lines:
        axn.text(0.03, 0.03, "… xem đầy đủ ở trang GHI CHÚ cuối bản vẽ", fontsize=6.6, color="#55606b",
                 va="bottom", style="italic")


def _notes_page(design: JigDesign, company: str, page: str):
    """Trang cuối: toàn bộ ghi chú / cảnh báo kỹ thuật (2 cột)."""
    fig = plt.figure(figsize=A3)
    _frame(fig)
    fig.text(0.03, 0.955, f"GHI CHÚ / CẢNH BÁO KỸ THUẬT — {design.order_code}", fontsize=15, weight="bold",
             color=INK, va="top")
    lines = _wrap_notes(design.notes, 95)
    per_col = 62
    for col in range(2):
        chunk = lines[col * per_col:(col + 1) * per_col]
        for i, (ln, warn) in enumerate(chunk):
            fig.text(0.03 + col * 0.48, 0.91 - i * 0.0135, ln, fontsize=7.6, color=WARN_C if warn else INK,
                     va="top")
    if len(lines) > 2 * per_col:
        fig.text(0.03, 0.035, f"… còn {len(lines) - 2 * per_col} dòng (xem tab Ghi chú trong phần mềm)",
                 fontsize=8, color="#55606b")
    fig.text(0.97, 0.03, f"{company} · {page}", fontsize=8, color="#55606b", ha="right")
    return fig


def _cut(s: str, n: int) -> str:
    return s if len(s) <= n else s[: n - 1] + "…"


def _company(db) -> str:
    if db is not None:
        try:
            v = db.get_setting("company_name", "")
            if v:
                return v
        except Exception:  # noqa: BLE001
            pass
    return "SMT JIG MANAGER"


# ================================================================ trang
def _bom_rows(design: JigDesign, qty: int) -> list[tuple]:
    rows = []
    for p in design.parts:
        kind = {"cnc": "Gia công CNC", "lathe": "Tiện", "purchase": "Mua"}.get(p.make, p.make)
        spec = f"{p.material} {fmt(p.stock_x)}×{fmt(p.stock_y)}×{fmt(p.thickness)}" if p.make == "cnc" \
            else p.notes.split(":", 1)[-1].strip()
        rows.append((p.part_no, p.name, spec, fmt(p.qty), fmt(p.qty * qty), kind))
    for it in design.purchased:
        cat = "Phôi" if it.category == "raw_plate" else "Mua"
        rows.append((it.code, it.name, it.spec, fmt(it.qty), fmt(round(it.qty * qty, 1)), f"{cat} ({it.unit})"))
    return rows


def _bom_table(fig, rect, rows: list[tuple], narrow: bool) -> None:
    """Bảng vật tư; `narrow` = cột hẹp bên phải (bỏ bớt cột, chữ nhỏ)."""
    ax = fig.add_axes(rect)
    ax.axis("off")
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    if narrow:
        cols = [("Mã", 0.0, 0), ("Quy cách", 0.36, 2), ("SL/bộ", 0.86, 3)]
        cut = {0: 20, 2: 26}
    else:
        cols = [("Mã", 0.0, 0), ("Tên", 0.17, 1), ("Quy cách / vật liệu", 0.37, 2), ("SL/bộ", 0.76, 3),
                ("Tổng", 0.82, 4), ("Loại", 0.88, 5)]
        cut = {1: 22, 2: 44}
    fh_in = rect[3] * fig.get_size_inches()[1]
    head = 0.22 / fh_in                         # chỗ cho tiêu đề bảng (~0.22 inch)
    ax.text(0, 1.0, "BẢNG VẬT TƯ (BOM)", fontsize=9.5, weight="bold", color=INK, va="top")
    max_rows = 12
    rh = min(0.25 / fh_in, (1 - head) / (min(len(rows), max_rows) + 1.3))
    y = 1 - head
    ax.add_patch(Rectangle((0, y - rh), 1, rh, fc="#1f2a36", ec="none"))
    for name, x, _i in cols:
        ax.text(x + 0.008, y - rh / 2, name, fontsize=7.5, color="white", va="center", weight="bold")
    y -= rh
    for i, r in enumerate(rows[:max_rows]):
        if i % 2 == 0:
            ax.add_patch(Rectangle((0, y - rh), 1, rh, fc="#eef2f6", ec="none"))
        for name, x, idx in cols:
            v = r[idx]
            ax.text(x + 0.008, y - rh / 2, _cut(v, cut[idx]) if idx in cut else v, fontsize=7, color=INK,
                    va="center", clip_on=True)
        y -= rh
    if len(rows) > max_rows:
        ax.text(0, y - 0.01, f"… còn {len(rows) - max_rows} dòng", fontsize=7, color="#55606b", va="top")
    ax.plot([0, 1], [y, y], color=INK, lw=0.6)


def _overview_page(design: JigDesign, board, company, n_pages, db=None):
    """Trang tổng quan: hình chi tiết TO NHẤT có thể; BOM/ghi chú/khung tên dồn vào cột phải hoặc dải dưới
    — tự chọn bố cục cho hình lớn hơn theo tỉ lệ dài/rộng của chi tiết."""
    fig = plt.figure(figsize=A3)
    _frame(fig)
    jt = JIG_TYPES.get(design.jig_type, design.jig_type)
    qty = int(design.params.get("quantity", 1))
    fig.text(0.025, 0.968, f"TỔNG QUAN BỘ JIG — {jt.upper()}", fontsize=15, weight="bold", color=INK, va="top")
    fig.text(0.025, 0.943, f"Mã đơn {design.order_code}   ·   Bảng mạch {design.board_name or '—'} "
             f"({fmt(design.board_w)} × {fmt(design.board_h)} mm)   ·   Số bộ: {qty}   ·   "
             f"Lắp ráp ước tính {fmt(design.assembly_minutes)} phút/bộ", fontsize=9, color="#55606b", va="top")

    cnc = [p for p in design.parts if p.make == "cnc"] or design.parts[:1]
    n = max(1, len(cnc))
    W, H = A3
    top = 0.925                                   # dưới tiêu đề
    title_h = 0.025                               # chỗ cho tên chi tiết trên mỗi hình
    layouts = {"side": (0.022, 0.03, 0.745, top - 0.03),     # hình bên trái, cột phải
               "strip": (0.022, 0.25, 0.956, top - 0.25)}    # hình phía trên, dải dưới

    def place(rect, stacked):
        """Vị trí từng hình + tỉ lệ in (inch/mm). stacked = xếp các chi tiết chồng theo chiều dọc."""
        x0, y0, aw, ah = rect
        gap = 0.012
        if stacked:
            hs = [p.stock_y * 1.02 for p in cnc]
            k = min(aw * W / max(p.stock_x * 1.02 for p in cnc),
                    (ah - n * title_h - gap * (n - 1)) * H / sum(hs))
            out, y = [], y0 + ah
            for p, hmm in zip(cnc, hs):
                h = hmm * k / H + title_h
                out.append([x0, y - h, aw, h - title_h])
                y -= h + gap
            return k, out
        ws = [p.stock_x * 1.02 for p in cnc]
        k = min((aw - gap * (n - 1)) * W / sum(ws), (ah - title_h) * H / max(p.stock_y * 1.02 for p in cnc))
        out, x = [], x0
        for p, wmm in zip(cnc, ws):
            w = wmm * k / W
            h = p.stock_y * 1.02 * k / H
            out.append([x, y0 + ah - title_h - h, w, h])     # bám sát mép trên
            x += w + gap
        # căn giữa theo chiều ngang phần còn thừa
        extra = (x0 + aw) - (x - gap)
        return k, [[r[0] + extra / 2, r[1], r[2], r[3]] for r in out]

    best = max(((place(layouts[lay], st), lay) for lay in layouts for st in ((False, True) if n > 1 else (False,))),
               key=lambda t: t[0][0])
    (_, rects), lay = best
    use_side = lay == "side"
    for p, r in zip(cnc, rects):
        ax = fig.add_axes(r)
        _draw_part(ax, p, design, board, detail=False)
        ax.set_title(f"{p.part_no} — {p.name} · {p.material} dày {fmt(p.thickness)} · "
                     f"phôi {fmt(p.stock_x)}×{fmt(p.stock_y)}", fontsize=8.5, color=INK, pad=3)

    rows = _bom_rows(design, qty)
    tb = [("Mã đơn", design.order_code), ("Loại jig", jt), ("Bảng mạch", design.board_name or "—"),
          ("Số bộ", str(qty)),
          ("Chi tiết / vật tư", f"{len(design.parts)} chi tiết · {len(design.purchased)} vật tư"),
          ("Ngày", date.today().strftime("%d/%m/%Y"))]
    bottom = min(r[1] for r in rects) - 0.012          # mép dưới của cụm hình
    bom_need = 0.04 + 0.021 * (min(len(rows), 12) + 1)
    if use_side:
        cx, cw = 0.775, 0.205
        if bottom - 0.03 >= min(bom_need, 0.12):         # còn trống dưới hình: đặt BOM vào đó
            _bom_table(fig, [0.022, 0.03, 0.745, bottom - 0.03], rows, narrow=False)
            _notes_box(fig, [cx, 0.29, cw, top - 0.29], design.notes)
        else:
            bom_h = min(0.40, bom_need)                    # bảng co theo số dòng
            _bom_table(fig, [cx, top - bom_h, cw, bom_h], rows, narrow=True)
            _notes_box(fig, [cx, 0.29, cw, top - bom_h - 0.30], design.notes)
        _info_and_title(fig, cx, cx + cw, 0.27, tb, company, f"Trang 1/{n_pages}", design, None, db)
    else:
        hb = max(0.20, bottom - 0.03)                      # dải dưới giãn theo chỗ trống còn lại
        _bom_table(fig, [0.022, 0.03, 0.43, hb], rows, narrow=False)
        _notes_box(fig, [0.465, 0.03, 0.29, hb], design.notes)
        _info_and_title(fig, 0.765, 0.978, 0.03 + hb, tb, company, f"Trang 1/{n_pages}", design, None, db)
    return fig


def _part_page(design: JigDesign, part: JigPart, board, company, page: str, db=None):
    fig = plt.figure(figsize=A3)
    _frame(fig)
    fig.text(0.03, 0.958, f"{part.part_no} — {part.name.upper()}", fontsize=15, weight="bold", color=INK,
             va="top")
    fig.text(0.03, 0.93, f"{part.material} dày {fmt(part.thickness)} mm · Biên chi tiết "
             f"{fmt(round(_bounds(part.outline)[2] - _bounds(part.outline)[0], 2))} × "
             f"{fmt(round(_bounds(part.outline)[3] - _bounds(part.outline)[1], 2))} mm · Phôi "
             f"{fmt(part.stock_x)} × {fmt(part.stock_y)} mm · Hình chiếu bằng nhìn từ mặt TOP (Z0 = mặt trên phôi)",
             fontsize=9.5, color="#55606b", va="top")
    ax = fig.add_axes([0.02, 0.21, 0.72, 0.71])
    _draw_part(ax, part, design, board, detail=True)
    x0, y0, x1, y1 = _bounds(part.outline)
    sx, sy = part.stock_x, part.stock_y
    _dim(ax, (x0, y0), (x1, y0), -0.06 * sy, f"{fmt(round(x1 - x0, 2))}", horizontal=True, fs=9)
    _dim(ax, (x0, y0), (x0, y1), -0.06 * sx, f"{fmt(round(y1 - y0, 2))}", horizontal=False, fs=9)
    _dim(ax, (0, 0), (sx, 0), -0.10 * sy, f"Phôi {fmt(sx)}", horizontal=True, fs=7.5)
    if board is not None and board.outline:
        off = _part_board_offset(design, part)
        bx0 = min(p[0] for p in board.outline) + off[0]
        by0 = min(p[1] for p in board.outline) + off[1]
        bx1 = max(p[0] for p in board.outline) + off[0]
        by1 = max(p[1] for p in board.outline) + off[1]
        _dim(ax, (x0, by1), (bx0, by1), min(y1 + 0.03 * sy, sy * 1.03), f"{fmt(round(bx0 - x0, 2))}", fs=7.5)
        _dim(ax, (x1, y0), (x1, by0), x1 + 0.025 * sx, f"{fmt(round(by0 - y0, 2))}", horizontal=False, fs=7.5)
        _dim(ax, (bx0, by1), (bx1, by1), min(y1 + 0.03 * sy, sy * 1.03), f"PCB {fmt(round(bx1 - bx0, 2))}",
             fs=7.5)
        ax.plot([x0, x1], [(by0 + by1) / 2] * 2, color="#c0392b", lw=0.6, ls=(0, (10, 3, 2, 3)), zorder=11)
        ax.text(x0 - 2, (by0 + by1) / 2, "A", color="#c0392b", fontsize=10, weight="bold", ha="right",
                va="center")
        ax.text(x1 + 2, (by0 + by1) / 2, "A", color="#c0392b", fontsize=10, weight="bold", ha="left",
                va="center")
        y_cut = (by0 + by1) / 2
    else:
        y_cut = (y0 + y1) / 2
    axs = fig.add_axes([0.02, 0.04, 0.72, 0.14])
    _section(axs, part, y_cut)
    ax.apply_aspect()
    pos = ax.get_position()
    axs.set_position([pos.x0, 0.04, pos.width, 0.14])   # cùng tỉ lệ X với hình chiếu bằng

    # chú thích
    axl = fig.add_axes([0.755, 0.40, 0.225, 0.52])
    axl.axis("off")
    axl.set_xlim(0, 1)
    axl.set_ylim(0, 1)
    axl.text(0, 1, "CHÚ THÍCH NGUYÊN CÔNG", fontsize=11, weight="bold", color=INK, va="top")
    leg = _depth_legend(part)
    T = part.thickness
    y = 0.93
    rh = min(0.05, 0.62 / max(1, len(leg)))
    for key, n in leg[:16]:
        st = _legend_patch(key, T)
        axl.add_patch(Rectangle((0, y - rh * 0.8), 0.08, rh * 0.7, fc=st["fc"], ec=st["ec"], hatch=st["hatch"],
                                lw=0.8, ls=st.get("ls", "-")))
        txt, cnt = _legend_text(key, n, T)
        axl.text(0.11, y - rh * 0.45, txt, fontsize=8, color=INK, va="center")
        axl.text(1.0, y - rh * 0.45, f"×{cnt}", fontsize=8, color="#55606b", va="center", ha="right")
        y -= rh
    y -= 0.02
    sym = [(Line2D([0], [0], color=BOARD_C, ls=(0, (6, 3))), "Biên bảng mạch (PCB)"),
           (Patch(fc="#7a7a7a", alpha=0.3), "Linh kiện " + ("mặt trên" if "Tấm ép" in part.name else "mặt dưới")),
           (Line2D([0], [0], color=PIN_C, marker="o", ls="", mfc="white"), "Lỗ chốt/bạc dung sai H7")]
    axl.legend([s for s, _ in sym], [t for _, t in sym], loc="upper left", bbox_to_anchor=(0, y), fontsize=8,
               frameon=False)
    y -= 0.16
    side_notes = [
        "Kích thước mm. Dung sai chung ±0.1 (ISO 2768-m).",
        "Bo góc trong hốc ≥ R" + fmt(design.params.get("pocket_tool_d", 3) / 2)
        + " (dao D" + fmt(design.params.get("pocket_tool_d", 3)) + "); góc ngoài R"
        + fmt(design.params.get("outer_corner_radius", 4)) + ".",
        "Độ sâu đo từ mặt gia công (Z0 mặt trên phôi).",
    ]
    if any(f.side == "bottom" for f in part.features):
        side_notes.append("Có nguyên công mặt dưới: lật phôi, gá lần 2 (tọa độ vẽ nhìn từ mặt trên).")
    if part.notes:
        side_notes.append(part.notes)
    for s in side_notes:
        for ln in textwrap.wrap("• " + s, 58, subsequent_indent="  "):
            axl.text(0, y, ln, fontsize=7.5, color=INK, va="top")
            y -= 0.035
    qty = int(design.params.get("quantity", 1))
    _info_and_title(fig, 0.755, 0.98, 0.36, [
        ("Mã đơn", design.order_code),
        ("Mã chi tiết", part.part_no),
        ("Tên chi tiết", part.name),
        ("Vật liệu", part.material),
        ("Chiều dày", f"{fmt(part.thickness)} mm"),
        ("Số lượng", f"{part.qty}/bộ × {qty} bộ = {part.qty * qty}"),
        ("Ngày", date.today().strftime("%d/%m/%Y")),
    ], company, page, design, part, db)
    return fig


def render_preview(design: JigDesign, board: BoardData | None, out_pdf: Path, out_png: Path | None = None,
                   db=None) -> None:
    """Bản vẽ sơ bộ A3 ngang: trang 1 tổng quan + BOM + khung ghi chú nhỏ, mỗi chi tiết CNC 1 trang,
    trang cuối ghi chú đầy đủ.

    out_png (nếu có) = ảnh trang đầu để xem nhanh trên giao diện.
    db (tùy chọn) để lấy tên công ty (settings 'company_name').
    """
    _setup_font()
    out_pdf = Path(out_pdf)
    out_pdf.parent.mkdir(parents=True, exist_ok=True)
    company = _company(db)
    cnc = [p for p in design.parts if p.make == "cnc"]
    n_pages = 2 + len(cnc)
    with PdfPages(str(out_pdf)) as pdf:
        fig = _overview_page(design, board, company, n_pages, db)
        pdf.savefig(fig)
        if out_png is not None:
            out_png = Path(out_png)
            out_png.parent.mkdir(parents=True, exist_ok=True)
            fig.savefig(str(out_png), dpi=110)
        plt.close(fig)
        for i, p in enumerate(cnc, 2):
            fig = _part_page(design, p, board, company, f"Trang {i}/{n_pages}", db)
            pdf.savefig(fig)
            plt.close(fig)
        fig = _notes_page(design, company, f"Trang {n_pages}/{n_pages}")
        pdf.savefig(fig)
        plt.close(fig)
        info = pdf.infodict()
        info["Title"] = f"Bản vẽ sơ bộ {design.order_code}"
        info["Creator"] = "SMT Jig Manager"


# ================================================================ DXF
_LAYER_COLORS = {"OUTLINE": 7, "THROUGH": 1, "HOLE": 3, "CBORE": 4, "CHAMFER": 6, "SLOT": 30, "TEXT": 2,
                 "ENGRAVE": 5}


def _layer(doc, name: str, color: int | None = None) -> str:
    if name not in doc.layers:
        doc.layers.add(name, color=color if color is not None else _LAYER_COLORS.get(name.split("_")[0], 5))
    return name


def export_part_dxf(part: JigPart, path: Path, design: JigDesign | None = None, db=None,
                    paper: str | None = None, frame: bool | None = None) -> Path:
    """Xuất 1 chi tiết ra DXF R2010, mỗi loại nguyên công 1 layer; độ sâu ghi bằng text.

    Layer: OUTLINE, POCKET_<sâu>, THROUGH, HOLE, CBORE, CHAMFER, SLOT, TEXT, KHUNG (khung tên).
    Feature mặt dưới (trừ CHAMFER) có hậu tố _BOT; tọa độ vẫn nhìn từ mặt trên.
    Có `design` → vẽ khung bản vẽ + khung tên mẫu công ty bao quanh chi tiết (chi tiết vẫn 1:1,
    gốc 0,0 không đổi; khung phóng 1:k nếu chi tiết lớn hơn khổ giấy). paper: 'auto'/A4…A0
    (mặc định theo cài đặt `drawing_paper`); frame=False để tắt khung.
    """
    import ezdxf
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = ezdxf.new("R2010", setup=True)
    doc.header["$INSUNITS"] = 4   # mm
    if "VN" not in doc.styles:
        doc.styles.new("VN", dxfattribs={"font": "arial.ttf"})
    msp = doc.modelspace()
    for name in ("OUTLINE", "THROUGH", "HOLE", "CBORE", "CHAMFER", "SLOT", "TEXT"):
        _layer(doc, name)
    th = 2.0

    def text(s, x, y, layer="TEXT", h=th):
        t = msp.add_text(s, dxfattribs={"layer": layer, "height": h, "style": "VN"})
        t.set_placement((x, y))

    def bot(layer: str, f) -> str:
        return layer + "_BOT" if f.side == "bottom" and layer != "CHAMFER" else layer

    msp.add_lwpolyline(part.outline, close=True, dxfattribs={"layer": "OUTLINE"})
    depths = sorted({f.depth for f in part.features if f.kind == "pocket"})
    for f in part.features:
        if f.kind == "profile":
            continue
        if f.kind == "pocket":
            ci = 1 + (depths.index(f.depth) % 6) + 140
            ln = _layer(doc, bot(f"POCKET_{f.depth:.2f}", f), ci)
            msp.add_lwpolyline(f.polygon, close=True, dxfattribs={"layer": ln})
            cx, cy = _centroid(f.polygon)
            text(f"S{f.depth:.2f}", cx, cy, ln, 1.5)
        elif f.kind == "through_cut":
            ln = _layer(doc, bot("THROUGH", f))
            msp.add_lwpolyline(f.polygon, close=True, dxfattribs={"layer": ln})
            cx, cy = _centroid(f.polygon)
            text("THỦNG", cx, cy, ln, 1.5)
        elif f.kind == "chamfer":
            ln = _layer(doc, "CHAMFER")
            msp.add_lwpolyline(f.polygon, close=True, dxfattribs={"layer": ln})
            x, y = f.polygon[0]
            text(f"VÁT {f.depth:.2f}x45° MẶT DƯỚI", x, y - 2.5, ln, 1.5)
        elif f.kind == "hole":
            ln = _layer(doc, bot("HOLE", f))
            msp.add_circle((f.x, f.y), f.d / 2, dxfattribs={"layer": ln})
            d = "THỦNG" if f.depth >= part.thickness - 1e-6 else f"SÂU {f.depth:.2f}"
            text(f"Ø{fmt(f.d)}{' ' + f.tolerance if f.tolerance else ''} {d}", f.x + f.d / 2 + 0.5,
                 f.y + 0.5, ln, 1.2)
        elif f.kind == "counterbore":
            ln = _layer(doc, bot("CBORE", f))
            msp.add_circle((f.x, f.y), f.d / 2, dxfattribs={"layer": ln})
            text(f"KHOÉT BẬC Ø{fmt(f.d)} SÂU {f.depth:.2f}", f.x + f.d / 2 + 0.5, f.y - 2.0, ln, 1.2)
        elif f.kind == "slot":
            ln = _layer(doc, bot("SLOT", f))
            pts = list(f.polygon)
            closed = len(pts) > 2 and pts[0] == pts[-1]
            if closed:
                pts = pts[:-1]
            pl = msp.add_lwpolyline(pts, close=closed, dxfattribs={"layer": ln})
            pl.dxf.const_width = 0
            x, y = pts[0]
            text(f"RÃNH RỘNG {fmt(f.width)} SÂU {f.depth:.2f}", x, y + 1.5, ln, 1.5)
        elif f.kind == "engrave" and f.text:
            from .engrave import text_strokes
            ln = _layer(doc, "ENGRAVE")
            for st in text_strokes(f.text, f.x, f.y, f.width, f.d):   # font 1 nét: polyline hở
                msp.add_lwpolyline(st, close=False, dxfattribs={"layer": ln})
            text(f"KHẮC 1 NÉT CAO {fmt(f.width)} SÂU {f.depth:.2f}", f.x, f.y - 2.0, ln, 1.2)
    x0, y0, x1, y1 = _bounds(part.outline)
    text(f"{part.part_no} - {part.name}", x0, y1 + 8, h=3.5)
    text(f"{part.material} DÀY {fmt(part.thickness)} - PHÔI {fmt(part.stock_x)}x{fmt(part.stock_y)} - "
         f"SL {part.qty}/BỘ - GỐC (0,0) = GÓC DƯỚI-TRÁI PHÔI, Z0 MẶT TRÊN", x0, y1 + 3, h=2.0)
    if design is not None and frame is not False:
        _add_frame(doc, part, design, db, paper, (x0, y0, x1, y1 + 12))
    doc.saveas(str(path))
    return path


def _setting(db, key: str, default: str) -> str:
    if db is None:
        return default
    try:
        return db.get_setting(key, default) or default
    except Exception:  # noqa: BLE001
        return default


def _add_frame(doc, part: JigPart, design: JigDesign, db, paper: str | None, bbox) -> None:
    from .titleblock import (BORDER, PAPER_SIZES, add_frame_dxf, choose_sheet, load_template, template_path,
                             title_values)
    if _setting(db, "drawing_frame_dxf", "1") in ("0", "false", "False"):
        return
    tpl = load_template(template_path(db))
    x0, y0, x1, y1 = bbox
    name, k = choose_sheet(x1 - x0, y1 - y0, tpl, paper or _setting(db, "drawing_paper", "auto"))
    W, H = PAPER_SIZES[name]
    from .titleblock import drawing_area
    aw, ah = drawing_area(W, H, tpl)
    # tâm vùng vẽ (trên dải khung tên) trùng tâm chi tiết
    cx_area, cy_area = W / 2, H - BORDER - 8 - ah / 2
    origin = ((x0 + x1) / 2 - cx_area * k, (y0 + y1) / 2 - cy_area * k)
    add_frame_dxf(doc, title_values(design, part, db), name, k, origin, tpl)


def _centroid(poly):
    from shapely.geometry import Polygon
    p = Polygon(poly).representative_point()
    return p.x, p.y


def export_design_dxf(design: JigDesign, out_dir: Path, db=None, paper: str | None = None) -> list[Path]:
    """Xuất DXF (có khung tên) cho mọi chi tiết CNC: <out_dir>/<part_no>.dxf."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    return [export_part_dxf(p, out_dir / f"{p.part_no}.dxf", design, db, paper)
            for p in design.parts if p.make == "cnc"]
