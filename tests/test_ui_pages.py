"""Kiểm thử giao diện các trang Sản xuất, Mua hàng, Thư viện, Thống kê, Cài đặt (Qt offscreen)."""
from __future__ import annotations

import os
from datetime import date
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QInputDialog, QMessageBox  # noqa: E402

SAMPLE = Path(__file__).resolve().parents[1] / "samples" / "demo_board.zip"


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture(autouse=True)
def no_popups(monkeypatch):
    """Không mở hộp thoại thật; ghi lại các thông báo để kiểm tra."""
    log: list[tuple] = []
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: log.append(("info", a)) or QMessageBox.Ok))
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *a, **k: log.append(("warn", a)) or QMessageBox.Ok))
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.Yes))
    monkeypatch.setattr(QMessageBox, "exec", lambda self: log.append(("error", self.text())) or 0)
    monkeypatch.setattr("smtjig.documents.pdf.open_file", lambda p: True)
    return log


def _build_full(db) -> None:
    """Hai đơn: đơn 1 đã giao hết (có doanh thu/chi phí), đơn 2 đang gia công (có hàng đợi, PO)."""
    from smtjig import orders as O, workflow as W
    from smtjig.library.components import ComponentLibrary
    from smtjig.planning import scheduler as S
    from smtjig.purchasing import service as P

    ComponentLibrary(db).seed_builtin()

    def release(customer, jig_type, qty, requested):
        oid = O.create_order(db, customer, jig_type, qty, requested_date=requested)
        _, missing = W.import_board_files(db, oid, [SAMPLE])
        for c in {c.package: c for c in missing}.values():
            W.set_component_dims(db, oid, c.package, c.length or 2, c.width or 2, c.height or 1)
        _, design, _, _ = W.make_preliminary_design(db, oid)
        est = W.estimate_order(db, oid, design)
        W.confirm_order(db, oid, unit_price=est["suggested_unit_price"])
        W.approve_and_release(db, oid)
        return oid

    o1 = release("Công ty Điện tử A", "router_fixture", 1, "2027-01-30")
    for po in P.list_pos(db):
        for line in P.po_detail(db, po["id"])["lines"]:
            P.receive(db, line["id"], line["qty"] - line["received_qty"], received_by="kho")
    for j in db.q("SELECT id FROM production_jobs WHERE order_id=? ORDER BY kind='qc', kind='assembly', seq", (o1,)):
        S.start_job(db, j["id"], "Anh Tư")
        S.finish_job(db, j["id"])
    W.deliver(db, o1, receiver="Anh B")
    O.record_payment(db, o1, 5_000_000, note="Chuyển khoản")
    O.add_expense(db, "electricity", 3_200_000, note="Tiền điện")
    release("Công ty Điện tử B", "wave_pallet", 2, (date.today()).isoformat())


@pytest.fixture(scope="session")
def template_db(tmp_path_factory):
    from smtjig.db import Database
    d = Database(tmp_path_factory.mktemp("tmpl") / "full.db")
    _build_full(d)
    yield d
    d.close()


@pytest.fixture
def full_db(db, template_db):
    template_db.conn.backup(db.conn)
    return db


# ============================================================================ khởi tạo + refresh
PAGES = [("page_production", "ProductionPage"), ("page_purchasing", "PurchasingPage"),
         ("page_library", "LibraryPage"), ("page_reports", "ReportsPage"), ("page_settings", "SettingsPage")]


def _page(mod: str, cls: str, db):
    import importlib
    m = importlib.import_module(f"smtjig.ui.{mod}")
    w = getattr(m, cls)(db)
    w.resize(1200, 800)
    return w


@pytest.mark.parametrize("mod,cls", PAGES)
def test_pages_empty_db(qapp, db, mod, cls):
    w = _page(mod, cls, db)
    w.refresh()
    w.show()
    qapp.processEvents()
    w.close()


