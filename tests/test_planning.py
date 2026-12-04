from datetime import date, datetime, timedelta

import pytest
from openpyxl import load_workbook

from smtjig import orders
from smtjig.planning import calendar as wcal
from smtjig.planning import scheduler as sch
from smtjig.purchasing import service as pur
from test_orders_helpers import make_order

MONDAY = datetime(2026, 12, 7, 8, 0)     # Thứ 2


# ------------------------------------------------------------------ lịch làm việc
def test_calendar_basic(db):
    cal = wcal.WorkCalendar.from_db(db)
    assert cal.minutes_per_day == 480 and cal.start_minute == 480
    sat = datetime(2026, 12, 12, 15, 0)          # Thứ 7 - vẫn làm (work_days mặc định 0..5)
    assert wcal.next_work_moment(sat, db) == sat
    sun = datetime(2026, 12, 13, 10, 0)
    assert wcal.next_work_moment(sun, db) == datetime(2026, 12, 14, 8, 0)
    assert wcal.next_work_moment(datetime(2026, 12, 7, 17, 0), db) == datetime(2026, 12, 8, 8, 0)
    assert wcal.next_work_moment(datetime(2026, 12, 7, 6, 0), db) == datetime(2026, 12, 7, 8, 0)
    # 8h làm: 8:00 → 16:00
    assert wcal.add_work_minutes(MONDAY, 480, db) == datetime(2026, 12, 7, 16, 0)
    assert wcal.add_work_minutes(MONDAY, 540, db) == datetime(2026, 12, 8, 9, 0)
    assert wcal.add_work_minutes(datetime(2026, 12, 12, 15, 0), 120, db) == datetime(2026, 12, 14, 9, 0)
    assert wcal.work_minutes_between(MONDAY, datetime(2026, 12, 8, 9, 0), db) == 540


def test_calendar_settings_holidays(db):
    db.set_setting("work_days", "0,1,2,3,4")
    db.set_setting("holidays", "2026-12-08, 2027-01-01")
    db.set_setting("shifts_per_day", "2")
    cal = wcal.WorkCalendar.from_db(db)
    assert cal.minutes_per_day == 960
    assert not cal.is_work_day(date(2026, 12, 8)) and not cal.is_work_day(date(2026, 12, 12))
    assert wcal.add_work_days(date(2026, 12, 7), 1, db) == date(2026, 12, 9)
    assert wcal.add_work_days(date(2026, 12, 11), 1, db) == date(2026, 12, 14)
    assert wcal.add_work_days(date(2026, 12, 9), -1, db) == date(2026, 12, 7)
    assert wcal.work_days_between(date(2026, 12, 7), date(2026, 12, 14), db) == 4
    d = date(2026, 12, 7)
    for n in range(0, 12):
        assert wcal.work_days_between(d, wcal.add_work_days(d, n, db), db) == n
    # 2 ca: 8:00 → 24:00
    assert wcal.add_work_minutes(MONDAY, 960, db) == datetime(2026, 12, 8, 0, 0)
    assert wcal.add_work_minutes(MONDAY, 961, db) == datetime(2026, 12, 9, 8, 1)


# ------------------------------------------------------------------ tạo job
def test_create_jobs_for_order(db):
    oid, d = make_order(db, qty=2)
    ids = sch.create_jobs_for_order(db, oid)
    jobs = db.q("SELECT * FROM production_jobs WHERE order_id=? ORDER BY id", (oid,))
    assert len(ids) == len(jobs) == 5            # 3 gia công + lắp ráp + QC
    mach = [j for j in jobs if j["kind"] == "machining"]
    assert [j["title"] for j in mach] == ["P01 - Tấm đế pallet - MẶT TRÊN", "P01 - Tấm đế pallet - MẶT DƯỚI",
                                          "P02 - Nắp ép - MẶT TRÊN"]
    # P01: qty 2 bộ × 1 = 2; setup 20 + cut 30*2
    assert mach[0]["qty"] == 2 and mach[0]["est_minutes"] == pytest.approx(80)
    assert mach[1]["est_minutes"] == pytest.approx(20 + 15 * 2)
    assert mach[2]["qty"] == 4 and mach[2]["est_minutes"] == pytest.approx(20 + 30 * 4)
    assert mach[0]["material"] == "Durostone 5mm" and mach[2]["material"] == "Nhôm 6061 8mm"
    asm = [j for j in jobs if j["kind"] == "assembly"][0]
    assert asm["est_minutes"] == pytest.approx(45 * 2)
    assert db.q1("SELECT kind FROM machines WHERE id=?", (asm["machine_id"],))["kind"] == "assembly"
    assert any(j["kind"] == "qc" for j in jobs)
    # gọi lại không nhân đôi
    sch.create_jobs_for_order(db, oid)
    assert db.q1("SELECT COUNT(*) n FROM production_jobs WHERE order_id=?", (oid,))["n"] == 5


