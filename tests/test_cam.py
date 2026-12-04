"""Kiểm thử module CAM: chọn dao, đường chạy dao, G-code Fanuc, thời gian, backplot."""
import math
import re

import pytest
from shapely.geometry import Point, Polygon

from smtjig.cam.fanuc import (ascii_text, estimate_part_minutes, fmt, generate_programs,
                              parse_gcode_path, render_backplot, write_programs)
from smtjig.cam.tooling import (cutting_params, largest_fitting_tool, load_material, load_tools,
                                plan_hole, plan_milling_tools)
from smtjig.cam.toolpath import CamOptions, feature_geometry, island_polygon
from smtjig.models import Feature, JigPart

T = 8.0
SX, SY = 200.0, 150.0
ISLAND = [(32, 90), (52, 90), (52, 110), (32, 110)]


def rect(x0, y0, x1, y1):
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def make_part(material="Durostone") -> JigPart:
    feats = [
        Feature("pocket", polygon=rect(15, 15, 60, 50), depth=3),
        Feature("pocket", polygon=[(70, 15), (130, 15), (130, 30), (85, 30), (85, 60), (70, 60)], depth=4),
        Feature("pocket", polygon=island_polygon(rect(15, 70, 70, 130), ISLAND), depth=2.5),
        Feature("through_cut", polygon=rect(150, 20, 165, 32)),          # nhỏ: phay hốc thủng
        Feature("through_cut", polygon=rect(140, 90, 180, 125)),         # lớn: cắt viền + tab
        Feature("hole", x=20, y=138, d=3.3, depth=T),
        Feature("hole", x=100, y=138, d=3.0, depth=T, tolerance="H7"),
        Feature("hole", x=120, y=138, d=8.0, depth=T),                   # không có mũi -> xoắn ốc
        Feature("counterbore", x=20, y=138, d=6.5, depth=3.5),
        Feature("slot", polygon=[(95, 75), (125, 75), (125, 110)], width=4, depth=2),
        Feature("profile", polygon=rect(5, 5, 195, 145)),
        Feature("chamfer", side="bottom", polygon=rect(140, 90, 180, 125), depth=0.5),
        Feature("pocket", side="bottom", polygon=rect(20, 20, 50, 40), depth=1.5),
    ]
    return JigPart("JP-001", "Pallet đế hàn sóng", material, T, SX, SY,
                   outline=rect(5, 5, 195, 145), features=feats)


@pytest.fixture
def programs(db):
    return generate_programs(make_part(), db)


def tool_blocks(gcode: str):
    """[(t_no, text)] cho từng khối dao."""
    parts = re.split(r"(?m)^(?=T\d+ M06$)", gcode)
    out = []
    for p in parts[1:]:
        t = int(re.match(r"T(\d+) M06", p).group(1))
        out.append((t, p))
    return out


# ------------------------------------------------------------------ đơn vị
def test_fmt_numbers():
    assert fmt(10) == "10."
    assert fmt(10.12549) == "10.125"
    assert fmt(-0.0001) == "0."
    assert fmt(-3) == "-3."
    assert fmt(430, 0) == "430."
    assert fmt(0.5) == "0.5"


def test_ascii_text():
    assert ascii_text("Mũi khoan tâm D6 90° (đặc biệt) %") == "MUI KHOAN TAM D6 90 DEG DAC BIET"


def test_cutting_params(db):
    tools = {t.t_no: t for t in load_tools(db)}
    mat = load_material(db, "Durostone")
    p6 = cutting_params(tools[2], mat)
    assert p6.rpm == round(150 * 1000 / (math.pi * 6))
    assert p6.feed == round(0.03 * 2 * p6.rpm)
    assert 0.3 * p6.feed <= p6.plunge <= 0.5 * p6.feed
    assert p6.ap == pytest.approx(3.0)
    p1 = cutting_params(tools[5], mat, max_rpm=12000)
    assert p1.rpm == 12000                        # kẹp max_rpm
    p_o = cutting_params(tools[2], mat, overrides={"feed": 300, "rpm": 99999}, max_rpm=10000)
    assert p_o.feed == 300 and p_o.rpm == 10000


def test_tool_selection(db):
    tools = load_tools(db)
    big = feature_geometry(rect(0, 0, 45, 35))
    assert largest_fitting_tool(big, tools, 3).diameter == 10
    narrow = feature_geometry(rect(0, 0, 40, 5))
    assert largest_fitting_tool(narrow, tools, 3).diameter == 3
    # hốc rộng + kênh hẹp 4 mm: phá thô D10 rồi vét kênh bằng dao nhỏ hơn
    geom = feature_geometry([(0, 0), (40, 0), (40, 30), (24, 30), (24, 50), (20, 50), (20, 30), (0, 30)])
    plan = plan_milling_tools(geom, tools, 3)
    ds = [t.diameter for t, _ in plan.steps]
    assert ds[0] == 10 and ds[-1] <= 3 and len(ds) >= 2
    # chiều dài lưỡi: D2 (6 mm) không dùng cho hốc sâu 8.3
    plan2 = plan_milling_tools(feature_geometry(rect(0, 0, 30, 2.5)), tools, 8.3)
    assert not plan2.steps and plan2.warnings