@pytest.mark.parametrize("mod,cls", PAGES)
def test_pages_full_db(qapp, full_db, mod, cls):
    w = _page(mod, cls, full_db)
    w.refresh()
    w.show()
    qapp.processEvents()
    assert not w.grab().isNull()
    w.close()


# ============================================================================ Sản xuất
def test_production_flow(qapp, full_db, monkeypatch, tmp_path, no_popups):
    from smtjig.ui.page_production import ProductionPage
    w = ProductionPage(full_db)
    assert w.jobs, "phải có hàng đợi"
    assert w.table.model_.rowCount() == len(w.jobs)
    # lọc theo máy
    w.cb_machine.setCurrentIndex(1)
    assert all(j["machine_id"] == w.machine_id() for j in w.jobs)
    w.cb_machine.setCurrentIndex(0)

    # lập lịch lại
    res = w.reschedule()
    assert res is not None and "jobs" in res
    assert "Số công việc" in w.schedule_summary(res)

    # chọn job gia công đầu tiên chưa chạy
    assert w.table.select_where(lambda r: r["kind"] == "machining" and r["status"] == "pending"
                                and r.get("side") == "top")
    j = w.selected_job()
    monkeypatch.setattr(QInputDialog, "getText", staticmethod(lambda *a, **k: ("Nguyễn Văn Công", True)))
    assert w.start_selected()
    st = full_db.q1("SELECT status, operator FROM production_jobs WHERE id=?", (j["id"],))
    assert st["status"] == "running" and st["operator"] == "Nguyễn Văn Công"

    # xem đường chạy dao + mở chương trình
    monkeypatch.setattr("smtjig.ui.page_production.ImageDialog.exec", lambda self: 0)
    w.table.select_where(lambda r: r["id"] == j["id"])
    png = w.show_backplot()
    assert png and Path(png).exists()
    # mô phỏng 2D/3D + kiểm tra, nhật ký chạy thử
    monkeypatch.setattr("smtjig.ui.toolpath_view.ToolpathDialog.exec", lambda self: 0)
    monkeypatch.setattr("smtjig.ui.toolpath_view.TrialDialog.exec", lambda self: 0)
    sim = w.open_simulator()
    assert sim is not None and sim.report is not None and sim.tbl.rowCount() > 0
    assert full_db.q1("SELECT clamps FROM cam_programs WHERE id=?", (j["cam_program_id"],))["clamps"]
    assert w.open_trial() is not None
    assert w.open_program() is not None

    # sao chép NC
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", staticmethod(lambda *a, **k: str(tmp_path)))
    w.table.clearSelection()
    copied = w.copy_nc()
    assert copied and all(p.suffix.upper() == ".NC" and p.exists() for p in copied)

    # hoàn thành
    w.table.select_where(lambda r: r["id"] == j["id"])
    monkeypatch.setattr(QInputDialog, "getDouble", staticmethod(lambda *a, **k: (1.5, True)))
    assert w.finish_selected()
    st = full_db.q1("SELECT status, actual_minutes FROM production_jobs WHERE id=?", (j["id"],))
    assert st["status"] == "done" and st["actual_minutes"] == 90
    # sửa giờ thực tế việc đã xong
    w.chk_done.setChecked(True)
    w.table.select_where(lambda r: r["id"] == j["id"])
    monkeypatch.setattr(QInputDialog, "getDouble", staticmethod(lambda *a, **k: (2.0, True)))
    assert w.edit_actual_selected()
    assert full_db.q1("SELECT actual_minutes FROM production_jobs WHERE id=?", (j["id"],))["actual_minutes"] == 120
    w.chk_done.setChecked(False)

    # ưu tiên đơn
    w.table.select_where(lambda r: r["status"] != "done")
    j2 = w.selected_job()
    assert w.prioritize_selected()
    assert full_db.q1("SELECT MIN(priority) p FROM production_jobs WHERE order_id=?", (j2["order_id"],))["p"] >= 1

    # PDF + Excel
    pdf = w.print_pdf()
    assert pdf and pdf.exists()
    xl = tmp_path / "bgc.xlsx"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(lambda *a, **k: (str(xl), "")))
    assert w.export_excel() and xl.exists()

    # mở đơn hàng qua signal
    got = []
    w.open_order_requested.connect(got.append)
    w._on_double_click()
    assert got == [j2["order_id"]]


