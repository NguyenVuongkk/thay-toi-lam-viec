"""Kiểm thử module thiết kế jig (smtjig.design) với bảng mạch dựng tay."""
from __future__ import annotations

import pytest
from shapely.geometry import LineString, Point, Polygon

from smtjig.models import JIG_TYPES, BoardData, Component, Hole, JigDesign


def make_board() -> BoardData:
    """Bảng 120x80, linh kiện 2 mặt, 4 lỗ NPTH D3.2 góc, 2 lỗ định vị D2.0, header 1x6 + tụ hóa cắm."""
    holes = [Hole(4, 4, 3.2, False), Hole(116, 4, 3.2, False), Hole(116, 76, 3.2, False), Hole(4, 76, 3.2, False),
             Hole(10, 70, 2.0, False), Hole(110, 10, 2.0, False)]
    # header J1 1x6 P2.54 tại y=40, x=20..32.7
    holes += [Hole(20 + 2.54 * i, 40, 1.0, True) for i in range(6)]
    # tụ hóa C10 D8 P3.5
    holes += [Hole(58.25, 58, 0.9, True), Hole(61.75, 58, 0.9, True)]
    # via
    holes += [Hole(30, 20, 0.3, True), Hole(70, 30, 0.3, True)]

    def C(ref, pkg, x, y, L, W, H, side="top", rot=0.0, tht=False):
        return Component(ref=ref, package=pkg, x=x, y=y, rotation=rot, side=side, length=L, width=W,
                         height=H, is_tht=tht, dims_source="manual")

    comps = [
        # THT mặt trên
        C("J1", "HDR-1x6-P2.54", 26.35, 40, 15.24, 2.54, 8.5, tht=True),
        C("C10", "CAP-EL-D8", 60, 58, 8, 8, 11.5, tht=True),
        # SMD mặt trên
        C("U1", "QFP-64", 85, 40, 14, 14, 1.6),
        C("J2", "USB-MICRO", 112, 40, 7.5, 6, 3.0, rot=90),
        C("U2", "SOIC-8", 45, 25, 5, 4, 1.75),
        C("C1", "0603", 40, 60, 1.6, 0.8, 0.9),
        C("C2", "0603", 43, 60, 1.6, 0.8, 0.9),
        C("R1", "0805", 70, 20, 2.0, 1.25, 0.6),
        C("D1", "SOD-123", 95, 65, 3.7, 1.6, 1.2, rot=45),
        C("Y1", "HC49-SMD", 70, 70, 11.5, 4.7, 4.2),
        # SMD mặt dưới
        C("R10", "0603", 26, 37, 1.6, 0.8, 0.5, side="bottom"),        # sát chân J1 → cảnh báo
        C("R11", "0603", 50, 30, 1.6, 0.8, 0.5, side="bottom"),
        C("R12", "0603", 50.0, 32.4, 1.6, 0.8, 0.5, side="bottom"),      # sát R11 → gộp hốc
        C("U10", "SOIC-8", 80, 25, 5, 4, 1.75, side="bottom"),
        C("Q10", "SOT-23", 90, 55, 3, 1.4, 1.1, side="bottom", rot=90),
        C("C20", "CAP-EL-SMD-6.3", 95, 30, 6.6, 6.6, 5.4, side="bottom"),  # cao → khoét thủng pallet
        C("C21", "0805", 30, 65, 2.0, 1.25, 1.25, side="bottom"),
        C("L10", "IND-4x4", 75, 50, 4, 4, 3.0, side="bottom"),
        C("U11", "SOT-223", 40, 15, 6.5, 3.5, 1.8, side="bottom", rot=30),
        C("D10", "SMA", 100, 65, 4.3, 2.6, 2.3, side="bottom"),
    ]
    return BoardData(name="TEST-BOARD-120x80", outline=[(0, 0), (120, 0), (120, 80), (0, 80)], thickness=1.6,
                     holes=holes, components=comps)


def feat_geom(f):
    if f.kind in ("hole", "counterbore"):
        return Point(f.x, f.y).buffer(f.d / 2)
    if f.kind == "slot":
        return LineString(f.polygon).buffer(f.width / 2)
    return Polygon(f.polygon)


@pytest.fixture(scope="module")
def board():
    return make_board()