def test_hole_plans(db):
    tools = load_tools(db)
    hp = plan_hole(3.0, "H7", 8.5, tools)
    assert hp.method == "drill_ream" and hp.drill.diameter == 2.9 and hp.reamer.diameter == 3.0
    hp = plan_hole(5.0, "H7", 8.5, tools)
    assert hp.method == "interp" and hp.warnings
    assert plan_hole(3.3, "", 9.5, tools).method == "drill"
    hp = plan_hole(8.0, "", 9.5, tools)
    assert hp.method == "helical" and hp.endmill.diameter == 6


def test_island_polygon_roundtrip():
    g = feature_geometry(island_polygon(rect(15, 70, 70, 130), ISLAND))
    assert isinstance(g, Polygon) and len(g.interiors) == 1
    assert g.area == pytest.approx(55 * 60 - 20 * 20)


# ------------------------------------------------------------------ chương trình
def test_program_structure(programs, db):
    assert [p.side for p in programs] == ["top", "bottom"]
    assert [p.program_no for p in programs] == [1000, 1001]
    for p in programs:
        g = p.gcode
        lines = g.splitlines()
        assert lines[0] == "%" and lines[-1] == "%"
        assert re.match(rf"^O{p.program_no:04d} \(", lines[1])
        assert "G21 G17 G40 G49 G80 G90" in lines
        assert lines[-2] == "M30" and "G91 G28 Y0." in lines[-6:] and "M05" in lines[-6:]
        assert p.filename == f"O{p.program_no:04d}_JP-001_{p.side.upper()}.NC"
        blocks = tool_blocks(g)
        assert blocks
        for t, text in blocks:
            bl = text.splitlines()
            assert re.match(r"G54 G90 G00 X-?[\d.]+ Y-?[\d.]+ S\d+ M03$", bl[1])
            assert bl[2] == f"G43 H{t} Z50."
            assert bl[3] in ("M07", "M08")
            assert "G80" in bl and "M09" in bl and "G91 G28 Z0." in bl
            assert f"(T{t} H{t} D{t} " in g            # dao có trong header
        # mọi T trong chương trình đều có M06
        ts = set(re.findall(r"(?m)^T(\d+)", g))
        assert ts == {str(t) for t, _ in blocks}
        assert len(p.tools) == len({t for t, _ in blocks})
        assert all(re.match(r"T\d+ \S", s) for s in p.tools)


def test_gcode_ascii_and_number_format(programs):
    for p in programs:
        g = p.gcode
        assert all(ord(c) < 128 for c in g)
        for c in re.findall(r"\(([^)]*)\)", g):
            assert re.fullmatch(r"[A-Z0-9 .,:_/+\-*=]*", c), c
        code = re.sub(r"\([^)]*\)", "", g)
        for w in re.findall(r"\b[XYZIJRQ]-?[\d.]+", code):
            assert "." in w, w
        assert not re.search(r"[XYZIJRQF]-0\.(\s|$)", code)
        assert not re.search(r"[XYZIJRQF]-?\d+\.\d{4,}", code)


def test_coordinates_and_depth_limits(programs, db):
    tools = {t.t_no: t for t in load_tools(db)}
    for p in programs:
        for t, text in tool_blocks(p.gcode):
            tool = tools[t]
            pts = parse_gcode_path(text)
            assert pts
            if "CAT BIEN" not in text:      # profile được phép ra ngoài biên chi tiết
                m = tool.radius + 1.0
                for x, y, z, _ in pts:
                    assert -m <= x <= SX + m and -m <= y <= SY + m, (t, x, y)
            limit = -(T + 0.5)
            if tool.kind == "drill":        # khoan thủng: cộng chiều dài mũi nhọn 118 độ
                limit -= 0.3 * tool.diameter
            assert min(q[2] for q in pts) >= limit - 1e-6, t


def test_safe_rapids(programs):
    opts = CamOptions()
    for p in programs:
        pts = parse_gcode_path(p.gcode)
        for a, b in zip(pts, pts[1:]):
            if not b[3]:
                continue
            moved_xy = math.hypot(b[0] - a[0], b[1] - a[1]) > 1e-6
            if moved_xy:     # chạy nhanh XY chỉ ở Z an toàn
                assert a[2] >= opts.clear_z - 1e-6 and b[2] >= opts.clear_z - 1e-6, (a, b)
            if b[2] < a[2] - 1e-6:     # chạy nhanh xuống không quá mặt R
                assert b[2] >= opts.r_plane - 1e-6, (a, b)


