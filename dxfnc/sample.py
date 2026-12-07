"""Bản vẽ DXF mẫu (giống cách vẽ của xưởng) — dùng cho selftest và test."""
from __future__ import annotations

from pathlib import Path


def make_sample_dxf(path) -> Path:
    import ezdxf
    doc = ezdxf.new("R2010")
    for name, col in (("91", 1), ("6", 6), ("刻字", 11), ("84", 4), ("khung bv", 7)):
        doc.layers.add(name, color=col)
    m = doc.modelspace()
    X0, Y0 = 1000.0, -500.0            # chi tiết nằm lệch xa gốc như bản vẽ thật
    W, H, R = 200.0, 120.0, 4.0
    # biên ngoài bo R4, có hốc khuyết 30x15 ở cạnh dưới (góc lõm bo R4)
    pts = [(X0 + R, Y0, 0), (X0 + 60, Y0, 0), (X0 + 60, Y0 + 15 - R, -0.41421356),
           (X0 + 60 + R, Y0 + 15, 0), (X0 + 90 - R, Y0 + 15, -0.41421356), (X0 + 90, Y0 + 15 - R, 0),
           (X0 + 90, Y0, 0), (X0 + W - R, Y0, 0.41421356), (X0 + W, Y0 + R, 0),
           (X0 + W, Y0 + H - R, 0.41421356), (X0 + W - R, Y0 + H, 0), (X0 + R, Y0 + H, 0.41421356),
           (X0, Y0 + H - R, 0), (X0, Y0 + R, 0.41421356)]
    m.add_lwpolyline(pts, format="xyb", close=True, dxfattribs={"layer": "91"})
    # hốc thủng hình chữ nhật bên trong (vẽ bằng LINE rời)
    a, b, c, d = (X0 + 120, Y0 + 40), (X0 + 170, Y0 + 40), (X0 + 170, Y0 + 80), (X0 + 120, Y0 + 80)
    for p, q in ((a, b), (b, c), (c, d), (d, a)):
        m.add_line(p, q, dxfattribs={"layer": "91"})
    m.add_circle((X0 + 100, Y0 + 100), 2.0, dxfattribs={"layer": "91"})      # lỗ Ø4 trên layer biên
    for x, y in ((10, 10), (190, 10), (10, 110), (190, 110)):
        m.add_circle((X0 + x, Y0 + y), 3.0, dxfattribs={"layer": "6"})        # lỗ Ø6
    # nét khắc: chữ "L" + vòng tròn nhỏ + nét trùng
    m.add_line((X0 + 20, Y0 + 60), (X0 + 20, Y0 + 80), dxfattribs={"layer": "刻字"})
    m.add_line((X0 + 20, Y0 + 60), (X0 + 32, Y0 + 60), dxfattribs={"layer": "刻字"})
    m.add_line((X0 + 32, Y0 + 60), (X0 + 20, Y0 + 60), dxfattribs={"layer": "刻字"})
    m.add_circle((X0 + 50, Y0 + 70), 0.381, dxfattribs={"layer": "刻字"})
    m.add_arc((X0 + 70, Y0 + 70), 5, 0, 180, dxfattribs={"layer": "刻字"})
    m.add_line((X0 - 50, Y0 - 50), (X0 - 10, Y0 - 50), dxfattribs={"layer": "刻字"})  # ngoài chi tiết
    # khung bản vẽ + kích thước + chữ
    m.add_lwpolyline([(X0 - 100, Y0 - 100), (X0 + 400, Y0 - 100), (X0 + 400, Y0 + 250), (X0 - 100, Y0 + 250)],
                     close=True, dxfattribs={"layer": "khung bv"})
    m.add_mtext("KTD-MAU", dxfattribs={"layer": "khung bv", "insert": (X0 + 300, Y0 - 80)})
    m.add_text("MIKA 3mm", dxfattribs={"layer": "0", "insert": (X0 + 250, Y0 - 60)})
    m.add_line((X0 + 250, Y0 - 70), (X0 + 380, Y0 - 70), dxfattribs={"layer": "0"})     # nét khung lớp 0
    dim = m.add_linear_dim(base=(X0, Y0 - 20), p1=(X0, Y0), p2=(X0 + W, Y0), dxfattribs={"layer": "84"})
    dim.render()
    path = Path(path)
    doc.saveas(path)
    return path
