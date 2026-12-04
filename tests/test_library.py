"""Test thư viện linh kiện tự học."""
import pytest

from smtjig.library.components import ComponentLibrary, estimate_dims, normalize_package
from smtjig.models import BoardData, Component


@pytest.mark.parametrize("name,key", [
    ("Resistor_SMD:R_0603_1608Metric", "0603"),
    ("C_0805_2012Metric_Pad1.18x1.45mm_HandSolder", "0805"),
    ("R0402", "0402"),
    ("1608Metric", "0603"),
    ("SOT23-3", "SOT-23"),
    ("sot-23-5", "SOT-23-5"),
    ("SOT-223-3_TabPin2", "SOT-223"),
    ("Package_SO:SOIC-8_3.9x4.9mm_P1.27mm", "SOIC-8"),
    ("SO-8", "SOIC-8"),
    ("TSSOP-20_4.4x6.5mm_P0.65mm", "TSSOP-20"),
    ("QFN-32-1EP_5x5mm_P0.5mm_EP3.45x3.45mm_ThermalVias", "QFN-32_5X5MM"),
    ("LQFP-48_7x7mm_P0.5mm", "LQFP-48_7X7MM"),
    ("D_SOD-123", "SOD-123"),
    ("Diode_SMD:D_SMA", "SMA"),
    ("Capacitor_SMD:CP_Elec_6.3x5.4", "CP_ELEC_6.3X5.4"),
])
def test_normalize(name, key):
    assert normalize_package(name) == key


@pytest.mark.parametrize("name,L,W,H,tht", [
    ("R_0603_1608Metric", 1.6, 0.8, 0.45, False),
    ("C_0805_2012Metric", 2.0, 1.25, 1.35, False),
    ("C_0402_1005Metric", 1.0, 0.5, 0.55, False),
    ("R_2512_6332Metric", 6.4, 3.2, 0.6, False),
    ("CAPC1608X90N", 1.6, 0.8, 0.9, False),
    ("RESC3216X70N", 3.2, 1.6, 0.7, False),
    ("SOIC127P600X175-8N", 6.0, 4.81, 1.75, False),
    ("QFN50P500X500X100-33N", 5.0, 5.0, 1.0, False),
    ("SOT95P280X145-5N", 2.8, 2.9, 1.45, False),
    ("BGA256C100P16X16_1700X1700X200", 17.0, 17.0, 2.0, False),
    ("SOT-23", 2.4, 2.9, 1.2, False),
    ("SOT-223-3_TabPin2", 7.0, 6.5, 1.8, False),
    ("SOD-123", 3.7, 1.6, 1.35, False),
    ("D_SMB", 5.4, 3.6, 2.3, False),
    ("SOIC-8_3.9x4.9mm_P1.27mm", 6.0, 4.9, 1.75, False),
    ("QFN-32-1EP_5x5mm_P0.5mm_EP3.45x3.45mm", 5.0, 5.0, 1.0, False),
    ("LQFP-64_10x10mm_P0.5mm", 12.0, 12.0, 1.6, False),
    ("TO-252-2", 10.0, 6.6, 2.4, False),
    ("TO-263-2", 15.3, 10.2, 4.6, False),
    ("TO-220-3_Vertical", 10.4, 4.6, 20.0, True),
    ("TO-92_Inline", 5.2, 4.2, 7.0, True),
    ("CP_Elec_6.3x5.4", 6.6, 6.6, 5.4, False),
    ("CP_Radial_D8.0mm_P3.50mm", 8.0, 8.0, 12.0, True),
    ("CP_Tantalum_Case-B_EIA-3528-21_Reflow", 3.5, 2.8, 2.1, False),
    ("L_6.3x6.3_H3", 6.3, 6.3, 3.0, False),
    ("Crystal_SMD_3225-4Pin_3.2x2.5mm", 3.2, 2.5, 0.8, False),
    ("Crystal_HC49-4H_Vertical", 11.0, 4.65, 3.6, True),
    ("PinHeader_1x04_P2.54mm_Vertical", 2.54, 10.16, 8.5, True),
    ("PinHeader_2x05_P2.54mm_Vertical", 5.08, 12.7, 8.5, True),
    ("LED_D5.0mm", 5.8, 5.8, 8.6, True),
    ("SW_PUSH_6mm_H5mm", 6.0, 6.0, 5.0, True),
])
def test_estimate_dims(name, L, W, H, tht):
    r = estimate_dims(name)
    assert r is not None, name
    assert r[0] == pytest.approx(L, abs=0.02)
    assert r[1] == pytest.approx(W, abs=0.02)
    assert r[2] == pytest.approx(H, abs=0.02)
    assert r[3] is tht
    assert 0 < r[4] <= 1