def test_production_helpers():
    from smtjig.ui.page_production import job_is_late, stock_from_gcode
    assert stock_from_gcode("(STOCK: X120.5 Y80 Z10)") == (120.5, 80.0)
    assert stock_from_gcode("G0 X0") is None
    assert job_is_late({"status": "pending", "promised_date": "2020-01-01"})
    assert not job_is_late({"status": "done", "promised_date": "2020-01-01"})
    assert job_is_late({"status": "pending", "promised_date": "2099-01-01", "planned_end": "2099-02-01 08:00:00"})


def test_production_start_error_is_shown(qapp, full_db, monkeypatch, no_popups):
    from smtjig.ui.page_production import ProductionPage
    w = ProductionPage(full_db)
    # mặt dưới chưa làm mặt trên -> báo lỗi, không crash
    if w.table.select_where(lambda r: r.get("side") == "bottom" and r["status"] == "pending"):
        monkeypatch.setattr(QInputDialog, "getText", staticmethod(lambda *a, **k: ("A", True)))
        assert not w.start_selected()
        assert any(k == "warn" for k, _ in no_popups)


# ============================================================================ Mua hàng
def test_purchasing_receive(qapp, full_db, monkeypatch, no_popups):
    from smtjig.purchasing import service as P
    from smtjig.ui.page_purchasing import PurchasingPage, ReceiveDialog
    w = PurchasingPage(full_db)
    w.cb_po_status.setCurrentIndex(w.cb_po_status.findData(None))
    assert w.tbl_po.model_.rowCount() > 0
    open_pos = [p for p in P.list_pos(full_db) if p["status"] in P.OPEN_PO_STATUSES]
    assert open_pos
    po_id = open_pos[0]["id"]
    assert w.tbl_po.select_where(lambda r: r["id"] == po_id)
    assert w.tbl_lines.model_.rowCount() == len(P.po_detail(full_db, po_id)["lines"])

    # PDF + đã gửi
    pdf = w.print_po()
    assert pdf and pdf.exists()
    if P.po_detail(full_db, po_id)["status"] == "draft":
        assert w.mark_sent()
        assert P.po_detail(full_db, po_id)["status"] == "sent"

    # hộp thoại nhập hàng: nhận đủ
    def fake_exec(self):
        self.ed_by.setText("Thủ kho Lan")
        self.fill_all()
        assert self.entries()
        return QDialog.Accepted
    monkeypatch.setattr(ReceiveDialog, "exec", fake_exec)
    w.tbl_po.select_where(lambda r: r["id"] == po_id)
    n = w.receive_selected()
    assert n == len(P.po_detail(full_db, po_id)["lines"])
    d = P.po_detail(full_db, po_id)
    assert d["status"] == "received"
    assert full_db.q1("SELECT received_by FROM receipts ORDER BY id DESC LIMIT 1")["received_by"] == "Thủ kho Lan"


def test_receive_dialog_partial(qapp, full_db):
    from smtjig.purchasing import service as P
    from smtjig.ui.page_purchasing import ReceiveDialog
    po = next(p for p in P.list_pos(full_db) if p["status"] in P.OPEN_PO_STATUSES)
    dlg = ReceiveDialog(P.po_detail(full_db, po["id"]))
    dlg.clear_all()
    assert dlg.entries() == []
    dlg.spins[0].setValue(1)
    assert dlg.entries() == [(dlg.lines[0]["id"], 1.0)]


