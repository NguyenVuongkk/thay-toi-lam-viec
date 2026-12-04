from datetime import date

import pytest

from smtjig import orders
from smtjig.models import PurchasedItem
from smtjig.planning.calendar import add_work_days
from smtjig.purchasing import service as pur
from test_orders_helpers import make_design, make_order


def test_ensure_item(db):
    pi = PurchasedItem(code="PIN-D4", name="Chốt D4", category="pin", spec="D4h6 L12")
    a = pur.ensure_item(db, pi, unit_price=5000, lead_days=4)
    b = pur.ensure_item(db, pi, unit_price=5500)
    assert a == b
    r = db.q1("SELECT * FROM items WHERE id=?", (a,))
    assert r["unit_price"] == 5500 and r["lead_days"] == 4 and r["name"] == "Chốt D4"


def test_plan_materials_and_plates(db):
    oid, d = make_order(db, qty=2)
    pin = pur.ensure_item(db, d.purchased[0], unit_price=8000, lead_days=5)
    db.update("items", pin, stock_qty=5)                  # có sẵn 5 chốt
    rows = pur.plan_materials_for_order(db, oid, d)
    by = {r["code"]: r for r in rows}
    assert by["PIN-D3x10"]["qty_needed"] == 8 and by["PIN-D3x10"]["qty_allocated"] == 5
    assert by["SCR-M3x8"]["qty_needed"] == 16 and by["SCR-M3x8"]["qty_allocated"] == 0
    plates = [r for r in rows if r["category"] == "raw_plate"]
    assert len(plates) == 2
    duro = [p for p in plates if "Durostone" in p["name"]][0]
    assert duro["spec"] == "300x200x5" and duro["qty_needed"] == 2 and duro["unit"] == "tấm"
    # giá = 350000 đ/dm3 × 0.3 dm3
    assert duro["unit_price"] == pytest.approx(105000, abs=100)
    alu = [p for p in plates if "Nhôm" in p["name"]][0]
    assert alu["qty_needed"] == 4 and alu["spec"] == "150x60x8"
    assert db.q1("SELECT reserved_qty FROM items WHERE id=?", (pin,))["reserved_qty"] == 5
    # lập lại → không giữ hàng 2 lần
    pur.plan_materials_for_order(db, oid, d)
    assert db.q1("SELECT reserved_qty FROM items WHERE id=?", (pin,))["reserved_qty"] == 5
    assert db.q1("SELECT COUNT(*) n FROM order_materials WHERE order_id=?", (oid,))["n"] == 4
    st = pur.order_material_status(db, oid)
    assert not st["ready"] and {m["code"] for m in st["missing"]} >= {"PIN-D3x10", "SCR-M3x8"}
    assert st["expected_date"] == add_work_days(date.today(), 5, db)


def test_full_purchase_cycle(db):
    sup = pur.get_or_create_supplier(db, "Công ty Vật tư Minh Phát", phone="0243 999 888")
    oid, d = make_order(db, qty=2)
    pur.ensure_item(db, d.purchased[0], unit_price=8000, lead_days=5, supplier_id=sup)
    pur.ensure_item(db, d.purchased[1], unit_price=1500, lead_days=2, supplier_id=sup)
    pur.plan_materials_for_order(db, oid, d)
    sh = pur.shortages(db)
    assert {s["code"] for s in sh} == {"PIN-D3x10", "SCR-M3x8", "PHOI-DUROSTONE-5-300x200", "PHOI-NHOM6061-8-150x60"}
    assert all(s["to_buy"] == s["missing"] for s in sh)
    pos = pur.auto_create_pos(db)
    assert len(pos) == 2                                  # Minh Phát + "Chưa chọn NCC"
    names = {db.q1("SELECT s.name FROM purchase_orders p JOIN suppliers s ON s.id=p.supplier_id WHERE p.id=?",
                   (p,))["name"] for p in pos}
    assert names == {"Công ty Vật tư Minh Phát", pur.NO_SUPPLIER}
    po_mp = [p for p in pos if db.q1("SELECT supplier_id FROM purchase_orders WHERE id=?", (p,))["supplier_id"] == sup][0]
    po = db.q1("SELECT * FROM purchase_orders WHERE id=?", (po_mp,))
    assert po["status"] == "draft" and po["code"].startswith("PO-")
    assert po["expected_date"] == add_work_days(date.today(), 5, db).isoformat()
    # không tạo trùng
    assert pur.auto_create_pos(db) == []
    assert all(s["to_buy"] == 0 and s["on_order"] == s["missing"] for s in pur.shortages(db))
    pur.mark_po_sent(db, po_mp)
    assert db.q1("SELECT status FROM purchase_orders WHERE id=?", (po_mp,))["status"] == "sent"
    with pytest.raises(ValueError):
        pur.mark_po_sent(db, po_mp)
    pin_line = db.q1("SELECT pl.* FROM po_lines pl JOIN items i ON i.id=pl.item_id "
                     "WHERE pl.po_id=? AND i.code='PIN-D3x10'", (po_mp,))
    scr_line = db.q1("SELECT pl.* FROM po_lines pl JOIN items i ON i.id=pl.item_id "
                     "WHERE pl.po_id=? AND i.code='SCR-M3x8'", (po_mp,))
    assert pin_line["qty"] == 8 and pin_line["order_id"] == oid
    # nhận từng phần
    pur.receive(db, pin_line["id"], 3, received_by="Kho - Lan", note="Đợt 1")
    assert db.q1("SELECT status FROM purchase_orders WHERE id=?", (po_mp,))["status"] == "partial"
    it = db.q1("SELECT * FROM items WHERE code='PIN-D3x10'")
    assert it["stock_qty"] == 3 and it["reserved_qty"] == 3
    om = db.q1("SELECT * FROM order_materials WHERE order_id=? AND item_id=?", (oid, it["id"]))
    assert om["qty_allocated"] == 3
    exp = db.q("SELECT * FROM expenses WHERE po_id=?", (po_mp,))
    assert len(exp) == 1 and exp[0]["amount"] == 24000 and exp[0]["category"] == "purchase"
    assert exp[0]["order_id"] == oid
    # nhận đủ
    pur.receive(db, pin_line["id"], 5)
    pur.receive(db, scr_line["id"], 16)
    assert db.q1("SELECT status FROM purchase_orders WHERE id=?", (po_mp,))["status"] == "received"
    assert db.q1("SELECT stock_qty FROM items WHERE code='PIN-D3x10'")["stock_qty"] == 8
    assert db.q1("SELECT SUM(amount) s FROM expenses WHERE po_id=?", (po_mp,))["s"] == 8 * 8000 + 16 * 1500
    assert len(db.q("SELECT * FROM receipts")) == 3
    # phôi vẫn thiếu
    st = pur.order_material_status(db, oid)
    assert not st["ready"] and {m["code"] for m in st["missing"]} == {"PHOI-DUROSTONE-5-300x200",
                                                                      "PHOI-NHOM6061-8-150x60"}
    assert all(m["has_po"] for m in st["missing"])
    other = [p for p in pos if p != po_mp][0]
    for ln in db.q("SELECT * FROM po_lines WHERE po_id=?", (other,)):
        pur.receive(db, ln["id"], ln["qty"])
    st = pur.order_material_status(db, oid)
    assert st["ready"] and st["missing"] == []
    assert pur.material_ready_date(db, oid) == date.today()
    # giao hàng → xuất kho
    orders.record_delivery(db, oid, 2, make_pdf=False)
    it = db.q1("SELECT * FROM items WHERE code='PIN-D3x10'")
    assert it["stock_qty"] == 0 and it["reserved_qty"] == 0
    assert pur.consume_order_materials(db, oid) is False   # không xuất 2 lần


