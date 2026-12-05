"""Kiểm tra chương trình (va chạm, hành trình, chiều dày), post Fanuc cấu hình được, đồng bộ bù dao, chạy thử."""
import sqlite3

import pytest

from smtjig.cam.fanuc import PostConfig, apply_post_format, generate_programs, parse_gcode_points
from smtjig.cam.offsets import apply_offsets, export_g10, parse_offsets
from smtjig.cam.tooling import load_machine, load_tools
from smtjig.cam.verify import Clamp, clamps_from_json, clamps_to_json, default_clamps, verify_program
from smtjig.models import Feature, JigPart

SX, SY, T = 200.0, 150.0, 8.0


def rect(x0, y0, x1, y1):
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def simple_part():
    return JigPart(part_no="VP-1", name="Test", material="Durostone", thickness=T, stock_x=SX, stock_y=SY,
                   features=[Feature("pocket", polygon=rect(60, 50, 120, 100), depth=3),
                             Feature("hole", x=30, y=30, d=3.3, depth=T)])


def prog(**kw):
    """Chương trình tay ngắn: T2 (D6) phay 1 đường."""
    body = kw.get("body", "G01 Z-2. F300\nG01 X80. F800\nG00 Z10.")
    return (f"%\nO1234\nG21 G17 G40 G49 G80 G90\nT{kw.get('t', 2)} M06\nG54 G90 G00 X50. Y50. S10000 M03\n"
            f"G43 H{kw.get('h', 2)} Z50.\nG00 Z10.\nG00 Z2.\n{body}\nM09\nG91 G28 Z0.\nG90\nM30\n%\n")


def test_generated_program_clean(db):
    progs = generate_programs(simple_part(), db)
    assert progs
    for p in progs:
        rep = verify_program(p.gcode, SX, SY, T, load_tools(db), load_machine(db), db=db)
        assert rep.ok, [i.text() for i in rep.errors]
        assert not any(w.startswith("[LỖI]") for w in p.warnings)
        assert rep.extents[4] >= -(T + 1.5)
        # có cảnh báo vì chưa nhập G54 và chưa có bù H
        codes = {i.code for i in rep.warnings}
        assert "no_g54" in codes and "no_h_value" in codes


def test_parse_points_track_tool_and_line():
    pts = parse_gcode_points(prog())
    assert {p[4] for p in pts} == {2}
    lines = prog().splitlines()
    assert any("X80." in lines[p[5]] for p in pts)


def test_clamp_collision(db):
    tools = load_tools(db)
    g = prog()
    clamp = Clamp(70, 40, 90, 60, 15, "K1")             # nằm ngay trên đường X50->X80 ở Y50
    rep = verify_program(g, SX, SY, T, tools, load_machine(db), clamps=[clamp], db=db)
    assert any(i.code == "clamp_tool" for i in rep.errors)
    far = Clamp(150, 120, 170, 140, 15, "K2")
    assert verify_program(g, SX, SY, T, tools, load_machine(db), clamps=[far], db=db).ok
    # đầu kẹp dao: dao đi sát cạnh kẹp thấp hơn mặt dưới đầu kẹp
    holder = Clamp(90, 40, 100, 60, 30, "K3")            # cách tâm dao 10 mm, cao 30 > Z-2 + nhô 30
    rep = verify_program(g, SX, SY, T, tools, load_machine(db), clamps=[holder], db=db)
    assert [i.code for i in rep.errors] == ["clamp_holder"]


def test_depth_flute_and_rapid_checks(db):
    tools = load_tools(db)
    m = load_machine(db)
    deep = prog(body="G01 Z-10.5 F300\nG01 X80. F800\nG00 Z10.")
    codes = {i.code for i in verify_program(deep, SX, SY, T, tools, m, db=db).errors}
    assert "too_deep" in codes
    # T5 D1 lưỡi 3 mm ăn sâu 5 mm
    short = prog(t=5, h=5, body="G01 Z-5. F100\nG01 X52. F200\nG00 Z10.")
    assert "flute_short" in {i.code for i in verify_program(short, SX, SY, T, tools, m, db=db).errors}
    rapid = prog(body="G01 Z-2. F300\nG00 X80.\nG00 Z10.")
    assert "rapid_in_stock" in {i.code for i in verify_program(rapid, SX, SY, T, tools, m, db=db).errors}
    # đầu kẹp chạm phôi: T3 D3 (nhô 20) ăn sâu 19.5 ở phôi dày 25
    hold = prog(t=3, h=3, body="G01 Z-19.5 F100\nG00 Z10.")
    codes = {i.code for i in verify_program(hold, SX, SY, 25, tools, m, db=db).errors}
    assert "holder_stock" in codes


def test_tool_library_sync_checks(db):
    tools = load_tools(db)
    m = load_machine(db)
    codes = {i.code for i in verify_program(prog(h=7), SX, SY, T, tools, m, db=db).errors}
    assert "h_mismatch" in codes
    codes = {i.code for i in verify_program(prog(t=77, h=77), SX, SY, T, tools, m, db=db).errors}
    assert "tool_missing" in codes