def test_purchasing_shortage_and_auto_po(qapp, full_db, no_popups):
    from smtjig.purchasing import service as P
    from smtjig.ui.page_purchasing import PurchasingPage
    # hủy mọi PO mở -> phát sinh nhu cầu mua
    for p in P.list_pos(full_db):
        if p["status"] in P.OPEN_PO_STATUSES:
            P.cancel_po(full_db, p["id"])
    w = PurchasingPage(full_db)
    assert w.tbl_short.model_.rowCount() > 0
    assert w.btn_auto.isEnabled()
    before = len(P.list_pos(full_db))
    ids = w.auto_create()
    assert ids and len(P.list_pos(full_db)) == before + len(ids)
    # cancel PO qua giao diện
    w.cb_po_status.setCurrentIndex(w.cb_po_status.findData(None))
    w.tbl_po.select_where(lambda r: r["id"] == ids[0])
    assert w.cancel_selected()
    assert P.po_detail(full_db, ids[0])["status"] == "cancelled"


def test_purchasing_overdue_flag():
    from smtjig.ui.page_purchasing import po_is_overdue
    assert po_is_overdue({"status": "sent", "expected_date": "2020-01-01"})
    assert not po_is_overdue({"status": "received", "expected_date": "2020-01-01"})
    assert not po_is_overdue({"status": "sent", "expected_date": "2099-01-01"})


def test_items_and_suppliers(qapp, db, monkeypatch, no_popups):
    from smtjig.ui.page_purchasing import PurchasingPage
    w = PurchasingPage(db)
    sid = w.add_supplier({"name": "NCC Cơ khí Minh", "contact": "Anh Minh", "phone": "0909", "email": "",
                          "address": "Bình Dương"})
    assert sid
    iid = w.add_item({"code": "PIN-D3", "name": "Chốt định vị D3", "category": "pin", "spec": "D3x10", "unit": "cái",
                      "supplier_id": sid, "unit_price": 5000, "lead_days": 2, "min_stock": 50, "stock_qty": 10})
    assert iid
    w.refresh()
    assert w.tbl_items.select_where(lambda r: r["id"] == iid)
    assert w.tbl_items.selected_row()["low"]
    monkeypatch.setattr(QInputDialog, "getDouble", staticmethod(lambda *a, **k: (80.0, True)))
    assert w.adjust_stock()
    assert db.q1("SELECT stock_qty FROM items WHERE id=?", (iid,))["stock_qty"] == 80
    w.tbl_items.select_where(lambda r: r["id"] == iid)
    assert w.edit_item({"name": "Chốt định vị D3 SUS304"})
    assert db.q1("SELECT name FROM items WHERE id=?", (iid,))["name"] == "Chốt định vị D3 SUS304"
    w.ed_item_search.setText("không-có")
    assert w.tbl_items.model_.rowCount() == 0
    w.ed_item_search.setText("")
    w.tbl_items.select_where(lambda r: r["id"] == iid)
    assert w.delete_item()
    w.tbl_sup.select_where(lambda r: r["id"] == sid)
    assert w.delete_supplier()
    # dialog thật (không exec) dựng được và kiểm tra trùng mã
    from smtjig.ui.page_settings import RecordDialog
    w.add_item({"code": "X1", "name": "X", "category": "other", "spec": "", "unit": "cái", "supplier_id": None,
                "unit_price": 0, "lead_days": 1, "min_stock": 0, "stock_qty": 0})
    dlg = RecordDialog("t", w._item_fields(True), None, w, w._item_validator(None))
    dlg.set_value("code", "X1")
    dlg.set_value("name", "Y")
    assert "đã tồn tại" in (dlg.check() or "")


