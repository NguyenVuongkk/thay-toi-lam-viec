"""Kiểm thử luồng đầy đủ một đơn hàng trên bộ dữ liệu mẫu."""
from pathlib import Path

import pytest

from smtjig import orders as O, workflow as W
from smtjig.planning import scheduler as S
from smtjig.purchasing import service as P

SAMPLE = Path(__file__).resolve().parents[1] / "samples" / "demo_board.zip"


@pytest.mark.parametrize("jig_type", ["wave_pallet", "router_fixture"])
def test_full_flow(db, jig_type):
    db.data_dir  # noqa
    oid = O.create_order(db, "Khách A", jig_type, 2, requested_date="2027-01-30")
    board, missing = W.import_board_files(db, oid, [SAMPLE])
    assert 115 < board.width < 125 and len(board.components) >= 30
    for c in {c.package: c for c in missing}.values():
        W.set_component_dims(db, oid, c.package, c.length or 2, c.width or 2, c.height or 1)
    did, design, pdf, png = W.make_preliminary_design(db, oid)
    assert pdf.exists() and png.exists()
    assert O.get_order(db, oid)["status"] == "quoting"
    est = W.estimate_order(db, oid, design)
    assert est["machining_minutes"] > 0 and est["suggested_unit_price"] > 0
    assert est["delivery_date"]
    q = W.make_quotation_pdf(db, oid, est)
    assert q.exists()
    W.confirm_order(db, oid, unit_price=est["suggested_unit_price"])
    assert O.get_order(db, oid)["status"] == "design_review"
    res = W.approve_and_release(db, oid)
    assert res["programs"] > 0 and O.get_order(db, oid)["status"] == "machining"
    assert list(res["nc_dir"].glob("*.NC"))
    jobs = S.machine_queue(db)
    assert any(j["kind"] == "machining" for j in jobs)
    # nhận đủ vật tư
    for po in P.list_pos(db):
        for line in P.po_detail(db, po["id"])["lines"]:
            P.receive(db, line["id"], line["qty"] - line["received_qty"], received_by="kho")
    for j in db.q("SELECT id FROM production_jobs WHERE order_id=? ORDER BY kind='qc', kind='assembly', seq", (oid,)):
        S.start_job(db, j["id"]); S.finish_job(db, j["id"])
    assert O.get_order(db, oid)["status"] == "waiting_delivery"
    _, gh = W.deliver(db, oid, receiver="Anh B")
    assert gh.exists() and O.get_order(db, oid)["status"] == "delivered"


def test_shipping_and_margin(db):
    """Phí giao hàng theo km + gấp/không gấp; lãi <-> giá đổi qua lại."""
    assert W.shipping_cost(db, 0) == 0
    assert W.shipping_cost(db, 5, urgent=False) == 24000            # trong 10 km đầu
    assert W.shipping_cost(db, 15, urgent=False) == 24000 + 5 * 4000
    assert W.shipping_cost(db, 15, urgent=True) == 88000             # 87.500 làm tròn lên 1.000
    assert W.shipping_cost(db, 15, urgent=True) > W.shipping_cost(db, 15, urgent=False)
    p = W.price_from_margin(1_000_000, 0.3, 2, round_to=0)
    assert abs(W.margin_from_price(1_000_000, p, 2) - 0.3) < 1e-9
    oid = O.create_order(db, "Khách KM", "reflow_carrier", 1, distance_km=12)
    assert W.order_delivery_km(db, oid) == 12
    W.set_delivery(db, oid, 30, True)
    assert W.order_delivery_km(db, oid) == 30 and O.get_order(db, oid)["urgent_delivery"] == 1
    oid2 = O.create_order(db, "Khách KM", "reflow_carrier", 1)
    assert W.order_delivery_km(db, oid2) == 30                      # nhớ km theo khách