def _three_orders(db):
    res = []
    for due, cust, mat in [(20, "Khách Xa", "Durostone"), (5, "Khách Gấp", "FR4"), (12, "Khách Vừa", "Durostone")]:
        oid, _ = make_order(db, customer=cust, due_days=due, qty=3, material=mat)
        sch.create_jobs_for_order(db, oid)
        res.append(oid)
    return res


def _check_schedule(db, cal):
    rows = db.q("SELECT j.*, cp.side FROM production_jobs j LEFT JOIN cam_programs cp ON cp.id=j.cam_program_id")
    by_m = {}
    for r in rows:
        assert r["planned_start"] and r["planned_end"] and r["machine_id"], dict(r)
        s, e = datetime.fromisoformat(r["planned_start"]), datetime.fromisoformat(r["planned_end"])
        assert e >= s
        assert cal.is_work_time(s), r["planned_start"]
        assert cal.is_work_time(e, end=True), r["planned_end"]
        by_m.setdefault(r["machine_id"], []).append((s, e, r))
    # không chồng lấn trên cùng máy, seq tăng theo thời gian
    for m, lst in by_m.items():
        lst.sort(key=lambda t: t[0])
        for (s1, e1, r1), (s2, e2, r2) in zip(lst, lst[1:]):
            assert e1 <= s2, (r1["title"], r2["title"])
            assert r1["seq"] < r2["seq"]
    # ràng buộc thứ tự
    for r in rows:
        s = datetime.fromisoformat(r["planned_start"])
        if r["kind"] == "machining" and r["side"] == "bottom":
            top = db.q1("""SELECT j.planned_end FROM production_jobs j JOIN cam_programs cp ON cp.id=j.cam_program_id
                           WHERE j.jig_part_id=? AND cp.side='top'""", (r["jig_part_id"],))
            assert datetime.fromisoformat(top["planned_end"]) <= s
        if r["kind"] == "assembly":
            mend = db.q1("SELECT MAX(planned_end) e FROM production_jobs WHERE order_id=? AND kind='machining'",
                         (r["order_id"],))["e"]
            assert datetime.fromisoformat(mend) <= s
        if r["kind"] == "qc":
            aend = db.q1("SELECT planned_end FROM production_jobs WHERE order_id=? AND kind='assembly'",
                         (r["order_id"],))["planned_end"]
            assert datetime.fromisoformat(aend) <= s
    return by_m


def test_reschedule_three_orders(db):
    o_far, o_urgent, o_mid = _three_orders(db)
    summ = sch.reschedule(db, now=MONDAY)
    cal = wcal.WorkCalendar.from_db(db)
    _check_schedule(db, cal)
    assert summ["jobs"] == 15 and summ["late_jobs"] == 0 and summ["late_orders"] == []
    assert summ["makespan_end"] and summ["makespan_minutes"] > 0
    # EDD: đơn gấp hoàn thành gia công trước đơn xa
    def mend(oid):
        return db.q1("SELECT MAX(planned_end) e FROM production_jobs WHERE order_id=? AND kind='machining'",
                     (oid,))["e"]
    assert mend(o_urgent) < mend(o_far)
    first = db.q1("SELECT j.* FROM production_jobs j WHERE kind='machining' ORDER BY planned_start, id LIMIT 1")
    assert first["order_id"] == o_urgent
    # cả 2 máy CNC đều được dùng
    used = {r["machine_id"] for r in db.q("SELECT machine_id FROM production_jobs WHERE kind='machining'")}
    assert len(used) == 2
    q = sch.machine_queue(db)
    assert len(q) == 15 and all("machine_name" in r for r in q)
    one = sch.machine_queue(db, q[0]["machine_id"])
    assert [r["seq"] for r in one] == sorted(r["seq"] for r in one)