def test_machine_travel(db):
    mid = db.q1("SELECT id FROM machines WHERE name='CNC-01'")["id"]
    db.update("machines", mid, g54_x=-60.0, g54_y=-300.0, g54_z=-420.0)
    db.x("UPDATE tools SET h_offset=100 WHERE t_no=2")
    tools = load_tools(db)
    m = load_machine(db, mid)
    codes = {i.code for i in verify_program(prog(), SX, SY, T, tools, m, db=db).errors}
    assert "travel_x+" in codes                         # X80 + (-60) = +20 > 0
    db.update("machines", mid, g54_x=-500.0, g54_y=-300.0, g54_z=-420.0)
    rep = verify_program(prog(), SX, SY, T, tools, load_machine(db, mid), db=db)
    assert not [i for i in rep.errors if i.code.startswith("travel")]
    # Z: G54 Z quá thấp -> dao xuống vượt Z-
    db.update("machines", mid, g54_z=-498.5)
    codes = {i.code for i in verify_program(prog(), SX, SY, T, tools, load_machine(db, mid), db=db).errors}
    assert "travel_z-" in codes
    # Z+: dao dài, G54 Z cao -> Z50 vượt Z+
    db.update("machines", mid, g54_z=-120.0)
    codes = {i.code for i in verify_program(prog(), SX, SY, T, tools, load_machine(db, mid), db=db).errors}
    assert "travel_z+" in codes


def test_default_clamps_and_json(db):
    cl = default_clamps(SX, SY, db)
    assert len(cl) == 4 and all(c.height == 15 for c in cl)
    assert any(c.y0 < 0 for c in cl) and any(c.y1 > SY for c in cl)
    back = clamps_from_json(clamps_to_json(cl))
    assert back == cl
    assert clamps_from_json("rác") == []


def test_post_config(db):
    db.set_setting("post_line_numbers", "1")
    db.set_setting("post_decimal", "full")
    db.set_setting("post_home", "G53")
    db.set_setting("post_preselect", "1")
    db.set_setting("post_m01", "0")
    db.set_setting("post_version", "3")
    post = PostConfig.from_db(db)
    assert post.line_numbers and post.home == "G53" and post.version == "3"
    progs = generate_programs(simple_part(), db, program_no_start=2000)
    g = progs[0].gcode
    lines = g.splitlines()
    assert lines[0] == "%" and lines[1].startswith("O2000")
    assert lines[2].startswith("(")                       # comment không đánh số
    assert any(ln.startswith("N10 ") for ln in lines)
    assert "G53 G00 Z0." in g and "G28" not in g and "M01" not in g
    assert "Z50.0" in g and "(POST FANUC V3)" in g
    # gọi trước dao kế tiếp ngay sau M06
    i = next(k for k, ln in enumerate(lines) if " M06" in ln)
    assert lines[i + 1].split(" ", 1)[1].startswith("T")
    # mô phỏng vẫn đọc được và chương trình vẫn sạch
    assert parse_gcode_points(g)
    assert verify_program(g, SX, SY, T, load_tools(db), load_machine(db), db=db).ok


def test_apply_post_format_keeps_comments():
    out = apply_post_format("%\nO1\n(Z10. X5.)\nG00 Z10.\n%\n", PostConfig(line_numbers=True, decimal="full"))
    assert "(Z10. X5.)" in out and "N10 G00 Z10.0" in out


def test_offsets_roundtrip(db):
    db.x("UPDATE tools SET h_offset=0, d_offset=0")
    text = ("%\nO0001\nG10 G90 L10 P1 R105.123\nG10G90L11P1R-0.02\nG10 L12 P1 R5.\n"
            "G10 L10 P2 R98.5 (T2)\nG10 L12 P2 R3.4\nG10 L10 P90 R50.\n%\n")
    table = parse_offsets(text)
    assert table.h[1] == 105.123 and table.h_wear[1] == -0.02 and table.d[2] == 3.4
    changes, notes = apply_offsets(db, table, dry_run=True)
    assert any(c.t_no == 1 and c.field == "h_offset" and abs(c.new - 105.103) < 1e-6 for c in changes)
    assert db.q1("SELECT h_offset FROM tools WHERE t_no=1")["h_offset"] == 0     # dry run không ghi
    assert any("T2" in n and "D2" in n for n in notes)        # D 3.4 khác bán kính 3
    assert any("H90" in n for n in notes)
    apply_offsets(db, table)
    r = db.q1("SELECT h_offset, d_offset, synced_at FROM tools WHERE t_no=1")
    assert abs(r["h_offset"] - 105.103) < 1e-6 and r["d_offset"] == 5 and r["synced_at"]
    g10 = export_g10(load_tools(db))
    assert "G10 L10 P1 R105.103" in g10 and "G10 L12 P1 R5." in g10
    assert "T3 CHUA CO GIA TRI H" in g10
    g10a = export_g10(load_tools(db), memory="A")
    assert "G10 L11 P1 R105.103" in g10a and "L12" not in g10a
    assert parse_offsets("G10 P3 R77.5", "A").h[3] == 77.5