# ============================================================================ Thư viện
def test_library(qapp, db, monkeypatch, tmp_path, no_popups):
    from smtjig.ui.page_library import ComponentDialog, LibraryPage
    w = LibraryPage(db)
    assert w.table.model_.rowCount() == 0
    n = w.seed()
    assert n > 0 and w.table.model_.rowCount() == n

    def fake_exec(self):
        self.ed_pkg.setText("SOIC-8")
        assert self.estimate()
        self.ed_desc.setText("IC 8 chân")
        return QDialog.Accepted
    monkeypatch.setattr(ComponentDialog, "exec", fake_exec)
    key = w.add_component()
    assert key
    row = db.q1("SELECT * FROM component_lib WHERE package_key=?", (key,))
    assert row["source"] == "manual" and row["length"] > 0

    # sửa: đổi chiều cao
    def fake_edit(self):
        self.sp["height"].setValue(7.5)
        return QDialog.Accepted
    monkeypatch.setattr(ComponentDialog, "exec", fake_edit)
    w.table.select_where(lambda r: r["package_key"] == key)
    assert w.edit_component() == key
    assert db.q1("SELECT height FROM component_lib WHERE package_key=?", (key,))["height"] == 7.5

    # tìm kiếm
    w.ed_search.setText(key)
    assert any(r["package_key"] == key for r in w.table.model_.rows)
    w.ed_search.setText("")

    # xuất/nhập CSV
    csvp = tmp_path / "lib.csv"
    assert w.export_csv(str(csvp)) == csvp
    w.table.select_where(lambda r: r["package_key"] == key)
    assert w.delete_component()
    assert not db.q1("SELECT 1 FROM component_lib WHERE package_key=?", (key,))
    imported = w.import_csv(str(csvp))
    assert imported >= n
    assert db.q1("SELECT height FROM component_lib WHERE package_key=?", (key,))["height"] == 7.5

    dlg = ComponentDialog(None)
    dlg.ed_pkg.setText("không-đoán-được-@@")
    assert not dlg.estimate()


# ============================================================================ Thống kê
def test_reports(qapp, full_db, monkeypatch, tmp_path, no_popups):
    from smtjig.ui.page_reports import ReportsPage
    w = ReportsPage(full_db)
    y = date.today().year
    assert w.year() == y
    assert w.tbl_month.model_.rowCount() == 13
    assert "đ" in w.card_rev.lb_value.text()
    assert w.card_orders.lb_value.text() == "1"
    assert w.tbl_cust.model_.rowCount() >= 1
    assert w.tbl_mach.model_.rowCount() >= 1
    assert w.tbl_pay.model_.rowCount() == 1

    n0 = w.tbl_exp.model_.rowCount()
    w.cb_exp_cat.setCurrentIndex(w.cb_exp_cat.findData("rent"))
    w.sp_exp_amount.setValue(12_000_000)
    w.ed_exp_note.setText("Thuê xưởng tháng 12")
    eid = w.add_expense_clicked()
    assert eid and w.tbl_exp.model_.rowCount() == n0 + 1
    assert any(c[0] == "c_rent" for c in w.tbl_month.model_.columns)
    # không nhập số tiền -> cảnh báo
    assert w.add_expense_clicked() is None
    w.tbl_exp.selectRow(0)
    assert w.delete_expense()
    assert w.tbl_exp.model_.rowCount() == n0

    xl = tmp_path / "bc.xlsx"
    assert w.export_excel(str(xl)) and xl.exists()

    w.sp_year.setValue(y - 5)
    assert w.tbl_pay.model_.rowCount() == 0


