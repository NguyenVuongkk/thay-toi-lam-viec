"""Test phần mềm riêng DXF to NC (dxfnc)."""
import math
import re

import pytest

from dxfnc import core
from dxfnc.geom import Seg, arc_from_bulge, chain_segments, loop_area, offset_loop, reverse_loop
from dxfnc.sample import make_sample_dxf


def _rect(w, h):
    p = [(0, 0), (w, 0), (w, h), (0, h)]
    return [Seg("L", p[i], p[(i + 1) % 4]) for i in range(4)]


def test_fmt_kieu_mastercam():
    assert core.fmt(1) == "1."
    assert core.fmt(0.2) == ".2"
    assert core.fmt(-0.15) == "-.15"
    assert core.fmt(403.5) == "403.5"
    assert core.fmt(0) == "0."
    assert core.fmt(-2.7) == "-2.7"


def test_bulge_cung_90_do():
    s = arc_from_bulge((0, 0), (1, 1), math.tan(math.pi / 8))
    assert s.kind == "A" and s.ccw
    assert s.r == pytest.approx(1.0)
    assert s.c == pytest.approx((0, 1))
    assert arc_from_bulge((0, 0), (1, 0), 2.4e99).kind == "L"   # bulge rác -> thẳng


def test_bu_dao_bien_ngoai_va_trong():
    cw = reverse_loop(_rect(100, 50))           # biên ngoài chạy CW -> dao ra ngoài
    path, w = offset_loop(cw, 3)
    xs = [q for s in path for q in (s.p0[0], s.p1[0])]
    ys = [q for s in path for q in (s.p0[1], s.p1[1])]
    assert min(xs) == pytest.approx(-3) and max(xs) == pytest.approx(103)
    assert min(ys) == pytest.approx(-3) and max(ys) == pytest.approx(53)
    assert sum(1 for s in path if s.kind == "A") == 4          # góc lồi -> cung R3
    assert loop_area(path) < 0 and not w
    inner, _ = offset_loop(_rect(100, 50), 3)                   # hốc trong chạy CCW -> dao vào trong
    assert abs(loop_area(inner)) == pytest.approx(94 * 44)


def test_noi_chuoi():
    segs = [Seg("L", (0, 0), (1, 0)), Seg("L", (1, 1), (1, 0)), Seg("L", (5, 5), (6, 5))]
    ch = chain_segments(segs)
    assert sorted(len(c) for c, _ in ch) == [1, 2]


def test_mau_day_du(tmp_path):
    dxf = make_sample_dxf(tmp_path / "mau.dxf")
    data = core.read_dxf(dxf)
    ops = {n: li.op for n, li in data.layers.items()}
    assert ops["91"] == core.OP_CUT and ops["6"] == core.OP_DRILL and ops["刻字"] == core.OP_ENGRAVE
    assert ops["khung bv"] == core.OP_IGNORE and ops["84"] == core.OP_IGNORE
    p = core.Params()
    prog = core.plan(data, p)
    assert prog.size == pytest.approx((200, 120))
    kinds = [o.kind for o in prog.ops]
    assert kinds == ["drill", "engrave", "cut"]                 # lỗ -> khắc -> cắt biên cuối
    drill = prog.ops[0]
    assert drill.count == 5 and drill.tool.no == 3              # 4 lỗ Ø6 + lỗ Ø4 trên layer biên
    assert prog.ops[2].count == 2                               # biên ngoài + hốc chữ nhật
    assert any("ngoài biên" in w for w in prog.warnings)        # nét khắc ngoài chi tiết bị bỏ
    assert any("trùng" in w for w in prog.warnings)
    nc = core.write_nc(prog, p, "mau.dxf")
    assert nc.startswith("%\n(DATE=") and nc.rstrip().endswith("M30\n%")
    assert "( T3 | 3 FLAT ENDMILL | H3 )" in nc and "( T9 | 3 CHAMFER MILL | H9 )" in nc
    assert "MATERIAL - ACRYLIC 3MM" in nc
    zs = [float(z) for z in re.findall(r"Z(-?[\d.]+)", nc)]
    assert min(zs) == pytest.approx(-2.7)                       # 3 - da 0.3
    assert "Z-.1 F600." in nc                                   # khắc
    assert nc.count("M6") == 3 and nc.count("M01") == 2
    # mọi tọa độ dương: gốc G54 lùi 10 mm khỏi góc dưới-trái
    xs = [float(x) for x in re.findall(r"\bX(-?[\d.]+)", nc)]
    assert min(xs) >= 0
    for line in nc.splitlines():                                # comment chỉ ASCII in hoa
        for c in re.findall(r"\(([^)]*)\)", line):
            assert c == c.upper() and c.isascii()


def test_goc_lom_nho_tu_ha_dao(tmp_path):
    dxf = make_sample_dxf(tmp_path / "mau.dxf")
    data = core.read_dxf(dxf)
    p = core.Params(tools=[core.Tool(1, "flat", 10, 9000, 2000, 1000), core.Tool(3, "flat", 3),
                           core.Tool(9, "chamfer", 3)])
    prog = core.plan(data, p)
    cut = prog.ops[-1]
    assert cut.tool.no == 3 and any("tự đổi" in w for w in prog.warnings)


def test_cli_convert(tmp_path, monkeypatch):
    monkeypatch.setenv("DXFNC_DATA", str(tmp_path / "cfg"))
    dxf = make_sample_dxf(tmp_path / "abc.dxf")
    out, prog = core.convert(dxf)
    assert out.name == "TOP-abc.NC" and out.exists() and prog.ops
    p = core.Params(skin=0, layer_ops={"刻字": core.OP_IGNORE})
    core.save_params(p)
    assert core.load_params().layer_ops == {"刻字": core.OP_IGNORE}
    _, prog2 = core.convert(dxf, tmp_path / "x.NC")
    assert [o.kind for o in prog2.ops] == ["drill", "cut"]


def test_giao_dien(tmp_path, monkeypatch):
    monkeypatch.setenv("DXFNC_DATA", str(tmp_path / "cfg"))
    from PySide6.QtWidgets import QApplication
    from dxfnc.app import MainWindow
    app = QApplication.instance() or QApplication([])
    dxf = make_sample_dxf(tmp_path / "mau.dxf")
    w = MainWindow()
    w.show()
    w.load(str(dxf))
    w.wait_idle()
    w.wait_idle()
    assert w.prog and len(w.prog.ops) == 3 and w.b_save.isEnabled()
    assert w.tbl_layers.rowCount() == len(w.data.layers)
    w.write_to(tmp_path / "out.NC")
    assert (tmp_path / "out.NC").read_text().count("M30") == 1
    app.processEvents()
    w.close()
