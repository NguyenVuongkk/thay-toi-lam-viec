"""Khung tên mẫu công ty, kiểm tra quy tắc thiết kế (DFM), xuất STEP 3D."""
from __future__ import annotations

import pytest

from smtjig.models import Feature
from test_design import make_board


@pytest.fixture(scope="module")
def board():
    return make_board()


# ------------------------------------------------------------------ khung tên
def test_template_fields():
    from smtjig.design.titleblock import FIELD_PLACEHOLDERS, load_template
    tpl = load_template()
    assert abs(tpl.width - 242) < 1 and abs(tpl.height - 70.6) < 1
    keys = {t.key for t in tpl.texts if t.key}
    assert keys == set(FIELD_PLACEHOLDERS)
    fixed = " ".join(t.text for t in tpl.texts if t.key is None)
    assert "KANGTAIDA" in fixed
    assert tpl.notes is not None and len(tpl.circles) == 2
    for t in tpl.texts:
        if t.key:
            x0, y0, x1, y1 = t.cell
            assert x1 - x0 > 20 and y1 - y0 > 8, t.key
    # ô Nguyễn Vương phải là ô bên phải nhãn Design (không đè nhãn)
    des = next(t for t in tpl.texts if t.key == "designer")
    dc = next(t for t in tpl.texts if t.key == "drawing_code")
    assert abs(des.cell[0] - dc.cell[0]) < 0.5


def test_choose_sheet():
    from smtjig.design.titleblock import choose_sheet, load_template
    tpl = load_template()
    assert choose_sheet(150, 60, tpl) == ("A4", 1)
    assert choose_sheet(300, 150, tpl) == ("A3", 1)
    assert choose_sheet(300, 150, tpl, "A4")[0] == "A4" and choose_sheet(300, 150, tpl, "A4")[1] > 1
    assert choose_sheet(1500, 900, tpl)[1] > 1


def test_dxf_has_title_block(board, tmp_path, db):
    """DXF theo quy ước xưởng (dxf_drawing) — khung tên lấy từ Cài đặt: người thiết kế, xử lý bề mặt theo vật liệu."""
    import ezdxf
    from smtjig.design.drawing import export_design_dxf
    from smtjig.design.generator import generate_design
    db.set_setting("company_name", "KANGTAIDA")
    db.set_setting("drawing_designer", "Trần Văn A")
    db.set_setting("surface_treatment_map", "Durostone=Phun cát")
    d = generate_design(board, "wave_pallet", "DH-2612-009", quantity=2, db=db)
    path = export_design_dxf(d, tmp_path, db=db)[0]
    doc = ezdxf.readfile(path)
    texts = " | ".join(e.plain_text() for e in doc.modelspace().query("MTEXT"))
    for s in ("KANGTAIDA", "DH-2612-009-01", "DH-2612-009", "Trần Văn A", "Phun cát", "Durostone",
              "Yêu cầu kỹ thuật", "A4 1:"):
        assert s in texts, s
    assert "khung bv" in {l.dxf.name for l in doc.layers}
    db.set_setting("drawing_paper", "A3")
    path2 = export_design_dxf(d, tmp_path / "a3", db=db)[0]
    assert "A3 1:" in " | ".join(e.plain_text() for e in ezdxf.readfile(path2).modelspace().query("MTEXT"))


def test_pdf_title_block(board, tmp_path, db):
    import shutil
    import subprocess
    from smtjig.design.drawing import render_preview
    from smtjig.design.generator import generate_design
    d = generate_design(board, "reflow_carrier", "DH-2612-010", db=db)
    pdf = tmp_path / "p.pdf"
    render_preview(d, board, pdf, db=db)
    if shutil.which("pdftotext"):
        txt = subprocess.run(["pdftotext", "-enc", "UTF-8", str(pdf), "-"], capture_output=True).stdout.decode("utf-8")
        assert "KANGTAIDA" in txt and "DH-2612-010-01" in txt


