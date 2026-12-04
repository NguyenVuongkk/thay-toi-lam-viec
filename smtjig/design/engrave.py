"""Chữ khắc trên jig: chuyển chuỗi ký tự thành các đường viền (mm) để vẽ / xuất DXF / chạy dao CNC.

Dùng nét viền chữ của font DejaVu Sans Bold (có sẵn trong matplotlib) — khắc theo viền bằng dao vát/mũi
khoan định tâm. Chữ khắc chỉ nên dùng ASCII in hoa (mã chi tiết, mã đơn).
"""
from __future__ import annotations

from functools import lru_cache

ENGRAVE_MIN_HEIGHT = 4.5   # mm — chiều cao chữ khắc tối thiểu (yêu cầu xưởng)

_FONT = None


def _font():
    global _FONT
    if _FONT is None:
        from matplotlib.font_manager import FontProperties
        _FONT = FontProperties(family="DejaVu Sans", weight="bold")
    return _FONT


@lru_cache(maxsize=256)
def _unit_rings(text: str) -> tuple[tuple[tuple[tuple[float, float], ...], ...], float, float]:
    """Viền chữ chuẩn hóa: chiều cao chữ hoa = 1, gốc (0,0) ở góc dưới-trái. Trả (rings, rộng, cao)."""
    from matplotlib.textpath import TextPath
    tp = TextPath((0, 0), text, size=1.0, prop=_font())
    cap = TextPath((0, 0), "H", size=1.0, prop=_font()).get_extents()
    k = 1.0 / max(cap.height, 1e-9)
    polys = tp.to_polygons(closed_only=True)
    if not polys:
        return (), 0.0, 0.0
    xs = [p[0] for poly in polys for p in poly]
    ys = [p[1] for poly in polys for p in poly]
    x0, y0 = min(xs), min(ys)
    rings = tuple(tuple(((x - x0) * k, (y - y0) * k) for x, y in poly) for poly in polys if len(poly) >= 3)
    return rings, (max(xs) - x0) * k, (max(ys) - y0) * k


def text_size(text: str, height: float) -> tuple[float, float]:
    """(rộng, cao) khung bao chuỗi khắc với chiều cao chữ hoa `height` mm."""
    _, w, h = _unit_rings(text)
    return float(w * height), float(h * height)


def text_rings(text: str, x: float, y: float, height: float) -> list[list[tuple[float, float]]]:
    """Các vòng viền chữ (mm), góc dưới-trái khung bao tại (x, y)."""
    rings, _, _ = _unit_rings(text)
    return [[(round(x + px * height, 4), round(y + py * height, 4)) for px, py in r] for r in rings]
