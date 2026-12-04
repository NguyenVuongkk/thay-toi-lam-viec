from datetime import date, datetime, timedelta

import pytest
from openpyxl import load_workbook

from smtjig import orders
from smtjig.reports import stats
from test_orders_helpers import make_order


def _data(db):
    o1, _ = make_order(db, customer="Khách Một", qty=2, price=10_000_000)
    o2, _ = make_order(db, customer="Khách Hai", qty=3, price=5_000_000)
    o3, _ = make_order(db, customer="Khách Ba", qty=1, price=7_000_000, due_days=-5)   # quá hạn
    orders.record_delivery(db, o1, 1, delivered_at="2025-03-10 10:00:00", make_pdf=False)
    orders.record_delivery(db, o1, 1, delivered_at="2025-04-02 09:00:00", make_pdf=False)
    orders.record_delivery(db, o2, 3, delivered_at="2025-04-20 15:00:00", make_pdf=False)
    orders.record_delivery(db, o2, 1, delivered_at="2024-12-20 15:00:00", make_pdf=False)  # năm khác
    orders.record_payment(db, o1, 20_000_000, paid_at="2025-04-05")
    orders.record_payment(db, o2, 6_000_000, paid_at="2025-02-01")
    orders.add_expense(db, "purchase", 3_000_000, "2025-03-01")
    orders.add_expense(db, "labor", 4_000_000, "2025-04-30 17:00:00")
    orders.add_expense(db, "electricity", 1_000_000, "2025-04-15")
    orders.add_expense(db, "rent", 9_999_999, "2026-04-15")
    return o1, o2, o3


def test_counts_and_overdue(db):
    o1, o2, o3 = _data(db)
    c = stats.order_counts_by_status(db)
    assert c["delivered"] == 2 and c["machining"] == 1 and c["quoting"] == 0
    od = stats.orders_overdue(db)
    assert [o["id"] for o in od] == [o3] and od[0]["days_late"] == 5


def test_monthly_figures(db):
    _data(db)
    rev = stats.monthly_revenue(db, 2025)
    assert rev[2] == 10_000_000 and rev[3] == 10_000_000 + 15_000_000 and sum(rev) == 35_000_000
    assert stats.monthly_revenue(db, 2024)[11] == 5_000_000
    pay = stats.monthly_payments(db, 2025)
    assert pay[1] == 6_000_000 and pay[3] == 20_000_000
    costs = stats.monthly_costs(db, 2025)
    assert costs["purchase"][2] == 3_000_000 and costs["labor"][3] == 4_000_000
    assert costs["electricity"][3] == 1_000_000 and "rent" not in costs
    prof = stats.monthly_profit(db, 2025)
    assert prof[2] == 7_000_000 and prof[3] == 20_000_000 and prof[0] == 0
    top = stats.top_customers(db, 2025, n=5)
    assert [t["name"] for t in top] == ["Khách Một", "Khách Hai"]
    assert top[0]["revenue"] == 20_000_000 and top[1]["revenue"] == 15_000_000
    s = stats.year_summary(db, 2025)
    assert s == {"revenue": 35_000_000, "payments": 26_000_000, "costs": 8_000_000, "profit": 27_000_000}


def test_machine_utilization(db):
    oid, _ = make_order(db)
    m = db.q1("SELECT id FROM machines WHERE name='CNC-01'")["id"]
    now = datetime(2026, 12, 9, 16, 0)       # Thứ 4
    db.insert("production_jobs", order_id=oid, kind="machining", title="x", machine_id=m, status="done",
              started_at="2026-12-08 08:00:00", finished_at="2026-12-08 12:00:00")
    db.insert("production_jobs", order_id=oid, kind="machining", title="y", machine_id=m, status="running",
              started_at="2026-12-09 12:00:00")
    mu = {r["name"]: r for r in stats.machine_utilization(db, days=7, now=now)}
    assert mu["CNC-01"]["busy_minutes"] == 480 and mu["CNC-01"]["jobs"] == 2
    assert mu["CNC-02"]["busy_minutes"] == 0
    assert 0 < mu["CNC-01"]["utilization"] < 100


def test_chart_and_excel(db, tmp_path):
    _data(db)
    png = stats.chart_png(db, 2025, tmp_path / "bieu_do.png")
    assert png.exists() and png.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    x = stats.export_report_xlsx(db, 2025, tmp_path / "bao_cao.xlsx")
    wb = load_workbook(x)
    assert wb.sheetnames == ["Tổng hợp", "Trạng thái đơn", "Khách hàng", "Đơn trễ hạn", "Hiệu suất máy"]
    ws = wb["Tổng hợp"]
    hdr = [c.value for c in ws[4]]
    assert hdr[:3] == ["Tháng", "Doanh thu", "Thu tiền"] and hdr[-1] == "Lợi nhuận"
    assert ws.cell(row=8, column=2).value == 25_000_000           # tháng 4
    assert ws.cell(row=17, column=1).value == "Cả năm" and ws.cell(row=17, column=len(hdr)).value == 27_000_000
    assert len(ws._images) == 1
    assert not (tmp_path / "bao_cao.chart.png").exists()
