from datetime import date, timedelta
from pathlib import Path

import pytest

from smtjig import orders
from smtjig.models import ORDER_STATUSES
from test_orders_helpers import make_design, make_order


def test_customer_get_or_create(db):
    a = orders.get_or_create_customer(db, "Công ty Bình Minh", phone="0901")
    b = orders.get_or_create_customer(db, "Công ty Bình Minh", address="Hải Phòng")
    assert a == b
    r = db.q1("SELECT * FROM customers WHERE id=?", (a,))
    assert r["phone"] == "0901" and r["address"] == "Hải Phòng"
    with pytest.raises(ValueError):
        orders.get_or_create_customer(db, "  ")


def test_create_order_codes_and_files(db, tmp_path):
    o1 = orders.create_order(db, "Khách A", "wave_pallet", 3, board_name="B1", unit_price=1_000_000)
    o2 = orders.create_order(db, "Khách A", "reflow_carrier", 1)
    c1, c2 = orders.get_order(db, o1)["code"], orders.get_order(db, o2)["code"]
    ym = date.today().strftime("%y%m")
    assert c1 == f"DH-{ym}-001" and c2 == f"DH-{ym}-002"
    with pytest.raises(ValueError):
        orders.create_order(db, "Khách A", "khong_co", 1)
    src = tmp_path / "board.gbr"
    src.write_text("G04 test*")
    p = orders.add_order_file(db, o1, src, "gerber")
    p2 = orders.add_order_file(db, o1, src, "gerber")
    assert p.exists() and p2.exists() and p != p2
    assert p.parent == orders.order_dir(db, o1) / "input"
    assert len(orders.order_files(db, o1)) == 2


def test_status_history_and_list(db):
    oid = orders.create_order(db, "Công ty Hoàng Long", "print_support", 2, board_name="PWR-01",
                              requested_date=date.today() - timedelta(days=3))
    orders.set_status(db, oid, "machining", "khách chốt")
    with pytest.raises(ValueError):
        orders.set_status(db, oid, "xyz")
    hist = orders.order_history(db, oid)
    assert any("Đang gia công" in h["event"] and "khách chốt" in h["event"] for h in hist)
    o = orders.get_order(db, oid)
    assert o["confirmed_at"]
    lst = orders.list_orders(db)
    assert lst[0]["customer_name"] == "Công ty Hoàng Long"
    assert lst[0]["jig_type_name"] == "Jig đỡ in kem"
    assert lst[0]["status_name"] == ORDER_STATUSES["machining"]
    assert lst[0]["overdue"] is True
    assert orders.list_orders(db, status="machining")[0]["id"] == oid
    assert orders.list_orders(db, status="delivered") == []
    assert len(orders.list_orders(db, search="Hoàng")) == 1
    assert len(orders.list_orders(db, search="PWR")) == 1
    assert orders.list_orders(db, search="không-có") == []


def test_design_versions_and_approve(db, tmp_path):
    oid = orders.create_order(db, "Khách B", "wave_pallet", 2)
    code = orders.get_order(db, oid)["code"]
    pdf = tmp_path / "ban_ve.pdf"
    pdf.write_bytes(b"%PDF-1.4 test")
    d1 = orders.save_design(db, oid, make_design(code), pdf=pdf)
    assert orders.get_order(db, oid)["status"] == "design_review"
    d2 = orders.save_design(db, oid, make_design(code, quantity=5))
    row, des = orders.latest_design(db, oid)
    assert row["id"] == d2 and row["version"] == 2 and des.params["quantity"] == 5
    assert des.parts[0].name == "Tấm đế pallet"
    r1 = db.q1("SELECT drawing_pdf FROM designs WHERE id=?", (d1,))
    assert Path(r1["drawing_pdf"]).exists()
    orders.approve_design(db, oid, "Đồng ý")
    o = orders.get_order(db, oid)
    assert o["design_approved_at"] and o["status"] == "machining"
    assert orders.latest_design(db, oid)[0]["approved_at"]
    assert orders.latest_design(db, 9999) is None


def test_delivery_partial_then_full(db):
    oid, _ = make_order(db, qty=3)
    d1 = orders.record_delivery(db, oid, 1, receiver="Nguyễn Văn Hùng")
    r = db.q1("SELECT * FROM deliveries WHERE id=?", (d1,))
    assert r["code"].startswith("GH-") and Path(r["pdf_path"]).exists()
    assert orders.get_order(db, oid)["status"] != "delivered"
    orders.record_delivery(db, oid, 2, receiver="Nguyễn Văn Hùng", note="Đợt cuối")
    o = orders.get_order(db, oid)
    assert o["status"] == "delivered" and o["delivered_at"] and o["delivered_qty"] == 3
    with pytest.raises(ValueError):
        orders.record_delivery(db, oid, 0)


def test_payment_and_expense(db):
    oid, _ = make_order(db, qty=2, price=10_000_000)
    orders.record_payment(db, oid, 8_000_000, note="Tạm ứng")
    bal = orders.order_balance(db, oid)
    assert bal == {"amount": 20_000_000, "paid": 8_000_000, "remaining": 12_000_000}
    eid = orders.add_expense(db, "tooling", 1_500_000, "2026-03-05", note="Mua dao")
    e = db.q1("SELECT * FROM expenses WHERE id=?", (eid,))
    assert e["spent_at"].startswith("2026-03-05") and e["amount"] == 1_500_000