def test_estimate_unknown_and_kind():
    assert estimate_dims("XYZ_FOO") is None
    assert estimate_dims("") is None
    assert estimate_dims("0603", kind="R")[2] == pytest.approx(0.45)
    assert estimate_dims("0603", kind="C")[2] == pytest.approx(0.9)
    assert estimate_dims("AUTO_1.6x0.8")[4] < 0.5


def test_seed_builtin_idempotent(db):
    lib = ComponentLibrary(db)
    n1 = lib.seed_builtin()
    assert n1 >= 60
    lib.seed_builtin()
    rows = lib.list_all()
    assert len(rows) == n1
    assert all(r["source"] == "builtin" for r in rows)


def test_learn_and_lookup(db):
    lib = ComponentLibrary(db)
    lib.seed_builtin()
    assert lib.lookup("MyWeird_Pkg") is None
    key = lib.learn("MyWeird_Pkg", 4.0, 3.0, 2.5, is_tht=False)
    r = lib.lookup("myweird_pkg")
    assert r["length"] == 4.0 and r["height"] == 2.5 and r["source"] == "manual"
    # ghi đè builtin + seed lại không làm mất dữ liệu người dùng
    lib.learn("C_0805_2012Metric", 2.0, 1.25, 1.45)
    lib.seed_builtin()
    assert lib.lookup("0805")["height"] == pytest.approx(1.45)
    # MPN riêng
    lib.learn("SOIC-8_3.9x4.9mm_P1.27mm", 6.0, 4.9, 1.5, part_number="lm358dr")
    assert lib.lookup("SO-8", part_number="LM358DR")["height"] == 1.5
    assert lib.lookup("SOIC-8")["matched_by"] == "package"
    # alias (tên gốc) do người dùng chỉ định
    lib.add_alias("ABC123 PACKAGE", key)
    assert lib.lookup("abc123  package")["length"] == 4.0
    lib.delete(key)
    assert lib.lookup("MyWeird_Pkg") is None


def test_apply_fills_dims_and_learns(db):
    lib = ComponentLibrary(db)
    lib.seed_builtin()
    b = BoardData(components=[
        Component("R1", "R_0603_1608Metric"),
        Component("U1", "QFN-32-1EP_5x5mm_P0.5mm"),
        Component("J1", "PinHeader_1x06_P2.54mm_Vertical"),
        Component("X1", "Weird_Thing_ABC"),
        Component("?1", "AUTO_2.5x1.0"),
        Component("C9", "CP_Radial_D10.0mm_P5.00mm"),
    ])
    unknown = lib.apply(b)
    c = {x.ref: x for x in b.components}
    assert c["R1"].has_dims() and c["R1"].dims_source == "library"
    assert c["J1"].is_tht and c["J1"].height == 8.5
    assert c["C9"].dims_source == "estimated" and c["C9"].is_tht
    assert c["X1"].dims_source == "unknown"
    refs = {x.ref for x in unknown}
    assert refs == {"X1", "?1"}
    seen = {r["package_key"]: r["times_seen"] for r in lib.list_all()}
    assert seen["0603"] == 1
    # người dùng nhập kích thước X1 -> học -> lần sau tự áp dụng
    c["X1"].length, c["X1"].width, c["X1"].height = 10.0, 8.0, 4.0
    lib.learn_component(c["X1"])
    b2 = BoardData(components=[Component("X7", "Weird_Thing_ABC"), Component("R9", "0603")])
    assert lib.apply(b2) == []
    assert b2.components[0].height == 4.0 and b2.components[0].dims_source == "manual"
    assert {r["package_key"]: r["times_seen"] for r in lib.list_all()}["0603"] == 2


def test_library_without_db():
    lib = ComponentLibrary(None)
    b = BoardData(components=[Component("R1", "R_0402_1005Metric"), Component("Z", "???")])
    unk = lib.apply(b)
    assert b.components[0].height == pytest.approx(0.35)
    assert [c.ref for c in unk] == ["Z"]