def test_surface_suggest(db):
    from smtjig.design.titleblock import suggest_surface
    assert suggest_surface("Nhôm 6061") == "Anode"
    assert suggest_surface("POM") == "Không"
    db.set_setting("surface_treatment_map", "POM=Đánh bóng")
    assert suggest_surface("POM", db) == "Đánh bóng"


# ------------------------------------------------------------------ DFM
def test_dfm_clean_designs(board):
    from smtjig.design.generator import generate_design
    from smtjig.models import JIG_TYPES
    for jt in JIG_TYPES:
        d = generate_design(board, jt, "DH-X", params={"top_plate": True} if jt == "assembly_jig" else None)
        errs = [x for x in d.params["dfm"] if x["severity"] == "LỖI"]
        assert not errs, (jt, errs)


def test_dfm_detects_problems(board):
    from smtjig.design.dfm import check_design
    from smtjig.design.generator import generate_design
    d = generate_design(board, "wave_pallet", "DH-Y")
    base = d.parts[0]
    T = base.thickness
    base.features += [
        Feature(kind="pocket", polygon=[(30, 3), (40, 3), (40, 10), (30, 10)], depth=2),          # sát mép (3 mm < 3?)
        Feature(kind="pocket", polygon=[(30, 1), (40, 1), (40, 2), (30, 2)], depth=1),            # sát mép 1 mm
        Feature(kind="pocket", polygon=[(60, 3.5), (70, 3.5), (70, 9), (60, 9)], depth=T - 0.4),  # đáy 0.4
        Feature(kind="pocket", polygon=[(70.3, 3.5), (80, 3.5), (80, 9), (70.3, 9)], depth=1),     # vách 0.3
        Feature(kind="hole", x=100, y=6, d=3.5, depth=T, tolerance="",
                note="Lỗ chốt định vị Ø3.5 — lỗ PCB Ø3.6"),
    ]
    rules = {i.rule for i in check_design(d)}
    assert {"edge", "thin_floor", "thin_wall", "pin_tol", "pin_std", "pin_edge"} <= rules
    # nới ngưỡng cách mép 0.5 mm → hốc cách mép 1 mm và 3 mm đều đạt
    edge2 = [i for i in check_design(d, overrides={"dfm_min_edge": 0.5}) if i.rule == "edge"]
    assert not [i for i in edge2 if i.value >= 0.5]


def test_dfm_pin_clearance(board):
    from smtjig.design.dfm import check_design
    from smtjig.design.generator import generate_design
    d = generate_design(board, "wave_pallet", "DH-Z", params={"steel_cover": True})  # có chốt khi có tấm thép đè
    assert not [i for i in check_design(d) if i.rule == "pin_clear"]
    bad = check_design(d, overrides={"dfm_pin_clear_min": 0.2, "dfm_pin_clear_max": 0.3})
    assert any(i.rule == "pin_clear" for i in bad)


# ------------------------------------------------------------------ STEP
def test_step_export(board, tmp_path):
    pytest.importorskip("OCP")
    from smtjig.design.generator import generate_design
    from smtjig.design.step3d import export_design_step, part_solid, volume
    d = generate_design(board, "router_fixture", "DH-S")
    res = export_design_step(d, board, tmp_path)
    assert len(res.part_files) == len([p for p in d.parts if p.make == "cnc"])
    assert res.assembly_file and res.assembly_file.stat().st_size > 10000
    assert res.collisions == []
    head = res.part_files[0].read_text(errors="ignore")[:2000]
    assert "ISO-10303-21" in head
    p = d.parts[0]
    v = volume(part_solid(p))
    assert 0.3 * p.stock_x * p.stock_y * p.thickness < v < p.stock_x * p.stock_y * p.thickness


def test_step_collision_detected(board, tmp_path):
    pytest.importorskip("OCP")
    from smtjig.design.generator import generate_design
    from smtjig.design.step3d import assembly_bodies, check_collisions
    d = generate_design(board, "reflow_carrier", "DH-C")
    for c in board.components:
        if c.side == "bottom" and c.height:
            c.height += 5            # linh kiện cao hơn thực tế → đâm thủng đáy hốc
    bodies, _ = assembly_bodies(d, board)
    assert check_collisions(bodies)