def test_receive_allocates_to_other_orders_and_errors(db):
    o1, d1 = make_order(db, customer="K1", due_days=10)
    o2, d2 = make_order(db, customer="K2", due_days=3)
    pur.plan_materials_for_order(db, o1, d1)
    pur.plan_materials_for_order(db, o2, d2)
    pos = pur.auto_create_pos(db)
    line = db.q1(f"SELECT pl.* FROM po_lines pl JOIN items i ON i.id=pl.item_id WHERE i.code='PIN-D3x10' "
                 f"AND pl.order_id=?", (o1,))
    pur.receive(db, line["id"], line["qty"])            # hàng của PO đơn 1 về → ưu tiên đơn 1
    a1 = db.q1("SELECT qty_allocated FROM order_materials om JOIN items i ON i.id=om.item_id "
               "WHERE om.order_id=? AND i.code='PIN-D3x10'", (o1,))["qty_allocated"]
    assert a1 == 8
    with pytest.raises(ValueError):
        pur.receive(db, line["id"], 0)
    with pytest.raises(KeyError):
        pur.receive(db, 99999, 1)
    assert pos


def test_no_duplicate_with_existing_po(db):
    oid, d = make_order(db)
    pur.plan_materials_for_order(db, oid, d)
    pin = db.q1("SELECT id FROM items WHERE code='PIN-D3x10'")["id"]
    po = db.insert("purchase_orders", code="PO-MANUAL", status="sent", created_at="2026-12-01 08:00:00")
    db.insert("po_lines", po_id=po, item_id=pin, qty=5, unit_price=8000)     # PO chung, không gắn đơn
    sh = {s["code"]: s for s in pur.shortages(db)}
    assert sh["PIN-D3x10"]["missing"] == 8 and sh["PIN-D3x10"]["on_order"] == 5 and sh["PIN-D3x10"]["to_buy"] == 3
    pur.auto_create_pos(db)
    q = db.q1("SELECT SUM(qty) s FROM po_lines WHERE item_id=? AND po_id!=?", (pin, po))["s"]
    assert q == 3


def test_estimates_for_quote(db):
    d = make_design("BG", quantity=2)
    cost0 = pur.estimate_material_cost(db, d)
    assert cost0 > 0                                     # chỉ phôi (chưa có giá chốt/vít)
    pur.ensure_item(db, d.purchased[0], unit_price=8000, lead_days=5)
    pur.ensure_item(db, d.purchased[1], unit_price=1500, lead_days=2)
    cost = pur.estimate_material_cost(db, d)
    assert cost == pytest.approx(cost0 + 8 * 8000 + 16 * 1500)
    assert pur.purchase_lead_days(db, d) == 5
    for pi in d.purchased:
        db.x("UPDATE items SET stock_qty=100 WHERE code=?", (pi.code,))
    db.set_setting("plate_lead_days", "2")
    assert pur.purchase_lead_days(db, d) == 2           # chỉ còn chờ phôi