@pytest.mark.parametrize("jig_type", list(JIG_TYPES))
def test_generate_each_type(board, jig_type):
    from smtjig.design.generator import generate_design
    d = generate_design(board, jig_type, "DH-2612-001", quantity=3,
                        params={"top_plate": True} if jig_type == "assembly_jig" else {"steel_cover": True})
    assert d.params["quantity"] == 3
    cnc = [p for p in d.parts if p.make == "cnc"]
    assert cnc, "phải có ít nhất 1 chi tiết CNC"
    assert cnc[0].part_no == "DH-2612-001-01"
    for p in cnc:
        assert p.stock_x > 0 and p.stock_y > 0 and p.thickness > 0
        ol = Polygon(p.outline)
        assert ol.is_valid
        x0, y0, x1, y1 = ol.bounds
        assert x0 >= 0 and y0 >= 0 and x1 <= p.stock_x + 1e-6 and y1 <= p.stock_y + 1e-6
        tol = ol.buffer(0.05)
        for f in p.features:
            assert f.kind in ("pocket", "through_cut", "profile", "hole", "counterbore", "chamfer", "slot",
                              "engrave")
            if f.kind == "engrave":
                assert f.text or len(f.polygon) >= 3
                continue
            if f.role == "rail":      # bậc ray chạy dao lố ra ngoài biên, vẫn trong phôi
                assert Polygon(f.polygon).within(Polygon([(0, 0), (p.stock_x, 0), (p.stock_x, p.stock_y),
                                                          (0, p.stock_y)]))
                continue
            assert tol.contains(feat_geom(f)), f"{p.part_no} {f.kind} {f.note} vượt biên"
            if f.kind in ("pocket", "counterbore", "slot", "chamfer"):
                assert 0 < f.depth < p.thickness, f"{f.kind} {f.note} sâu {f.depth}"
            if f.kind in ("through_cut", "profile"):
                assert f.depth >= p.thickness
            if f.kind in ("pocket", "through_cut", "chamfer", "profile"):
                assert len(f.polygon) >= 3 and Polygon(f.polygon).is_valid
        assert any(f.kind == "profile" for f in p.features)
    base = cnc[0]
    pins = [f for f in base.features if f.kind == "hole" and f.tolerance == "H7"]
    if jig_type == "smt_carrier":        # carrier SMT mặc định định vị bằng hốc hạ PCB, không chốt
        return
    assert len(pins) >= 2, "thiếu lỗ chốt định vị H7"
    # vật tư
    codes = [it.code for it in d.purchased]
    assert any(c.startswith("PL-") for c in codes)
    assert any(c.startswith("PIN-D1.95-L") for c in codes)   # pins_make mặc định = purchase
    assert d.assembly_minutes > 0
    assert d.notes
    # json khứ hồi
    d2 = JigDesign.from_json(d.to_json())
    assert len(d2.parts) == len(d.parts)


def test_wave_pallet_specifics(board):
    from smtjig.design.generator import generate_design
    d = generate_design(board, "wave_pallet", "DH-W", params={"steel_cover": True})
    p = d.parts[0]
    assert p.material == "Durostone" and p.thickness == 8
    kinds = {f.kind for f in p.features}
    assert {"through_cut", "chamfer", "pocket", "hole"} <= kinds
    assert all(f.side == "bottom" for f in p.features if f.kind == "chamfer")
    # chân header J1 (xa R10) nằm trong cửa sổ hàn; chân sát R10 bị thu hẹp + cảnh báo
    wins = [Polygon(f.polygon) for f in p.features if f.kind == "through_cut" and "hàn" in f.note]
    ox, oy = d.params["board_offset"]
    for i in (0, 4, 5):
        pt = Point(20 + 2.54 * i + ox, 40 + oy)
        assert any(w.contains(pt) for w in wins)
    # vùng ray: không feature nào (trừ profile) trong 6mm mép Y
    sa = d.params["stock_allowance"]
    ph = p.stock_y - 2 * sa
    for f in p.features:
        if f.kind == "profile":
            continue
        g = feat_geom(f)
        assert g.bounds[1] >= sa + 6 - 1e-6 and g.bounds[3] <= sa + ph - 6 + 1e-6, f.note
    text = "\n".join(d.notes)
    assert "R10" in text and "bóng" in text            # SMD sát chân THT
    assert "C20" in text                               # linh kiện cao → khoét thủng
    assert any(it.category == "clamp" for it in d.purchased)