def test_trials(db):
    from smtjig.cam import trial as TR
    assert "chưa chạy thử" in TR.post_status(db)
    TR.record_trial(db, cam_program_id=None, program_no=1000, machine_id=1, result="adjust", alarm="PS0010",
                    issues="dừng ở G53", actions="đổi về G28")
    TR.record_trial(db, cam_program_id=None, program_no=1000, machine_id=1, result="ok")
    rows = TR.list_trials(db)
    assert len(rows) == 2 and rows[0]["machine"] == "CNC-01" and rows[0]["post_version"] == "1"
    assert "tốt 1" in TR.post_status(db) and "phải chỉnh 1" in TR.post_status(db)
    assert "IMPROPER G-CODE" in TR.alarm_hint("PS0010") and "G28" in TR.alarm_hint("10")
    assert "chưa có gợi ý" in TR.alarm_hint("9999")
    with pytest.raises(ValueError):
        TR.record_trial(db, cam_program_id=None, program_no=1, machine_id=None, result="??")


def test_migration_old_database(tmp_path):
    path = tmp_path / "old.db"
    con = sqlite3.connect(path)
    con.executescript("CREATE TABLE tools (id INTEGER PRIMARY KEY, t_no INTEGER NOT NULL, name TEXT NOT NULL, "
                      "kind TEXT NOT NULL, diameter REAL NOT NULL, flutes INTEGER DEFAULT 2, flute_length REAL "
                      "DEFAULT 20, tool_material TEXT DEFAULT 'carbide', active INTEGER DEFAULT 1);"
                      "INSERT INTO tools(t_no,name,kind,diameter) VALUES(1,'D6','endmill',6);")
    con.commit()
    con.close()
    from smtjig.db import Database
    d = Database(path)
    cols = {r["name"] for r in d.q("PRAGMA table_info(tools)")}
    assert {"h_no", "h_offset", "stickout", "holder_d", "synced_at"} <= cols
    assert load_tools(d)[0].h_no == 1
    d.close()


# ------------------------------------------------------------------ giao diện
@pytest.fixture(scope="session")
def qapp():
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    yield QApplication.instance() or QApplication([])


def test_toolpath_dialog(qapp, db):
    from smtjig.ui.toolpath_view import ToolpathDialog
    g = generate_programs(simple_part(), db)[0].gcode
    dlg = ToolpathDialog(db, g, SX, SY, T, title="O1000")
    assert dlg.report is not None and dlg.tbl.rowCount() == 4
    dlg.set_mode("3d")
    dlg.slider.setValue(dlg.slider.maximum() // 2)
    dlg.set_mode("2d")
    dlg.cb_tool.setCurrentIndex(1)
    dlg.add_clamp()
    assert len(dlg.clamps()) == 5
    dlg.set_clamps([Clamp(60, 50, 120, 100, 20, "TREN_HOC")])     # kẹp đè lên hốc -> lỗi
    rep = dlg.run_verify()
    assert not rep.ok and dlg.issues.count() >= 1
    dlg._goto_issue(dlg.issues.item(0))
    dlg.remove_clamp()
    assert dlg.tbl.rowCount() == 0 and dlg.run_verify().ok
    dlg.close()


def test_trial_dialog(qapp, db, monkeypatch):
    monkeypatch.setattr("smtjig.ui.toolpath_view.info_box", lambda *a, **k: None)
    from smtjig.ui.toolpath_view import TrialDialog
    dlg = TrialDialog(db, None, 1000, 1, "O1000")
    dlg.ed_alarm.setText("500")
    assert "OVER TRAVEL" in dlg.lb_hint.text()
    dlg.cb_result.setCurrentIndex(2)
    assert dlg.save()
    assert dlg.history.count() == 1
    assert db.q1("SELECT result FROM cam_trials")["result"] == "fail"


def test_settings_post_and_offsets(qapp, db, tmp_path, monkeypatch):
    monkeypatch.setattr("smtjig.ui.page_settings.info_box", lambda *a, **k: None)
    from smtjig.ui.page_settings import SettingsPage
    w = SettingsPage(db)
    w.post_widgets["post_line_numbers"].setChecked(True)
    w.post_widgets["post_version"].setText("2")
    assert w.save_post()
    assert db.get_setting("post_line_numbers") == "1" and db.get_setting("post_version") == "2"
    w.post_widgets["cam_start_z"].setValue(5)
    w.post_widgets["cam_clear_z"].setValue(10)
    monkeypatch.setattr("smtjig.ui.page_settings.QMessageBox.warning", lambda *a, **k: None)
    assert not w.save_post()
    f = tmp_path / "off.txt"
    f.write_text("G10 L10 P2 R88.8\n")
    changes = w.import_offsets(str(f), confirm_apply=False)
    assert changes and db.q1("SELECT h_offset FROM tools WHERE t_no=2")["h_offset"] == 88.8
    out = w.export_offsets(str(tmp_path / "O9100.NC"))
    assert b"G10 L10 P2 R88.8\r\n" in (tmp_path / "O9100.NC").read_bytes() and out
