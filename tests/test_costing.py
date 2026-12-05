"""Nhóm E: số liệu chi phí thật, giờ máy thực tế + hệ số, cảnh báo trễ hạn."""
import csv
from datetime import datetime, timedelta

import pytest
from openpyxl import load_workbook

from smtjig import costdata
from smtjig.db import Database
from smtjig.planning import actuals as A
from smtjig.planning import risk as R
from smtjig.planning import scheduler as sch
from test_orders_helpers import make_order


# ------------------------------------------------------------------ 15. số liệu thật
def test_assumed_items_and_import_export(db, tmp_path):
    items = costdata.assumed_items(db)
    assert any("Durostone" in s for s in items) and any("CNC-01" in s for s in items)
    assert any("nhân công" in s for s in items)
    assert costdata.assumed_items(db, {"POM"})[0].startswith("Vật liệu POM")

    xl = costdata.export_template(db, tmp_path / "gia.xlsx")
    wb = load_workbook(xl)
    ws = wb["Vat lieu"]
    hdr = [c.value for c in ws[1]]
    assert hdr[0] == "Vat lieu" and hdr[-1] == "Trang thai"
    # sửa giá Durostone + thêm vật liệu mới + 1 dòng lỗi, sửa giờ máy CNC-01
    for row in ws.iter_rows(min_row=2):
        if row[0].value == "Durostone":
            row[1].value = "420.000"
            row[3].value = "0,035"
    ws.append(["G10", 380000, 160, 0.03, 0.4, 1.9])
    ws.append(["Loi", 1000, 99999])
    wb["May"].append(["CNC-99", 1])
    for row in wb["May"].iter_rows(min_row=2):
        if row[0].value == "CNC-01":
            row[1].value = 210000
    wb.save(xl)

    res = costdata.import_cost_data(db, xl)
    assert res["materials"] == 2 and res["added"] == 1 and res["machines"] == 1
    assert len(res["errors"]) == 2
    d = db.q1("SELECT * FROM materials WHERE name='Durostone'")
    assert d["price_per_dm3"] == 420000 and d["fz"] == pytest.approx(0.035) and d["verified"] == 1
    assert d["vc"] == 150                                  # ô trống giữ nguyên
    assert db.q1("SELECT verified FROM materials WHERE name='G10'")["verified"] == 1
    assert db.q1("SELECT hourly_cost, verified FROM machines WHERE name='CNC-01'")["hourly_cost"] == 210000
    assert not any("Durostone" in s for s in costdata.assumed_items(db))
    assert any("POM" in s for s in costdata.assumed_items(db))    # không sửa -> vẫn giả định
    # xác nhận số cũ đúng bằng cột Trang thai
    wb = load_workbook(costdata.export_template(db, tmp_path / "g2.xlsx"))
    for row in wb["Vat lieu"].iter_rows(min_row=2):
        if row[0].value == "POM":
            row[-1].value = "da nhap"
    wb.save(tmp_path / "g2.xlsx")
    assert costdata.import_cost_data(db, tmp_path / "g2.xlsx")["materials"] == 1
    assert not any("POM" in s for s in costdata.assumed_items(db))

    # CSV giờ máy
    p = tmp_path / "may.csv"
    with open(p, "w", encoding="utf-8-sig", newline="") as f:
        csv.writer(f).writerows([["May", "Don gia gio may (VND/gio)"], ["CNC-02", "180.000"]])
    assert costdata.import_cost_data(db, p)["machines"] == 1
    assert db.q1("SELECT hourly_cost FROM machines WHERE name='CNC-02'")["hourly_cost"] == 180000


def test_migration_adds_columns_to_old_db(tmp_path):
    import sqlite3
    path = tmp_path / "old.db"
    con = sqlite3.connect(path)
    con.executescript("CREATE TABLE settings(key TEXT PRIMARY KEY, value TEXT);"
                      "INSERT INTO settings VALUES('company_name','X');"
                      "CREATE TABLE materials(id INTEGER PRIMARY KEY, name TEXT);")
    con.commit()
    con.close()
    d = Database(path)
    cols = {r["name"] for r in d.q("PRAGMA table_info(materials)")}
    assert "verified" in cols
    assert d.get_setting("time_factor_machining") == "1"
    assert d.q1("SELECT value FROM settings WHERE key='late_warn_days'")["value"] == "2"
    d.close()


# ------------------------------------------------------------------ 16. giờ thực tế + hệ số
def _mach_jobs(db, oid):
    return db.q("SELECT * FROM production_jobs WHERE order_id=? AND kind='machining' ORDER BY id", (oid,))