def test_router_fixture_slot(board):
    from smtjig.design.generator import generate_design
    d = generate_design(board, "router_fixture", "DH-R")
    base = d.parts[0]
    slots = [f for f in base.features if f.kind == "slot"]
    assert slots and slots[0].width == pytest.approx(3.0)
    assert 3 <= slots[0].depth <= 5
    assert slots[0].polygon[0] == slots[0].polygon[-1]   # khép kín
    names = [p.name for p in d.parts]
    assert any("Tấm ép" in n for n in names)
    top = next(p for p in d.parts if "Tấm ép" in p.name)
    assert any(f.kind == "through_cut" for f in top.features)
    assert any(f.tolerance == "H7" for f in top.features)       # lỗ bạc
    assert any(it.category == "bushing" for it in d.purchased)


def test_print_support_thickness(board):
    from smtjig.design.generator import generate_design
    d = generate_design(board, "print_support", "DH-P", params={"vacuum_holes": True})
    p = d.parts[0]
    assert p.material == "Nhôm 6061"
    assert p.thickness >= 5.4 + 0.5 + 5.0
    assert any("chân không" in f.note for f in p.features)


def test_pins_lathe_with_db(board, db):
    from smtjig.design.generator import generate_design
    db.set_setting("pins_make", "lathe")
    d = generate_design(board, "assembly_jig", "DH-A", db=db)
    lathe = [p for p in d.parts if p.make == "lathe"]
    assert lathe and all(p.material == "SUS304" for p in lathe)
    assert not any(it.category == "pin" for it in d.purchased)
    base = d.parts[0]
    assert any(f.kind == "counterbore" for f in base.features)


def test_render_and_dxf(board, tmp_path, db):
    import ezdxf
    from smtjig.design.drawing import export_design_dxf, render_preview
    from smtjig.design.generator import generate_design
    for jt in JIG_TYPES:
        d = generate_design(board, jt, f"DH-{jt[:3].upper()}", db=db)
        pdf, png = tmp_path / f"{jt}.pdf", tmp_path / f"{jt}.png"
        render_preview(d, board, pdf, png, db=db)
        assert pdf.stat().st_size > 5000 and png.stat().st_size > 5000
        paths = export_design_dxf(d, tmp_path / jt)
        assert len(paths) == len([p for p in d.parts if p.make == "cnc"])
        for path in paths:
            doc = ezdxf.readfile(path)
            layers = {l.dxf.name for l in doc.layers}
            assert any(n.startswith("phoi day") for n in layers) and "khung bv" in layers
            assert len(doc.modelspace()) > 3


@pytest.mark.parametrize("jig_type", ["wave_pallet", "reflow_carrier", "print_support"])
def test_smt_plate_only_without_steel_cover(board, jig_type):
    """Jig SMT không yêu cầu tấm thép: chỉ có tấm chính, vật tư mua chỉ là phôi tấm."""
    from smtjig.design.generator import generate_design
    d = generate_design(board, jig_type, "DH-P")
    assert len(d.parts) == 1 and d.parts[0].make == "cnc"
    assert {it.category for it in d.purchased} == {"raw_plate"}
    assert not [f for f in d.parts[0].features if f.tolerance == "H7"]


def test_engrave_min_height(board):
    """Chữ khắc mã chi tiết: cao ≥ 4.5 mm kể cả khi tham số nhập nhỏ hơn; có G-code khắc."""
    from smtjig.design.engrave import ENGRAVE_MIN_HEIGHT
    from smtjig.design.generator import generate_design
    d = generate_design(board, "reflow_carrier", "DH-E", params={"engrave_height": 2.0})
    eng = [f for p in d.parts for f in p.features if f.kind == "engrave"]
    assert eng and all(f.width >= ENGRAVE_MIN_HEIGHT for f in eng)
    assert eng[0].text == d.parts[0].part_no


def test_engrave_single_stroke():
    """Font 1 nét: mọi ký tự của mã chi tiết đều có nét; nét là đường hở (không phải viền kín)."""
    from smtjig.design.engrave import GLYPHS, text_size, text_strokes
    for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-":
        assert c == " " or GLYPHS[c], c
    st = text_strokes("H", 0, 0, 6.0)
    assert len(st) == 3 and all(s[0] != s[-1] for s in st)
    w, h = text_size("DH-2612-001-01", 4.5)
    assert h == 4.5 and w > 0
