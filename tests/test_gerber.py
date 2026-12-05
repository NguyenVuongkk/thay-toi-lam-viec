"""Test bộ đọc Gerber / Excellon / PnP / BOM và phân tích bảng mạch trên dữ liệu mẫu."""
import importlib.util
import math
import shutil
from pathlib import Path

import pytest

from smtjig.gerber.board import analyze_board, collect_files, identify_layers
from smtjig.gerber.excellon import parse_excellon, parse_excellon_text
from smtjig.gerber.gerber import parse_gerber, parse_gerber_text
from smtjig.gerber.pnp import expand_refs, parse_bom, parse_pnp

ROOT = Path(__file__).resolve().parents[1]
GX, GY = 50.0, 30.0          # gốc Gerber trong file mẫu
PX, PY = 30.0, -100.0        # gốc PnP (lệch có chủ đích)


def _load_maker():
    spec = importlib.util.spec_from_file_location("make_sample", ROOT / "samples" / "make_sample.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def sample(tmp_path_factory):
    d = tmp_path_factory.mktemp("sample")
    mk = _load_maker()
    z = mk.main(d / "demo_board", d / "demo_board.zip")
    return d / "demo_board", z


def _f(sample_dir, suffix):
    return next(p for p in sample_dir.iterdir() if p.name.endswith(suffix))


# ---------------------------------------------------------------- Gerber
def test_outline_gerber(sample):
    L = parse_gerber(_f(sample[0], "Edge_Cuts.gm1"))
    assert L.units == "mm"
    assert L.file_function()[0] == "Profile"
    x0, y0, x1, y1 = L.bbox()
    assert x1 - x0 == pytest.approx(120.1, abs=0.01)   # + bề rộng nét 0.1
    assert y1 - y0 == pytest.approx(80.1, abs=0.01)


def test_paste_flashes_and_macro(sample):
    L = parse_gerber(_f(sample[0], "F_Paste.gtp"))
    assert not L.warnings
    pads = L.to_pads("top")
    assert len(pads) == 6 * 2 + 7 * 2 + 8 + 36 + 3 * 2 + 2 + 2 + 4 + 2 * 2 + 5
    # pad RoundRect của 0402 (macro): 0.59 x 0.64
    p0402 = [p for p in pads if abs(p.x - (GX + 20 - 0.485)) < 1e-6 and abs(p.y - (GY + 60)) < 1e-6]
    assert p0402 and p0402[0].w == pytest.approx(0.59, abs=1e-4) and p0402[0].h == pytest.approx(0.64, abs=1e-4)


def test_gerber_inch_trailing_and_arcs():
    txt = """%FSTAX24Y24*%%MOIN*%%ADD10C,0.010*%%ADD11R,0.05X0.1*%
D10*X0Y0D02*G01X1Y0D01*G75*G03X0Y1I-1J0D01*
D11*X05Y05D03*
G36*X2Y2D02*G01X3Y2D01*X3Y3D01*X2Y3D01*X2Y2D01*G37*M02*"""
    L = parse_gerber_text(txt)
    assert L.units == "inch"
    # T (bỏ số 0 cuối), định dạng 2.4: "05" = 05.0000 inch, "1" = 10.0000 inch
    f = L.flashes[0]
    assert f.x == pytest.approx(127.0) and f.w == pytest.approx(1.27) and f.h == pytest.approx(2.54)
    d = L.draws[0]
    assert d.points[1] == pytest.approx((254.0, 0.0))
    assert d.points[-1][0] == pytest.approx(0.0, abs=1e-6) and d.points[-1][1] == pytest.approx(254.0)
    # cung 90° bán kính 254 => mọi điểm nằm trên đường tròn
    assert len(d.points) > 5
    assert all(math.hypot(*p) == pytest.approx(254.0, abs=1e-3) for p in d.points[1:])
    assert len(L.regions) == 1 and len(L.regions[0].points) == 4


def test_gerber_garbage_does_not_crash(tmp_path):
    p = tmp_path / "junk.gbr"
    p.write_bytes(b"\x00\x01garbage %FSLAX46Y46*% X12Y*D99* %ADD10Foo,1X2*% D10*X1Y1D03*")
    L = parse_gerber(p)
    assert L.warnings
    assert len(L.flashes) == 1


# ---------------------------------------------------------------- Excellon
def test_excellon_pth_npth(sample):
    pth = parse_excellon(_f(sample[0], "-PTH.drl"))
    npth = parse_excellon(_f(sample[0], "-NPTH.drl"))
    assert len(pth) == 14 and all(h.plated for h in pth)
    assert sorted({round(h.d, 2) for h in pth}) == [0.3, 0.8, 1.0]
    assert len(npth) == 6 and not any(h.plated for h in npth)
    big = [h for h in npth if h.d > 3]
    assert len(big) == 4
    assert min(h.x for h in big) == pytest.approx(GX + 4, abs=0.005)   # INCH LZ 2.4


def test_excellon_slot_and_attr():
    txt = """M48
INCH,TZ
; #@! TA.AperFunction,NonPlated,NPTH,ComponentDrill
T1C0.040
T2C0.020
%
T1
X10000Y10000G85X20000Y10000
T2
X5000Y5000
M30"""
    w = []
    holes = parse_excellon_text(txt, "mixed.drl", w)
    assert any("rãnh" in s for s in w)
    assert holes[-1].plated and holes[-1].x == pytest.approx(12.7)
    assert not holes[0].plated and holes[0].d == pytest.approx(1.016)


# ---------------------------------------------------------------- PnP / BOM
def test_pnp_kicad_csv(sample):
    comps = parse_pnp(_f(sample[0], "all-pos.csv"))
    assert len(comps) == 35
    assert sum(c.side == "bottom" for c in comps) == 10
    r1 = next(c for c in comps if c.ref == "R1")
    assert (r1.x, r1.y, r1.package) == (20 + PX, 60 + PY, "R_0402_1005Metric")


def test_pnp_formats(tmp_path):
    kpos = tmp_path / "board-top.pos"
    kpos.write_text("""### Module positions - created on x ###
## Unit = mm, Angle = deg.
## Side : top
# Ref     Val       Package                PosX       PosY       Rot  Side
C1        100nF     C_0603_1608Metric    10.0000   -5.0000   90.0000  top
U1        MCU       LQFP-48_7x7mm_P0.5mm 20.5000   -7.2500  180.0000  bottom
## End
""")
    c = parse_pnp(kpos)
    assert [x.ref for x in c] == ["C1", "U1"] and c[1].side == "bottom" and c[1].rotation == 180
    alt = tmp_path / "Pick Place for X.txt"
    alt.write_text("""Altium Designer Pick and Place Locations
Units used:  mil

"Designator","Comment","Layer","Footprint","Center-X(mil)","Center-Y(mil)","Rotation","Description"
"R1","10k","TopLayer","0603","1000.00","500.00","90","Res"
"C9","1u","BottomLayer","0805","2000.00","100.00","0","Cap"
""")
    c = parse_pnp(alt)
    assert c[0].x == pytest.approx(25.4) and c[1].side == "bottom" and c[0].package == "0603"
    easy = tmp_path / "PickAndPlace_easyeda.csv"
    easy.write_bytes("Designator\tFootprint\tMid X\tMid Y\tRef X\tRef Y\tPad X\tPad Y\tLayer\tRotation\tComment\n"
                     "R1\tR0603\t12.5mm\t30mm\t0\t0\t0\t0\tB\t270\t10k\n".encode("utf-16"))
    c = parse_pnp(easy)
    assert c[0].x == pytest.approx(12.5) and c[0].side == "bottom" and c[0].rotation == 270
    mnt = tmp_path / "board.mnb"
    mnt.write_text("R1 10.16 20.32 90 10k R0603\nU1 30.00 40.00 0 ATMEGA TQFP32-08\n")
    c = parse_pnp(mnt)
    assert len(c) == 2 and c[0].side == "bottom" and c[1].package == "TQFP32-08"


def test_bom(sample, tmp_path):
    rows = parse_bom(_f(sample[0], "BOM.csv"))
    u1 = next(r for r in rows if "U1" in r["refs"])
    assert u1["part_number"] == "LM358DR"
    assert sum(r["qty"] for r in rows) == 35
    assert expand_refs("C1, C2 C5-C7") == ["C1", "C2", "C5", "C6", "C7"]
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Dự án X"])
    ws.append(["Designator", "Quantity", "Comment", "Footprint", "Manufacturer Part Number"])
    ws.append(["R1,R2", 2, "10k", "0603", "RC0603"])
    p = tmp_path / "bom.xlsx"
    wb.save(p)
    rows = parse_bom(p)
    assert rows == [{"refs": ["R1", "R2"], "value": "10k", "footprint": "0603",
                     "part_number": "RC0603", "qty": 2}]


# ---------------------------------------------------------------- nhận diện + phân tích
def test_collect_and_identify(sample, tmp_path):
    files = collect_files([sample[1]], tmp_path / "work")
    assert len(files) == 9
    roles = {p.name: r for p, r in identify_layers(files).items()}
    assert roles == {
        "demo-Edge_Cuts.gm1": "outline", "demo-F_Paste.gtp": "top_paste",
        "demo-B_Paste.gbp": "bottom_paste", "demo-F_Cu.gtl": "top_copper",
        "demo-B_Cu.gbl": "bottom_copper", "demo-PTH.drl": "drill_pth",
        "demo-NPTH.drl": "drill_npth", "demo-all-pos.csv": "pnp", "demo-BOM.csv": "bom"}


def test_collect_zip_gbk_names_and_bad_member(tmp_path):
    """Zip tạo trên Windows tiếng Trung (tên GBK, không cờ UTF-8) + 1 mục hỏng: vẫn lấy được tên đúng."""
    import zipfile
    zp = tmp_path / "cn.zip"
    g = "%FSLAX46Y46*%%MOMM*%%ADD10C,0.1*%D10*X0Y0D03*M02*"
    names = ("顶层.gbr", "底层丝印.gbr", "Gerber/外形.gbr")
    raw = [n.encode("gbk") for n in names]
    ph = [b"%c" % (65 + i) * len(r) for i, r in enumerate(raw)]       # tên giữ chỗ ASCII cùng độ dài
    with zipfile.ZipFile(zp, "w") as z:
        for x in ph:
            z.writestr(x.decode(), g)
        z.writestr("ok.GTL", g)
    data = zp.read_bytes()
    for r, x in zip(raw, ph):                       # ghi byte GBK thô, không cờ UTF-8 (như WinRAR bản Trung)
        data = data.replace(x, r)
    zp.write_bytes(data)
    files = collect_files([zp], tmp_path / "work")
    names = sorted(p.name for p in files)
    assert names == sorted(["顶层.gbr", "底层丝印.gbr", "外形.gbr", "ok.GTL"])
    # mục hỏng (CRC sai) bị bỏ qua, các file khác vẫn giải nén
    data = bytearray(zp.read_bytes())
    i = data.find(g.encode()) + 5
    data[i] ^= 0xFF
    bad = tmp_path / "bad.zip"
    bad.write_bytes(bytes(data))
    files = collect_files([bad], tmp_path / "work2")
    assert len(files) == 3 and all(p.suffix != ".zip" for p in files)


def test_pnp_bom_cjk_headers(tmp_path):
    """Tiêu đề cột tiếng Trung (UTF-8/GBK) và Nhật (Shift-JIS), giá trị mặt 顶层/底层, 表/裏."""
    a = tmp_path / "a.csv"
    a.write_text("位号,中心X(mm),中心Y(mm),层,旋转角度\nC1,10,20,顶层,90\nR1,12,20,底层,0\n", encoding="utf-8")
    b = tmp_path / "b.csv"
    b.write_bytes("位号,中心X,中心Y,层,角度\nC1,10.0,20.0,T,90\n".encode("gbk"))
    c = tmp_path / "c.csv"
    c.write_bytes("部品記号,X,Y,角度,実装面\nC1,10.0,20.0,90,表\nR1,1,2,0,裏\n".encode("shift_jis"))
    assert [(x.ref, x.x, x.y, x.rotation, x.side) for x in parse_pnp(a)] == \
        [("C1", 10.0, 20.0, 90.0, "top"), ("R1", 12.0, 20.0, 0.0, "bottom")]
    assert [(x.ref, x.x, x.rotation) for x in parse_pnp(b)] == [("C1", 10.0, 90.0)]
    assert [(x.ref, x.side) for x in parse_pnp(c)] == [("C1", "top"), ("R1", "bottom")]
    m = tmp_path / "m.csv"
    m.write_text('序号,位号,型号,封装,数量\n1,"C1,C2",100n,0603,2\n', encoding="utf-8")
    assert parse_bom(m) == [{"refs": ["C1", "C2"], "value": "100n", "footprint": "0603", "part_number": "", "qty": 2}]
    w = tmp_path / "w.csv"         # cp1252 (µ) không bị đọc nhầm thành GBK
    w.write_bytes("Designator,Comment,Footprint,Quantity\nC1,10µF,0805,1\n".encode("cp1252"))
    assert parse_bom(w)[0]["value"] == "10µF"


def test_identify_by_extension_and_x2(tmp_path):
    g = "%FSLAX46Y46*%%MOMM*%%ADD10C,0.1*%D10*X0Y0D03*M02*"
    names = {"board.GKO": "outline", "board.GTL": "top_copper", "board.GBP": "bottom_paste",
             "board.GTO": "top_silk", "board.GBS": "bottom_mask", "x.gbr": "unknown"}
    for n in names:
        (tmp_path / n).write_text(g)
    (tmp_path / "y.gbr").write_text("%TF.FileFunction,Paste,Bot*%" + g)
    (tmp_path / "board.TXT").write_text("M48\nMETRIC\nT1C0.8\n%\nT1\nX1.0Y1.0\nM30\n")
    (tmp_path / "photo.JPG").write_bytes(b"\xff\xd8")
    roles = {p.name: r for p, r in identify_layers(tmp_path.iterdir()).items()}
    for n, r in names.items():
        assert roles[n] == r, n
    assert roles["y.gbr"] == "bottom_paste"
    assert roles["board.TXT"] == "drill"
    assert roles["photo.JPG"] == "photo"


def _check_board(b):
    assert b.width == pytest.approx(120.0, abs=0.01)
    assert b.height == pytest.approx(80.0, abs=0.01)
    assert min(p[0] for p in b.outline) == pytest.approx(0, abs=1e-6)
    assert min(p[1] for p in b.outline) == pytest.approx(0, abs=1e-6)
    assert len(b.holes) == 20
    assert len([h for h in b.holes if not h.plated]) == 6
    assert len(b.mounting_holes()) == 6
    corner = min(b.holes, key=lambda h: h.x + h.y)
    assert (corner.x, corner.y, corner.d) == pytest.approx((4, 4, 3.2), abs=0.01)
    assert len(b.components_on("top")) == 25
    assert len(b.components_on("bottom")) == 10
    c = {x.ref: x for x in b.components}
    assert (c["U1"].x, c["U1"].y) == pytest.approx((60, 40), abs=0.01)
    assert (c["C30"].x, c["C30"].y) == pytest.approx((30, 25), abs=0.01)
    # THT: nhận diện + dời tâm về tâm cụm lỗ
    assert c["J1"].is_tht and c["C20"].is_tht and not c["U1"].is_tht
    assert (c["J1"].x, c["J1"].y) == pytest.approx((15, 30 - 2.54 * 2.5), abs=0.01)
    assert c["C20"].x == pytest.approx(101.75, abs=0.01)
    # dims
    assert all(x.has_dims() for x in b.components)
    assert c["C30"].height == pytest.approx(5.4)
    assert c["J1"].height == pytest.approx(8.5)
    assert getattr(c["U2"], "part_number", "") == "STM32G431KBU6"
    assert len(b.pads) == 120


def test_analyze_board_zip_with_offset(sample, db):
    b = analyze_board([sample[1]], db=db)
    _check_board(b)
    assert any("offset" in w for w in b.warnings)
    assert b.name == "demo"


def test_analyze_board_aligned_pnp(sample, tmp_path):
    d = tmp_path / "aligned"
    shutil.copytree(sample[0], d)
    pos = d / "demo-all-pos.csv"
    lines = pos.read_text().splitlines()
    out = [lines[0]]
    for ln in lines[1:]:
        f = ln.split(",")
        f[3] = str(float(f[3]) - PX + GX)
        f[4] = str(float(f[4]) - PY + GY)
        out.append(",".join(f))
    pos.write_text("\n".join(out) + "\n")
    b = analyze_board(sorted(d.iterdir()))
    _check_board(b)
    assert not any("offset" in w for w in b.warnings)


def test_analyze_without_pnp(sample, tmp_path):
    files = [p for p in sample[0].iterdir() if "pos" not in p.name and "BOM" not in p.name]
    b = analyze_board(files)
    assert len(b.components_on("top")) == 25        # 23 cụm pad + 2 cụm lỗ THT
    assert len(b.components_on("bottom")) == 10
    assert all(c.ref.startswith("LK") for c in b.components)
    qfn = min(b.components, key=lambda c: math.hypot(c.x - 80, c.y - 40))
    assert qfn.package == "AUTO_5.8x5.8"
    assert any("PnP" in w for w in b.warnings)


def test_analyze_without_outline(sample):
    files = [p for p in sample[0].iterdir() if "Edge" not in p.name]
    b = analyze_board(files)
    assert 0 < b.width < 120 and any("đường viền" in w for w in b.warnings)
    assert len(b.components) == 35


def test_analyze_bad_files(tmp_path):
    (tmp_path / "a.gbr").write_text("not a gerber")
    (tmp_path / "b.drl").write_bytes(b"\x00\x00")
    b = analyze_board(list(tmp_path.iterdir()))
    assert b.warnings and not b.components


def test_outline_from_thin_regions(tmp_path):
    """Lớp viền xuất dạng vùng tô mảnh (nét đã đổi thành đa giác) → lấy đường tâm nét."""
    from smtjig.gerber.board import analyze_board

    def reg(x0, y0, x1, y1):
        f = lambda v: f"{round(v * 1e5):d}"
        return (f"G36*\nX{f(x0)}Y{f(y0)}D02*\nX{f(x1)}Y{f(y0)}D01*\nX{f(x1)}Y{f(y1)}D01*\n"
                f"X{f(x0)}Y{f(y1)}D01*\nX{f(x0)}Y{f(y0)}D01*\nG37*\n")
    w = 0.1
    body = (reg(-w, -w, 80 + w, w) + reg(-w, 50 - w, 80 + w, 50 + w) +
            reg(-w, -w, w, 50 + w) + reg(80 - w, -w, 80 + w, 50 + w))
    (tmp_path / "outline").write_text("%FSLAX45Y45*%\n%MOMM*%\n%LPD*%\nG75*\n" + body + "M02*\n")
    (tmp_path / "Top").write_text("%FSLAX45Y45*%\n%MOMM*%\n%ADD10C,1.0*%\nD10*\nX1000000Y1000000D03*\nM02*\n")
    b = analyze_board([tmp_path / "outline", tmp_path / "Top"], thickness=1.0)
    assert abs(b.width - 80) < 0.05 and abs(b.height - 50) < 0.05
    assert not any("Không nhận diện" in w for w in b.warnings)
