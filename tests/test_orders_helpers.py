"""Dữ liệu mẫu dùng chung cho test đơn hàng / lập lịch / mua hàng / chứng từ / thống kê.

(Không import gerber/design/cam: tự dựng JigDesign/CamProgram bằng tay.)
"""
from __future__ import annotations

from datetime import date, timedelta

from smtjig import orders
from smtjig.models import CamProgram, Feature, JigDesign, JigPart, PurchasedItem


def make_design(order_code: str, quantity: int = 2, material: str = "Durostone", thickness: float = 5.0,
                stock=(300.0, 200.0), with_bottom: bool = True) -> JigDesign:
    base = JigPart(part_no="P01", name="Tấm đế pallet", material=material, thickness=thickness,
                   stock_x=stock[0], stock_y=stock[1], qty=1,
                   features=[Feature(kind="pocket", side="top", polygon=[(10, 10), (100, 10), (100, 80), (10, 80)],
                                     depth=2.0),
                             Feature(kind="chamfer", side="bottom" if with_bottom else "top", depth=1.0)])
    cover = JigPart(part_no="P02", name="Nắp ép", material="Nhôm 6061", thickness=8.0,
                    stock_x=150.0, stock_y=60.0, qty=2)
    pins = PurchasedItem(code="PIN-D3x10", name="Chốt định vị D3 L10", category="pin", spec="SUS304 D3h6 L10",
                         qty=4, unit="cái")
    screws = PurchasedItem(code="SCR-M3x8", name="Vít lục giác M3x8", category="screw", spec="M3x8 inox",
                           qty=8, unit="cái")
    return JigDesign(order_code=order_code, jig_type="wave_pallet", board_name="MAIN-PCB V1.2",
                     board_w=180, board_h=120, parts=[base, cover], purchased=[pins, screws],
                     assembly_minutes=45, params={"quantity": quantity})


def make_programs(design: JigDesign) -> dict[str, list[CamProgram]]:
    progs: dict[str, list[CamProgram]] = {}
    n = 1000
    for p in design.parts:
        sides = sorted({f.side for f in p.features} or {"top"}, key=lambda s: 0 if s == "top" else 1)
        for side in sides:
            progs.setdefault(p.part_no, []).append(CamProgram(
                part_no=p.part_no, side=side, program_no=n, filename=f"O{n}_{p.part_no}_{side}.NC",
                gcode=f"%\nO{n}\nM30\n%", tools=["T2 Dao phay ngón D6 2 me", "T7 Dao vát mép 90° D6"],
                cut_minutes=30.0 if side == "top" else 15.0, setup_minutes=20.0))
            n += 1
    return progs


def insert_design_parts(db, order_id: int, design: JigDesign, design_id=None) -> None:
    """Giả lập bước bóc tách chi tiết + CAM của các agent khác: chèn jig_parts + cam_programs."""
    sets = int(design.params.get("quantity", 1))
    for p in design.parts:
        pid = db.insert("jig_parts", order_id=order_id, design_id=design_id, part_no=p.part_no, name=p.name,
                        material=p.material, thickness=p.thickness, stock_x=p.stock_x, stock_y=p.stock_y,
                        qty=p.qty * sets, make=p.make)
        for cp in make_programs(design).get(p.part_no, []):
            db.insert("cam_programs", jig_part_id=pid, side=cp.side, program_no=cp.program_no,
                      path=f"/nc/{cp.filename}", tools="\n".join(cp.tools), cut_minutes=cp.cut_minutes,
                      setup_minutes=cp.setup_minutes)


def make_order(db, customer="Công ty TNHH Điện tử Ánh Dương", due_days=10, qty=2, price=12_500_000,
               material="Durostone", stock=(300.0, 200.0), approve=True, board="MAIN-PCB V1.2"):
    oid = orders.create_order(db, customer, "wave_pallet", qty, board_name=board,
                              requested_date=date.today() + timedelta(days=due_days), unit_price=price,
                              address="KCN Quang Minh, Mê Linh, Hà Nội", phone="0912 345 678")
    db.update("orders", oid, promised_date=(date.today() + timedelta(days=due_days)).isoformat())
    o = orders.get_order(db, oid)
    d = make_design(o["code"], quantity=qty, material=material, stock=stock)
    did = orders.save_design(db, oid, d)
    if approve:
        orders.approve_design(db, oid, "OK")
    insert_design_parts(db, oid, d, did)
    return oid, d


def test_helpers_smoke(db):
    oid, d = make_order(db)
    assert db.q1("SELECT COUNT(*) n FROM jig_parts WHERE order_id=?", (oid,))["n"] == 2
    assert db.q1("SELECT COUNT(*) n FROM cam_programs")["n"] == 3