# ============================================================================ Cài đặt
def test_settings(qapp, db, no_popups):
    from smtjig.ui.page_settings import SettingsPage
    w = SettingsPage(db)
    w.company_edits["company_name"].setText("CÔNG TY TNHH JIG VIỆT")
    w.company_edits["company_email"].setText("sai-email")
    assert not w.save_company()
    w.company_edits["company_email"].setText("info@jigviet.vn")
    assert w.save_company()
    assert db.get_setting("company_name") == "CÔNG TY TNHH JIG VIỆT"

    w.sp_hours.setValue(9)
    w.sp_shifts.setValue(2)
    w.sp_start.setValue(6)
    for i, cb in enumerate(w.cb_days):
        cb.setChecked(i < 5)
    from PySide6.QtCore import QDate
    w.de_holiday.setDate(QDate(2027, 1, 1))
    w.add_holiday()
    w.add_holiday()
    w.sp_margin.setValue(30)
    w.sp_vat.setValue(10)
    w.cb_pins.setCurrentIndex(w.cb_pins.findData("lathe"))
    w.ed_po_prefix.setText("DM")
    w.sp_ostart.setValue(2000)
    assert w.save_calendar()
    assert db.get_setting("work_hours_per_day") == "9"
    assert db.get_setting("shifts_per_day") == "2"
    assert db.get_setting("work_days") == "0,1,2,3,4"
    assert db.get_setting("holidays") == "2027-01-01"
    assert db.get_setting("default_margin") == "0.3"
    assert db.get_setting("vat_rate") == "0.1"
    assert db.get_setting("pins_make") == "lathe"
    assert db.get_setting("po_code_prefix") == "DM"
    assert db.get_setting("fanuc_program_start") == "2000"

    # không hợp lệ
    for cb in w.cb_days:
        cb.setChecked(False)
    assert not w.save_calendar()
    w.cb_days[0].setChecked(True)
    w.ed_order_prefix.setText("ĐH")
    assert not w.save_calendar()
    w.refresh()
    assert w.ed_order_prefix.text() == "DH" and w.sp_hours.value() == 9

    # lịch mới được lịch làm việc dùng
    from smtjig.planning.calendar import get_calendar
    cal = get_calendar(db)
    assert cal.minutes_per_day == 18 * 60 and date(2027, 1, 1) in cal.holidays


def test_settings_catalogs(qapp, db, no_popups):
    from smtjig.ui.page_settings import SettingsPage
    w = SettingsPage(db)
    mt = w.machines_tab
    n = mt.table_view.model_.rowCount()
    mid = mt.add({"name": "CNC-03", "kind": "cnc_mill", "controller": "Mitsubishi", "travel_x": 1000,
                  "travel_y": 600, "travel_z": 500, "max_rpm": 15000, "tool_slots": 24, "hourly_cost": 180000,
                  "active": 1, "notes": ""})
    assert mid and mt.table_view.model_.rowCount() == n + 1
    assert w._machine_validate({"name": "CNC-03", "kind": "cnc_mill", "travel_x": 1, "travel_y": 1}, None)
    assert mt.table_view.select_where(lambda r: r["id"] == mid)
    assert mt.edit({"hourly_cost": 200000})
    assert db.q1("SELECT hourly_cost FROM machines WHERE id=?", (mid,))["hourly_cost"] == 200000
    assert mt.delete()

    tt = w.tools_tab
    assert w._tool_validate({"t_no": 1, "active": 1}, None)          # T1 đã có
    assert w._tool_validate({"t_no": 30, "active": 1}, None) is None
    tid = tt.add({"t_no": 30, "name": "Dao phay D8", "kind": "endmill", "diameter": 8, "flutes": 3,
                  "flute_length": 25, "tool_material": "carbide", "active": 1})
    assert tid

    mtab = w.materials_tab
    assert w._material_validate({"name": "durostone"}, None)
    assert mtab.add({"name": "PEEK", "category": "plate", "vc": 200, "fz": 0.03, "ap_factor": 0.5,
                     "price_per_dm3": 900000, "density": 1.3, "max_temp": 250, "notes": ""})

    # RecordDialog dựng từ trường thật, đọc lại giá trị
    from smtjig.ui.page_settings import RecordDialog
    row = dict(db.q1("SELECT * FROM materials WHERE name='SUS304'"))
    dlg = RecordDialog("Sửa", mtab.fields, row)
    v = dlg.values()
    assert v["name"] == "SUS304" and v["max_temp"] is None and abs(v["fz"] - 0.02) < 1e-9
    dlg.set_value("name", "")
    assert dlg.check()