def test_actuals_calibrate_and_used_in_schedule(db):
    oid, _ = make_order(db, qty=1)
    sch.create_jobs_for_order(db, oid)
    jobs = _mach_jobs(db, oid)
    assert len(jobs) == 3
    base_end = datetime.fromisoformat(sch.reschedule(db, now=datetime(2026, 12, 7, 8))["makespan_end"])

    # 2 việc chưa đủ mẫu (tối thiểu 3) -> hệ số giữ 1
    for j in jobs[:2]:
        sch.start_job(db, j["id"]) if j == jobs[0] else None
        sch.finish_job(db, j["id"], actual_minutes=j["est_minutes"] * 1.5)
    assert A.time_factor(db, "machining") == 1.0
    sch.finish_job(db, jobs[2]["id"], actual_minutes=jobs[2]["est_minutes"] * 1.5)
    assert A.time_factor(db, "machining") == pytest.approx(1.5)
    st = A.accuracy(db)["machining"]
    assert st["count"] == 3 and st["ratio"] == pytest.approx(1.5)
    assert db.get_setting("time_factor_machining_at")
    rows = A.order_actuals(db, oid)
    assert all(r["ratio"] == pytest.approx(1.5) for r in rows if r["kind"] == "machining")
    assert any("Giờ thực tế" in h["event"] for h in db.q("SELECT event FROM order_history WHERE order_id=?", (oid,)))

    # đơn mới: lịch máy dùng hệ số -> kéo dài hơn
    oid2, _ = make_order(db, qty=1, customer="Khách 2")
    sch.create_jobs_for_order(db, oid2)
    res = sch.reschedule(db, now=datetime(2026, 12, 7, 8))
    j2 = _mach_jobs(db, oid2)[0]
    dur = (datetime.fromisoformat(j2["planned_end"]) - datetime.fromisoformat(j2["planned_start"]))
    assert dur.total_seconds() / 60 == pytest.approx(j2["est_minutes"] * 1.5, abs=1)
    assert j2["est_minutes"] == jobs[0]["est_minutes"]          # số gốc không bị nhân
    assert res["makespan_end"]
    assert base_end  # dùng biến

    # sửa giờ thực tế không hợp lệ
    with pytest.raises(ValueError):
        A.record_actual(db, jobs[0]["id"], 0)
    # tắt tự chỉnh -> hệ số đứng yên
    db.set_setting("auto_calibrate", "0")
    A.record_actual(db, jobs[0]["id"], jobs[0]["est_minutes"] * 3)
    assert A.time_factor(db, "machining") == pytest.approx(1.5)
    assert A.calibrate(db)["machining"] > 1.5


def test_finish_job_measures_and_zero_skips(db):
    oid, _ = make_order(db, qty=1)
    sch.create_jobs_for_order(db, oid)
    j0, j1 = _mach_jobs(db, oid)[:2]
    sch.start_job(db, j0["id"])
    sch.finish_job(db, j0["id"], actual_minutes=0)            # 0 = không ghi
    assert db.q1("SELECT actual_minutes FROM production_jobs WHERE id=?", (j0["id"],))["actual_minutes"] is None
    # tự đo: giả lập bắt đầu 2 giờ làm việc trước
    db.update("production_jobs", j1["id"], status="running", started_at="2026-12-07 08:00:00")
    m = A.measured_minutes(db, "2026-12-07 08:00:00", "2026-12-07 10:00:00")
    assert m == pytest.approx(120)


def test_estimate_order_uses_factor_and_warns_assumptions(db):
    from smtjig import workflow as W
    from smtjig import orders
    oid, d = make_order(db, qty=1, approve=False)
    e1 = W.estimate_order(db, oid, d)
    assert any("Số giả định" in w for w in e1["warnings"]) and e1["assumptions"]
    db.set_setting("time_factor_machining", "2")
    e2 = W.estimate_order(db, oid, d)
    assert e2["machining_minutes"] == pytest.approx(e2["machining_minutes_raw"] * 2, abs=0.2)
    assert e2["machining_cost"] > e1["machining_cost"] * 1.9
    assert e2["suggested_unit_price"] > e1["suggested_unit_price"]
    assert orders.get_order(db, oid)["est_cost"] == e2["total_cost"]


# ------------------------------------------------------------------ 17. cảnh báo trễ hạn
def test_late_risks_levels(db):
    now = datetime.now()
    # đơn đã quá hạn
    late, _ = make_order(db, due_days=-3, customer="Khách trễ")
    sch.create_jobs_for_order(db, late)
    # đơn hạn quá gần so với khối lượng -> sẽ trễ
    tight, _ = make_order(db, due_days=0, customer="Khách gấp", qty=20)
    sch.create_jobs_for_order(db, tight)
    # đơn hạn rất xa -> không cảnh báo
    far, _ = make_order(db, due_days=90, customer="Khách xa")
    sch.create_jobs_for_order(db, far)
    # đơn đang báo giá, hạn 2 ngày nữa -> sát hạn
    quote, _ = make_order(db, due_days=2, customer="Khách báo giá", approve=False)
    db.x("UPDATE orders SET status='quoting' WHERE id=?", (quote,))
    db.x("DELETE FROM jig_parts WHERE order_id=?", (quote,))

    risks = {r["id"]: r for r in R.late_risks(db, now)}
    assert risks[late]["level"] == "late" and "Quá hạn" in risks[late]["reasons"][0]
    assert risks[tight]["level"] in ("high", "late")
    assert far not in risks
    assert risks[quote]["level"] == "medium"
    assert any("chưa chốt" in s.lower() for s in risks[quote]["reasons"])
    lv = [r["level"] for r in R.late_risks(db, now)]
    assert lv == sorted(lv, key=lambda x: R._RANK[x])


def test_late_risk_running_overrun(db):
    oid, _ = make_order(db, due_days=60)
    sch.create_jobs_for_order(db, oid)
    j = _mach_jobs(db, oid)[0]
    start = datetime.now() - timedelta(days=14)
    db.update("production_jobs", j["id"], status="running", started_at=start.strftime("%Y-%m-%d %H:%M:%S"))
    rk = {r["id"]: r for r in R.late_risks(db)}
    assert oid in rk and any("Vượt giờ" in s for s in rk[oid]["reasons"])