def test_machine_travel_respected(db):
    # phôi 700x450 chỉ vừa CNC-01 (800x500), không vừa CNC-02 (600x400)
    oid, _ = make_order(db, stock=(700.0, 450.0))
    sch.create_jobs_for_order(db, oid)
    sch.reschedule(db, now=MONDAY)
    big = db.q1("SELECT id FROM machines WHERE name='CNC-01'")["id"]
    for r in db.q("SELECT j.machine_id FROM production_jobs j JOIN jig_parts p ON p.id=j.jig_part_id "
                  "WHERE p.part_no='P01'"):
        assert r["machine_id"] == big


def _single_part_order(db, cust, due_days, material, cut=60.0, setup=30.0):
    oid = orders.create_order(db, cust, "router_fixture", 1, requested_date=date(2026, 12, 7) + timedelta(days=due_days))
    db.update("orders", oid, promised_date=(date(2026, 12, 7) + timedelta(days=due_days)).isoformat())
    pid = db.insert("jig_parts", order_id=oid, part_no="P01", name="Đế", material=material, thickness=10,
                    stock_x=200, stock_y=150, qty=1, make="cnc")
    db.insert("cam_programs", jig_part_id=pid, side="top", program_no=2000 + oid, path=f"O{2000 + oid}.NC",
              cut_minutes=cut, setup_minutes=setup)
    sch.create_jobs_for_order(db, oid)
    return oid


def test_material_grouping_reduces_setup(db):
    db.x("UPDATE machines SET active=0 WHERE name='CNC-02'")
    a = _single_part_order(db, "A", 10, "Durostone")
    b = _single_part_order(db, "B", 10, "FR4")
    c = _single_part_order(db, "C", 11, "Durostone")
    sch.reschedule(db, now=MONDAY)
    order = [r["order_id"] for r in db.q("SELECT order_id FROM production_jobs WHERE kind='machining' ORDER BY seq")]
    assert order == [a, c, b]                     # gom 2 job Durostone liền nhau
    jc = db.q1("SELECT * FROM production_jobs WHERE order_id=? AND kind='machining'", (c,))
    dur = (datetime.fromisoformat(jc["planned_end"]) - datetime.fromisoformat(jc["planned_start"])).total_seconds() / 60
    assert dur == pytest.approx(90 - 30 * 0.3)    # setup giảm 30%
    # tắt gom (factor=1, window=0): theo EDD thuần; C trễ hơn B
    sch.reschedule(db, now=MONDAY, setup_factor=1.0, group_window_days=-100)
    order2 = [r["order_id"] for r in db.q("SELECT order_id FROM production_jobs WHERE kind='machining' ORDER BY seq")]
    assert order2 == [a, b, c]


def test_grouping_never_makes_urgent_late(db):
    db.x("UPDATE machines SET active=0 WHERE name='CNC-02'")
    a = _single_part_order(db, "A", 0, "Durostone", cut=200)       # hạn hôm nay
    b = _single_part_order(db, "B", 0, "FR4", cut=200)             # hạn hôm nay, khác vật liệu
    c = _single_part_order(db, "C", 1, "Durostone", cut=200)
    summ = sch.reschedule(db, now=MONDAY)
    order = [r["order_id"] for r in db.q("SELECT order_id FROM production_jobs WHERE kind='machining' ORDER BY seq")]
    assert order[:2] == [a, b]
    assert summ["late_jobs"] >= 1                 # 460 phút cho 2 job hạn trong ngày → hợp lý vẫn báo trễ


def test_running_job_kept_and_assembly_waits_materials(db):
    oid, d = make_order(db, qty=2)
    sch.create_jobs_for_order(db, oid)
    pur.plan_materials_for_order(db, oid, d)      # kho trống → thiếu, chưa PO → chờ lead_days
    sch.reschedule(db, now=MONDAY)
    first = db.q1("SELECT * FROM production_jobs WHERE kind='machining' ORDER BY planned_start, id LIMIT 1")
    sch.start_job(db, first["id"], operator="Thợ A")
    assert orders.get_order(db, oid)["status"] == "machining"
    sch.reschedule(db, now=MONDAY)
    again = db.q1("SELECT * FROM production_jobs WHERE id=?", (first["id"],))
    assert again["status"] == "running" and again["machine_id"] == first["machine_id"] and again["seq"] == 1
    asm = db.q1("SELECT * FROM production_jobs WHERE order_id=? AND kind='assembly'", (oid,))
    ready = pur.material_ready_date(db, oid)
    assert ready > date.today()
    assert asm["status"] == "blocked"
    assert datetime.fromisoformat(asm["planned_start"]).date() >= ready