def test_settings_real_costs_and_factors(qapp, db, no_popups, tmp_path):
    from smtjig.ui.page_settings import SettingsPage
    w = SettingsPage(db)
    # sửa vật liệu -> đánh dấu số thật
    mtab = w.materials_tab
    assert mtab.table_view.select_where(lambda r: r["name"] == "POM")
    assert mtab.edit({"price_per_dm3": 170000})
    assert db.q1("SELECT verified FROM materials WHERE name='POM'")["verified"] == 1
    # xuất / nhập bảng giá
    p = w.export_prices(tmp_path / "gia.xlsx")
    assert p and Path(p).exists()
    res = w.import_prices(p)
    assert res is not None and not res["errors"]
    # hệ số
    w.sp_f_mach.setValue(1.25)
    w.sp_late_warn.setValue(3)
    assert w.save_factors()
    assert db.get_setting("time_factor_machining") == "1.25" and db.get_setting("late_warn_days") == "3"
    assert w.recalibrate() == {}
    assert "Gia công CNC" in w.lb_accuracy.text()
    # lưu lịch -> chi phí nhân công là số thật
    assert w.save_calendar()
    assert db.get_setting("labor_cost_verified") == "1"


def test_dashboard_late_risk_alerts(qapp, db, no_popups):
    from test_orders_helpers import make_order
    from smtjig.planning import scheduler as sch
    from smtjig.ui.page_dashboard import DashboardPage
    oid, _ = make_order(db, due_days=-2)
    sch.create_jobs_for_order(db, oid)
    w = DashboardPage(db)
    w._refresh()
    texts = [w.alerts.item(i).text() for i in range(w.alerts.count())]
    assert any("ĐÃ TRỄ HẠN" in t for t in texts)
    assert any("SỐ GIẢ ĐỊNH" in t for t in texts)


# ============================================================================ xác nhận kích thước + hình bảng mạch
def test_dims_dialog_board_link_and_unsure(qapp, db, tmp_path):
    """Chọn dòng <-> tô sáng linh kiện trên hình; "Chưa chắc" -> nhớ giá trị nhưng vẫn hỏi lại."""
    from smtjig import orders as O, workflow as W
    from smtjig.library.components import ComponentLibrary
    from smtjig.ui.order_dialogs import ComponentDimsDialog
    sample = Path(__file__).resolve().parents[1] / "samples" / "demo_board.zip"
    oid = O.create_order(db, "Khách A", "wave_pallet", 1, requested_date="2027-01-30")
    board, _ = W.import_board_files(db, oid, [sample])
    dlg = ComponentDimsDialog(db, oid, board)
    # bảng -> hình
    dlg.table.setCurrentCell(0, 0)
    r0 = dlg.rows[0]
    assert dlg.board_view.highlight == set(r0["refs"])
    # hình -> bảng: nhấp vào 1 linh kiện có package khác dòng đầu
    other = next(c for c in board.components if c.package != r0["package"])
    hit = dlg.board_view.component_at(other.x, other.y)
    assert hit is not None
    dlg._component_clicked(hit.ref)
    assert dlg.rows[dlg.table.currentRow()]["package"] == hit.package
    assert dlg.board_view.focus_ref == hit.ref and hit.ref in dlg.board_view.highlight
    # lưu với "Chưa chắc" cho dòng đang chọn, các dòng khác chắc chắn
    pkg = hit.package
    for r in dlg.rows:
        r["unsure"].setChecked(r["package"] == pkg)
        if r["package"] == pkg:
            r["spins"][2].setValue(r["spins"][2].value() + 0.2)
    dlg.save()
    assert dlg.result() == QDialog.Accepted
    info = ComponentLibrary(db).lookup(pkg)
    assert info["source"] == "tentative" and info["confidence"] < 0.5
    b2 = W.load_board(db, oid)
    need = {c.package for c in W.components_to_confirm(b2)}
    assert pkg in need  # package "chưa chắc" vẫn còn phải xác nhận ở lần sau
    # thiết kế: linh kiện chưa chắc được cộng thêm chiều cao an toàn
    _, design, _, _ = W.make_preliminary_design(db, oid)
    assert any("Chiều cao chưa chắc" in n for n in design.notes)