def test_no_plunge_with_endmill(programs, db):
    """Dao phay không cắm thẳng xuống vật liệu sâu hơn 0.2 mm dưới mặt phôi (trừ cột đã phá)."""
    tools = {t.t_no: t for t in load_tools(db)}
    for p in programs:
        for t, text in tool_blocks(p.gcode):
            if tools[t].kind != "endmill":
                continue
            pts = parse_gcode_path(text)
            first_cut = True
            for a, b in zip(pts, pts[1:]):
                if b[3]:
                    continue
                vertical = math.hypot(b[0] - a[0], b[1] - a[1]) < 1e-6 and b[2] < a[2]
                if vertical and first_cut and a[2] >= 0:
                    assert b[2] >= 0.2 - 1e-6, (t, a, b)  # lần đầu: chỉ xuống tới Z0.2
                if not b[3] and b[2] < 0:
                    first_cut = False


def test_island_not_cut(programs):
    island = Polygon(ISLAND)
    pts = parse_gcode_path(programs[0].gcode)
    for x, y, z, rapid in pts:
        if not rapid and z < -0.01:
            # tâm dao (dao nhỏ nhất D3 ở hốc này) phải cách island >= R1.5
            assert island.distance(Point(x, y)) >= 1.5 - 0.02, (x, y, z)


def test_bottom_setup(programs):
    top, bottom = programs
    assert "LAT PHOI QUANH TRUC X" in bottom.gcode and "LAT PHOI" not in top.gcode
    assert "CAT BIEN" in bottom.gcode and "CAT BIEN" not in top.gcode   # profile ở lần gá cuối
    # pocket mặt dưới (20..50, 20..40) -> y' = 150 - y: 110..130
    cut = [(x, y) for x, y, z, r in parse_gcode_path(bottom.gcode) if not r and -1.6 < z < -1.4]
    assert cut and all(105 <= y <= 135 for x, y in cut if 20 <= x <= 50)


def test_cycles_and_arcs(programs):
    top = programs[0].gcode
    assert re.search(r"G98 G81 .*Z-\d.*R2\. F", top)          # khoan thường
    assert re.search(r"G98 G83 .*R2\. Q[\d.]+ F", top)          # khoan sâu (D2.9 > 3D)
    assert re.search(r"G98 G85 .*R2\. F", top)                  # doa H7
    assert re.search(r"(?m)^G03 X[\d.]+ Y[\d.]+ Z-[\d.]+ I-?[\d.]+ J-?[\d.]+", top)  # xoắn ốc
    assert "M07" in top                                         # Durostone: thổi khí


def test_times(programs, db):
    for p in programs:
        assert 0.5 < p.cut_minutes < 120
        n_tools = len(p.tools)
        assert 15 <= p.setup_minutes <= 15 + 5 * n_tools
    total = estimate_part_minutes(make_part(), db)
    assert total == pytest.approx(sum(p.total_minutes for p in programs), rel=1e-6)
    assert 30 < total < 300


def test_material_coolant_and_machine_warning(db):
    part = make_part("Nhôm 6061")
    progs = generate_programs(part, db, program_no_start=2000,
                              machine={"travel_x": 150, "travel_y": 100, "travel_z": 400, "max_rpm": 10000})
    assert progs[0].program_no == 2000
    assert "M08" in progs[0].gcode
    assert any("hành trình" in w for w in progs[0].warnings)
    assert max(int(s) for s in re.findall(r"S(\d+) M03", progs[0].gcode)) <= 10000


def test_write_and_backplot(programs, tmp_path):
    paths = write_programs(programs, tmp_path / "nc")
    assert [p.name for p in paths] == ["O1000_JP-001_TOP.NC", "O1001_JP-001_BOTTOM.NC"]
    raw = paths[0].read_bytes()
    assert b"\r\n" in raw and raw.count(b"\n") == raw.count(b"\r\n")
    raw.decode("ascii")
    for p in programs:
        png = render_backplot(p.gcode, tmp_path / f"{p.side}.png", SX, SY, p.filename)
        assert png.exists() and png.stat().st_size > 10000


def test_parse_arc():
    g = "%\nO1\nG00 X10. Y0. Z5.\nG01 Z-1. F100.\nG03 X-10. Y0. I-10. J0.\nG00 Z5.\n%\n"
    pts = parse_gcode_path(g)
    assert any(abs(y - 10) < 0.1 for x, y, z, r in pts)     # cung CCW đi qua đỉnh trên
    assert pts[-1][3] is True