def test_start_finish_flow(db):
    oid, d = make_order(db, qty=1)
    sch.create_jobs_for_order(db, oid)
    pur.plan_materials_for_order(db, oid, d)
    sch.reschedule(db)
    jobs = {(j["kind"], j["title"]): j["id"] for j in db.q("SELECT * FROM production_jobs WHERE order_id=?", (oid,))}
    bottom = [v for k, v in jobs.items() if "MẶT DƯỚI" in k[1]][0]
    with pytest.raises(ValueError):
        sch.start_job(db, bottom)                 # chưa xong mặt trên
    mach = [v for k, v in jobs.items() if k[0] == "machining"]
    asm = [v for k, v in jobs.items() if k[0] == "assembly"][0]
    qc = [v for k, v in jobs.items() if k[0] == "qc"][0]
    with pytest.raises(ValueError):
        sch.start_job(db, asm)
    for jid in sorted(mach, key=lambda i: i == bottom):
        sch.start_job(db, jid, "Thợ B")
        sch.finish_job(db, jid)
    assert orders.get_order(db, oid)["status"] == "assembly"
    p = sch.order_progress(db, oid)
    assert 0 < p["percent"] < 100 and p["jobs_done"] == 3
    with pytest.raises(ValueError):
        sch.start_job(db, asm)                    # vật tư chưa về
    for po in pur.auto_create_pos(db):
        for ln in db.q("SELECT * FROM po_lines WHERE po_id=?", (po,)):
            pur.receive(db, ln["id"], ln["qty"], "Kho")
    sch.start_job(db, asm)
    sch.finish_job(db, asm)
    sch.start_job(db, qc)
    sch.finish_job(db, qc)
    assert orders.get_order(db, oid)["status"] == "waiting_delivery"
    assert sch.order_progress(db, oid)["percent"] == 100


def test_estimate_delivery(db):
    _three_orders(db)
    sch.reschedule(db, now=MONDAY)
    mach = [{"title": "Đế", "minutes": 300, "material": "Durostone 5mm", "stock_x": 300, "stock_y": 200},
            {"title": "Nắp", "minutes": 120, "material": "Nhôm 6061 8mm", "stock_x": 150, "stock_y": 60}]
    before = db.q("SELECT id, planned_start, planned_end FROM production_jobs ORDER BY id")
    r = sch.estimate_delivery(db, mach, assembly_minutes=120, purchase_lead_days=3, start=MONDAY)
    after = db.q("SELECT id, planned_start, planned_end FROM production_jobs ORDER BY id")
    assert [tuple(x) for x in before] == [tuple(x) for x in after]        # không ghi DB
    cal = wcal.WorkCalendar.from_db(db)
    assert r["materials_ready"] == cal.add_work_days(MONDAY.date(), 3)
    assert r["machining_end"] > MONDAY
    assert r["assembly_end"] >= r["machining_end"]
    assert r["assembly_end"] >= cal.day_start(r["materials_ready"])
    assert r["delivery_date"] == cal.add_work_days(r["assembly_end"].date(), 1)
    assert r["queue_minutes_before"] > 0 and len(r["details"]) == 3
    # hàng đợi rỗng → sớm hơn hoặc bằng
    db.x("DELETE FROM production_jobs")
    r2 = sch.estimate_delivery(db, mach, assembly_minutes=120, purchase_lead_days=0, start=MONDAY)
    assert r2["delivery_date"] <= r["delivery_date"]
    assert r2["queue_minutes_before"] == 0
    assert r2["machining_end"] <= cal.add_work_minutes(MONDAY, 300)


def test_export_work_sheet_xlsx(db, tmp_path):
    _three_orders(db)
    sch.reschedule(db, now=MONDAY)
    p = sch.export_work_sheet_xlsx(db, tmp_path / "bang_gia_cong.xlsx")
    wb = load_workbook(p)
    assert {"CNC-01", "CNC-02", "Tổ lắp ráp"} <= set(wb.sheetnames)
    ws = wb["CNC-01"]
    assert [c.value for c in ws[5]] == sch.WORK_SHEET_HEADERS
    assert ws.page_setup.orientation == "landscape"
    vals = [str(c.value) for row in ws.iter_rows(min_row=6) for c in row if c.value]
    assert any(v.startswith("O1") and ".NC" in v for v in vals)
    assert any("Dao phay" in v for v in vals)
    p2 = sch.export_work_sheet_xlsx(db, tmp_path / "may1.xlsx",
                                    machine_id=db.q1("SELECT id FROM machines WHERE name='CNC-02'")["id"])
    assert load_workbook(p2).sheetnames == ["CNC-02"]