def test_smt_carrier_customer_rules(board, tmp_path):
    """Carrier SMT theo yêu cầu khách: kích thước jig cố định, ray mặt sau 10×2, hốc hạ PCB sâu
    PCB−0.1, khoét thủng có gân, khắc chữ, DXF theo quy ước layer/màu."""
    import ezdxf
    from smtjig.design.drawing import export_design_dxf
    from smtjig.design.generator import generate_design
    P = {"material": "Durostone", "thickness": 5, "jig_w": 260, "jig_h": 220, "engrave_code": "IM19855",
         "jig_name": "TEST SMT Carrier"}
    b = BoardData.from_dict(board.to_dict())
    b.thickness = 1.0
    d = generate_design(b, "smt_carrier", "KTD-01", quantity=30, params=P)
    p = d.parts[0]
    x0, y0, x1, y1 = Polygon(p.outline).bounds
    assert (round(x1 - x0, 3), round(y1 - y0, 3)) == (260, 220)
    assert p.material == "Durostone" and p.thickness == 5
    seat = [f for f in p.features if f.role == "seat"]
    assert len(seat) == 1 and abs(seat[0].depth - 0.9) < 1e-9
    rail = [f for f in p.features if f.role == "rail"]
    assert rail and all(f.side == "bottom" and abs(f.depth - 3.0) < 1e-9 for f in rail)
    assert any(f.role == "window" for f in p.features)
    texts = [f.text for f in p.features if f.kind == "engrave" and f.text]
    assert "260x220x5mm" in texts and "No: 001" in texts
    assert any(t.startswith("IM19855-") for t in texts)
    # DXF
    paths = export_design_dxf(d, tmp_path, info={"company": "X", "designer": "Y"})
    doc = ezdxf.readfile(paths[0])
    col = {l.dxf.name: l.dxf.color for l in doc.layers}
    assert col["phoi day 5"] == 1 and col["F0.9"] == 7 and col["B3.0"] == 32 and col["THR"] == 6
    assert col["98"] == 8 and col["DIM"] == 5 and col["cnc khac chu"] == 11
    assert 2 not in col.values()
    # hình 1:1: biên jig trong DXF đúng 260×220
    ol = [e for e in doc.modelspace().query('LWPOLYLINE[layer=="phoi day 5"]')
          if e.closed and len(e) > 4][0]
    from ezdxf import bbox as _bb
    bb = _bb.extents([ol])
    assert round(bb.size.x, 2) == 260 and round(bb.size.y, 2) == 220


def test_to_bulges_rounded_rect():
    from smtjig.design.dxf_drawing import to_bulges
    from shapely.geometry import box
    g = box(0, 0, 50, 30).buffer(-3).buffer(3, quad_segs=8)
    v = to_bulges(list(g.exterior.coords))
    assert len(v) == 8 and sum(1 for _, _, b in v if abs(b) > 0.1) == 4


def test_smt_carrier_margin_warning_and_a4(board, tmp_path):
    import ezdxf
    from smtjig.design.drawing import export_design_dxf
    from smtjig.design.generator import generate_design
    b = BoardData.from_dict(board.to_dict())
    w, h = b.width, b.height
    d = generate_design(b, "smt_carrier", "KTD-02", params={"jig_w": max(w, h) + 30, "jig_h": min(w, h) + 30})
    assert any("tối thiểu" in n and "lề" in n for n in d.notes)      # lề 15 < 25 mm
    d2 = generate_design(b, "smt_carrier", "KTD-03")                   # tự tính: lề ≥ 25
    p = d2.parts[0]
    assert d2.params["jig_w"] >= max(w, h) + 50 - 1e-6 and d2.params["jig_h"] >= min(w, h) + 50 - 1e-6
    path = export_design_dxf(d2, tmp_path)[0]
    doc = ezdxf.readfile(path)
    fr = [e for e in doc.modelspace().query('LWPOLYLINE[layer=="khung bv"]')][0]
    xs = [q[0] for q in fr.get_points()]
    ys = [q[1] for q in fr.get_points()]
    k = (max(xs) - min(xs)) / 297
    assert abs((max(ys) - min(ys)) / 210 - k) < 1e-6          # khung đúng tỉ lệ A4 ngang
    # chữ kích thước khi in A4 ≥ 3 mm
    assert doc.dimstyles.get("SMTJIG").dxf.dimtxt / k >= 3.0 - 1e-6
    assert p.thickness == 5
