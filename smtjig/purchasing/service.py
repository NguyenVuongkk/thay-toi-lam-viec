"""Mua hàng & kho vật tư: nhu cầu vật tư theo đơn, thiếu hụt, tự tạo PO, nhập kho.

Quy ước số lượng:
- items.stock_qty: tồn kho thực tế; items.reserved_qty: phần tồn đã giữ cho đơn hàng.
- order_materials.qty_allocated: lượng đã giữ (từ tồn kho) cho đơn đó; thiếu = needed - allocated.
- Khi đơn giao đủ (hoặc lắp ráp xong) vật tư được xuất kho: stock -= allocated, reserved -= allocated.
"""
from __future__ import annotations

import math
import re
from datetime import date
from typing import Any, Optional

from ..db import Database, now_str
from ..models import JigDesign, PurchasedItem
from ..planning.calendar import add_work_days
from ..documents.fmt import parse_date

NO_SUPPLIER = "Chưa chọn NCC"
OPEN_PO_STATUSES = ("draft", "sent", "partial")
CLOSED_ORDER_STATUSES = ("delivered", "cancelled")
PO_STATUSES: dict[str, str] = {
    "draft": "Nháp", "sent": "Đã gửi NCC", "partial": "Nhận một phần",
    "received": "Đã nhận đủ", "cancelled": "Đã hủy",
}
_EPS = 1e-9


# ------------------------------------------------------------------ danh mục
def get_or_create_supplier(db: Database, name: str, **info: Any) -> int:
    r = db.q1("SELECT id FROM suppliers WHERE name=?", (name,))
    if r:
        return r["id"]
    vals = {k: v for k, v in info.items() if k in ("phone", "email", "address", "contact") and v}
    return db.insert("suppliers", name=name, **vals)


def ensure_item(db: Database, pi: PurchasedItem, unit_price: Optional[float] = None,
                lead_days: Optional[int] = None, supplier_id: Optional[int] = None) -> int:
    r = db.q1("SELECT id FROM items WHERE code=?", (pi.code,))
    vals: dict[str, Any] = {}
    if unit_price is not None:
        vals["unit_price"] = float(unit_price)
    if lead_days is not None:
        vals["lead_days"] = int(lead_days)
    if supplier_id is not None:
        vals["supplier_id"] = supplier_id
    if r:
        if vals:
            db.update("items", r["id"], **vals)
        return r["id"]
    return db.insert("items", code=pi.code, name=pi.name, category=pi.category or "other",
                     spec=pi.spec or "", unit=pi.unit or "cái", **vals)


def _material_price(db: Database, material: str) -> float:
    r = db.q1("SELECT price_per_dm3 FROM materials WHERE name=?", (material,))
    if not r:
        r = db.q1("SELECT price_per_dm3 FROM materials WHERE lower(name)=lower(?)", (material or "",))
    return float(r["price_per_dm3"]) if r else 0.0


def _slug(s: str) -> str:
    rep = str.maketrans("ăâđêôơưĂÂĐÊÔƠƯ", "aadeoouAADEOOU")
    s = (s or "").translate(rep)
    import unicodedata
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    return re.sub(r"[^A-Za-z0-9]+", "", s).upper() or "VL"


def _fmt_dim(v: float) -> str:
    return f"{v:g}"


def plate_items(db: Database, design: JigDesign, sets: int = 1) -> list[dict]:
    """Phôi tấm cho các chi tiết gia công CNC, gom theo vật liệu + độ dày (+ kích thước phôi).

    Mỗi dòng: dict(pi: PurchasedItem, qty, unit_price, lead_days, area_dm2).
    Phôi đặt mua dạng tấm cắt sẵn đúng kích thước phôi (spec "<x>x<y>x<dày>").
    """
    groups: dict[tuple, dict] = {}
    for p in design.parts:
        if (p.make or "cnc") != "cnc":
            continue
        x, y = sorted([round(float(p.stock_x), 1), round(float(p.stock_y), 1)], reverse=True)
        t = round(float(p.thickness), 2)
        key = (p.material, t, x, y)
        g = groups.setdefault(key, {"qty": 0, "parts": []})
        g["qty"] += int(p.qty or 1) * sets
        g["parts"].append(p.part_no)
    lead = int(float(db.get_setting("plate_lead_days", "3") or 3))
    out = []
    for (mat, t, x, y), g in sorted(groups.items(), key=lambda kv: (kv[0][0], kv[0][1], -kv[0][2])):
        spec = f"{_fmt_dim(x)}x{_fmt_dim(y)}x{_fmt_dim(t)}"
        code = f"PHOI-{_slug(mat)}-{_fmt_dim(t)}-{_fmt_dim(x)}x{_fmt_dim(y)}"
        vol_dm3 = x * y * t / 1e6
        price = round(_material_price(db, mat) * vol_dm3, -2)
        pi = PurchasedItem(code=code, name=f"Phôi tấm {mat} {spec}", category="raw_plate", spec=spec,
                           qty=g["qty"], unit="tấm", material=mat)
        out.append({"pi": pi, "qty": float(g["qty"]), "unit_price": price, "lead_days": lead,
                    "area_dm2": x * y / 1e4 * g["qty"], "parts": g["parts"]})
    return out


def design_sets(db: Database, design: JigDesign, order_id: Optional[int] = None) -> int:
    q = design.params.get("quantity") if design.params else None
    if not q and order_id:
        r = db.q1("SELECT quantity FROM orders WHERE id=?", (order_id,))
        q = r["quantity"] if r else None
    try:
        return max(1, int(q or 1))
    except (TypeError, ValueError):
        return 1


def material_needs(db: Database, design: JigDesign, sets: int = 1) -> list[dict]:
    """Danh sách nhu cầu (chưa ghi DB): dict(pi, qty, unit_price, lead_days, item_id|None)."""
    needs = []
    agg: dict[str, dict] = {}
    for pi in design.purchased:
        if pi.code in agg:
            agg[pi.code]["qty"] += float(pi.qty) * sets
            continue
        agg[pi.code] = {"pi": pi, "qty": float(pi.qty) * sets, "unit_price": None, "lead_days": None}
    needs += list(agg.values())
    has_plates = any(pi.category == "raw_plate" for pi in design.purchased)
    if not has_plates:
        needs += plate_items(db, design, sets)
    for n in needs:
        r = db.q1("SELECT id, unit_price, lead_days, stock_qty, reserved_qty FROM items WHERE code=?",
                  (n["pi"].code,))
        n["item_id"] = r["id"] if r else None
        if r:
            n["unit_price"] = float(r["unit_price"] or 0) or float(n["unit_price"] or 0)
            n["lead_days"] = int(r["lead_days"] if r["lead_days"] is not None else 3)
            n["free"] = float(r["stock_qty"] or 0) - float(r["reserved_qty"] or 0)
        else:
            n["unit_price"] = float(n["unit_price"] or 0)
            n["lead_days"] = int(n["lead_days"] if n["lead_days"] is not None else 3)
            n["free"] = 0.0
        if not n["unit_price"] and n["pi"].category == "raw_plate":
            n["unit_price"] = _plate_price(db, n["pi"])  # phôi tấm chưa có giá: tính theo giá vật liệu/dm3
    return needs


def _plate_price(db: Database, pi: PurchasedItem) -> float:
    """Giá 1 tấm phôi từ quy cách 'XxYxT' (mm) và giá vật liệu (đ/dm3). 0 nếu không đọc được."""
    dims = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", pi.spec or "")[:3]]
    if len(dims) < 3:
        return 0.0
    return round(_material_price(db, pi.material) * dims[0] * dims[1] * dims[2] / 1e6, -2)


# ------------------------------------------------------------------ nhu cầu theo đơn
def _release_order(db: Database, order_id: int) -> None:
    for r in db.q("SELECT item_id, qty_allocated FROM order_materials WHERE order_id=?", (order_id,)):
        if r["qty_allocated"]:
            db.x("UPDATE items SET reserved_qty = MAX(0, reserved_qty - ?) WHERE id=?",
                 (r["qty_allocated"], r["item_id"]))
    db.x("DELETE FROM order_materials WHERE order_id=?", (order_id,))


def _free_stock(db: Database, item_id: int) -> float:
    r = db.q1("SELECT stock_qty, reserved_qty FROM items WHERE id=?", (item_id,))
    return max(0.0, float(r["stock_qty"] or 0) - float(r["reserved_qty"] or 0))


def plan_materials_for_order(db: Database, order_id: int, design: JigDesign) -> list[dict]:
    """Lập (lại) nhu cầu vật tư cho đơn, ghi order_materials và giữ hàng từ tồn kho."""
    if _consumed(db, order_id):
        raise ValueError("Vật tư của đơn đã xuất kho, không thể lập lại nhu cầu")
    _release_order(db, order_id)
    sets = design_sets(db, design, order_id)
    out = []
    for n in material_needs(db, design, sets):
        pi = n["pi"]
        item_id = n["item_id"] or ensure_item(
            db, pi, unit_price=n["unit_price"] or 0, lead_days=n["lead_days"])
        need = float(n["qty"])
        alloc = min(need, _free_stock(db, item_id))
        if alloc > _EPS:
            db.x("UPDATE items SET reserved_qty = reserved_qty + ? WHERE id=?", (alloc, item_id))
        else:
            alloc = 0.0
        om_id = db.insert("order_materials", order_id=order_id, item_id=item_id, qty_needed=need,
                          qty_allocated=alloc)
        out.append({"id": om_id, "item_id": item_id, "code": pi.code, "name": pi.name, "spec": pi.spec,
                    "category": pi.category, "unit": pi.unit, "qty_needed": need, "qty_allocated": alloc,
                    "missing": need - alloc, "unit_price": n["unit_price"],
                    "amount": need * float(n["unit_price"] or 0)})
    db.insert("order_history", order_id=order_id, at=now_str(),
              event=f"Lập nhu cầu vật tư: {len(out)} mã hàng, thiếu {sum(1 for o in out if o['missing'] > _EPS)}")
    return out


def order_materials(db: Database, order_id: int) -> list[dict]:
    rows = db.q("""SELECT om.*, i.code, i.name, i.spec, i.unit, i.category, i.unit_price, i.stock_qty,
                          i.reserved_qty, i.lead_days
                   FROM order_materials om JOIN items i ON i.id=om.item_id
                   WHERE om.order_id=? ORDER BY om.id""", (order_id,))
    out = []
    for r in rows:
        d = dict(r)
        d["missing"] = max(0.0, d["qty_needed"] - d["qty_allocated"])
        out.append(d)
    return out


# ------------------------------------------------------------------ thiếu hụt / PO
def _open_po_qty(db: Database, item_id: int) -> list[dict]:
    rows = db.q(f"""SELECT pl.id, pl.order_id, pl.qty - pl.received_qty AS open_qty, po.expected_date
                    FROM po_lines pl JOIN purchase_orders po ON po.id=pl.po_id
                    WHERE pl.item_id=? AND po.status IN ({','.join('?' * len(OPEN_PO_STATUSES))})
                      AND pl.qty - pl.received_qty > 1e-9""", (item_id, *OPEN_PO_STATUSES))
    return [dict(r) for r in rows]


def _order_due_key(db: Database, order_id: int) -> tuple:
    r = db.q1("SELECT promised_date, requested_date, id FROM orders WHERE id=?", (order_id,))
    d = (r["promised_date"] or r["requested_date"] or "9999-12-31") if r else "9999-12-31"
    return (d, order_id)


def _missing_by_order(db: Database) -> dict[int, list[dict]]:
    """item_id -> [ {order_id, missing} ] cho các đơn đang mở, xếp theo hạn giao."""
    rows = db.q(f"""SELECT om.item_id, om.order_id, SUM(om.qty_needed - om.qty_allocated) AS missing
                    FROM order_materials om JOIN orders o ON o.id=om.order_id
                    WHERE o.status NOT IN ({','.join('?' * len(CLOSED_ORDER_STATUSES))})
                    GROUP BY om.item_id, om.order_id
                    HAVING SUM(om.qty_needed - om.qty_allocated) > 1e-9""", CLOSED_ORDER_STATUSES)
    res: dict[int, list[dict]] = {}
    for r in rows:
        res.setdefault(r["item_id"], []).append({"order_id": r["order_id"], "missing": float(r["missing"])})
    for lst in res.values():
        lst.sort(key=lambda d: _order_due_key(db, d["order_id"]))
    return res


def _net_need(db: Database) -> dict[int, dict]:
    """Phân bổ lượng đang đặt (PO mở) cho các đơn thiếu; trả item_id -> thông tin cần mua thêm."""
    out: dict[int, dict] = {}
    for item_id, lst in _missing_by_order(db).items():
        open_lines = _open_po_qty(db, item_id)
        # lượng đã đặt dành riêng cho từng đơn + lượng đặt chung
        per_order: dict[Optional[int], float] = {}
        for ln in open_lines:
            per_order[ln["order_id"]] = per_order.get(ln["order_id"], 0.0) + float(ln["open_qty"])
        pool = per_order.pop(None, 0.0)
        # lượng PO gắn với đơn khác (đã đóng / không thiếu) cũng được dùng chung
        missing_orders = {d["order_id"] for d in lst}
        for oid in list(per_order):
            if oid not in missing_orders:
                pool += per_order.pop(oid)
        to_buy = []
        for d in lst:
            cover = min(d["missing"], per_order.get(d["order_id"], 0.0))
            rest = d["missing"] - cover
            surplus = per_order.get(d["order_id"], 0.0) - cover
            pool += max(0.0, surplus)
            per_order[d["order_id"]] = 0.0
            to_buy.append({"order_id": d["order_id"], "missing": d["missing"], "rest": rest})
        for d in to_buy:
            take = min(d["rest"], pool)
            pool -= take
            d["rest"] -= take
        out[item_id] = {
            "missing": sum(d["missing"] for d in lst),
            "on_order": sum(float(ln["open_qty"]) for ln in open_lines),
            "to_buy_by_order": [(d["order_id"], d["rest"]) for d in to_buy if d["rest"] > 1e-9],
        }
    return out


def shortages(db: Database) -> list[dict]:
    out = []
    for item_id, info in _net_need(db).items():
        it = db.q1("""SELECT i.*, s.name AS supplier_name FROM items i
                      LEFT JOIN suppliers s ON s.id=i.supplier_id WHERE i.id=?""", (item_id,))
        to_buy = sum(q for _, q in info["to_buy_by_order"])
        orders = [o["order_id"] for o in _missing_by_order(db).get(item_id, [])]
        codes = [db.q1("SELECT code FROM orders WHERE id=?", (o,))["code"] for o in orders]
        out.append({
            "item_id": item_id, "code": it["code"], "name": it["name"], "spec": it["spec"],
            "unit": it["unit"], "category": it["category"], "supplier_id": it["supplier_id"],
            "supplier_name": it["supplier_name"] or NO_SUPPLIER, "unit_price": it["unit_price"],
            "lead_days": it["lead_days"], "missing": info["missing"], "on_order": info["on_order"],
            "to_buy": to_buy, "order_codes": codes,
        })
    out.sort(key=lambda d: (d["supplier_name"], d["code"]))
    return out


def auto_create_pos(db: Database, created_by: str = "") -> list[int]:
    """Tạo PO nháp cho phần thiếu chưa được đặt, gom theo nhà cung cấp."""
    net = _net_need(db)
    by_sup: dict[int, list[tuple]] = {}
    for item_id, info in net.items():
        if not info["to_buy_by_order"]:
            continue
        it = db.q1("SELECT * FROM items WHERE id=?", (item_id,))
        sup = it["supplier_id"] or get_or_create_supplier(db, NO_SUPPLIER)
        for oid, qty in info["to_buy_by_order"]:
            if it["unit"] in ("tấm", "cái", "bộ", "con", "chiếc"):
                qty = math.ceil(qty - 1e-9)
            by_sup.setdefault(sup, []).append((it, oid, qty))
    today = date.today()
    po_ids = []
    for sup, lines in sorted(by_sup.items()):
        lead = max(int(it["lead_days"] or 0) for it, _, _ in lines)
        code = db.next_code("po_code_prefix", "purchase_orders")
        po_id = db.insert("purchase_orders", code=code, supplier_id=sup, status="draft", created_at=now_str(),
                          expected_date=add_work_days(today, lead, db).isoformat(),
                          notes=f"Tạo tự động từ thiếu hụt vật tư{(' - ' + created_by) if created_by else ''}")
        for it, oid, qty in lines:
            db.insert("po_lines", po_id=po_id, item_id=it["id"], order_id=oid, qty=qty,
                      unit_price=float(it["unit_price"] or 0))
        po_ids.append(po_id)
    return po_ids


def mark_po_sent(db: Database, po_id: int) -> None:
    po = db.q1("SELECT * FROM purchase_orders WHERE id=?", (po_id,))
    if not po:
        raise KeyError(f"Không tìm thấy PO id={po_id}")
    if po["status"] != "draft":
        raise ValueError(f"PO {po['code']} không ở trạng thái nháp")
    lead = db.q1("SELECT MAX(i.lead_days) m FROM po_lines pl JOIN items i ON i.id=pl.item_id WHERE pl.po_id=?",
                 (po_id,))["m"] or 0
    exp = add_work_days(date.today(), int(lead), db).isoformat()
    db.update("purchase_orders", po_id, status="sent", sent_at=now_str(),
              expected_date=max(exp, po["expected_date"] or exp))


def cancel_po(db: Database, po_id: int) -> None:
    db.update("purchase_orders", po_id, status="cancelled")


def _allocate_item(db: Database, item_id: int, prefer_order: Optional[int] = None) -> float:
    rows = db.q(f"""SELECT om.id, om.order_id, om.qty_needed - om.qty_allocated AS missing
                    FROM order_materials om JOIN orders o ON o.id=om.order_id
                    WHERE om.item_id=? AND om.qty_needed - om.qty_allocated > 1e-9
                      AND o.status NOT IN ({','.join('?' * len(CLOSED_ORDER_STATUSES))})""",
                (item_id, *CLOSED_ORDER_STATUSES))
    rows = sorted(rows, key=lambda r: (r["order_id"] != prefer_order, _order_due_key(db, r["order_id"])))
    total = 0.0
    for r in rows:
        free = _free_stock(db, item_id)
        if free <= _EPS:
            break
        a = min(free, float(r["missing"]))
        db.x("UPDATE order_materials SET qty_allocated = qty_allocated + ? WHERE id=?", (a, r["id"]))
        db.x("UPDATE items SET reserved_qty = reserved_qty + ? WHERE id=?", (a, item_id))
        total += a
    return total


def receive(db: Database, po_line_id: int, qty: float, received_by: str = "", note: str = "",
            received_at: Any = None) -> int:
    """Nhập kho theo dòng PO (người xử lý nhập dữ liệu khi hàng về)."""
    ln = db.q1("""SELECT pl.*, po.status AS po_status, po.code AS po_code FROM po_lines pl
                  JOIN purchase_orders po ON po.id=pl.po_id WHERE pl.id=?""", (po_line_id,))
    if not ln:
        raise KeyError(f"Không tìm thấy dòng PO id={po_line_id}")
    qty = float(qty)
    if qty <= 0:
        raise ValueError("Số lượng nhận phải > 0")
    if ln["po_status"] == "cancelled":
        raise ValueError(f"PO {ln['po_code']} đã hủy")
    at = str(received_at) if received_at else now_str()
    rid = db.insert("receipts", po_line_id=po_line_id, qty=qty, received_at=at,
                    received_by=received_by or "", note=note or "")
    db.x("UPDATE po_lines SET received_qty = received_qty + ? WHERE id=?", (qty, po_line_id))
    db.x("UPDATE items SET stock_qty = stock_qty + ? WHERE id=?", (qty, ln["item_id"]))
    if ln["unit_price"]:
        db.x("UPDATE items SET unit_price=? WHERE id=?", (ln["unit_price"], ln["item_id"]))
    lines = db.q("SELECT qty, received_qty FROM po_lines WHERE po_id=?", (ln["po_id"],))
    done = all(r["received_qty"] >= r["qty"] - _EPS for r in lines)
    db.update("purchase_orders", ln["po_id"], status="received" if done else "partial")
    amount = qty * float(ln["unit_price"] or 0)
    if amount:
        it = db.q1("SELECT code FROM items WHERE id=?", (ln["item_id"],))
        db.insert("expenses", spent_at=at, category="purchase", amount=amount, order_id=ln["order_id"],
                  po_id=ln["po_id"], note=f"Nhập kho {it['code']} × {qty:g} ({ln['po_code']})")
    _allocate_item(db, ln["item_id"], ln["order_id"])
    return rid


def po_detail(db: Database, po_id: int) -> dict:
    po = db.q1("""SELECT po.*, s.name AS supplier_name, s.address AS supplier_address,
                         s.phone AS supplier_phone, s.email AS supplier_email, s.contact AS supplier_contact
                  FROM purchase_orders po LEFT JOIN suppliers s ON s.id=po.supplier_id WHERE po.id=?""", (po_id,))
    if not po:
        raise KeyError(f"Không tìm thấy PO id={po_id}")
    lines = db.q("""SELECT pl.*, i.code, i.name, i.spec, i.unit, o.code AS order_code
                    FROM po_lines pl JOIN items i ON i.id=pl.item_id LEFT JOIN orders o ON o.id=pl.order_id
                    WHERE pl.po_id=? ORDER BY pl.id""", (po_id,))
    d = dict(po)
    d["status_name"] = PO_STATUSES.get(d["status"], d["status"])
    d["lines"] = [dict(r) | {"amount": r["qty"] * (r["unit_price"] or 0)} for r in lines]
    d["subtotal"] = sum(r["amount"] for r in d["lines"])
    return d


def list_pos(db: Database, status: Optional[str] = None) -> list[dict]:
    sql = """SELECT po.*, s.name AS supplier_name,
                    (SELECT COALESCE(SUM(qty*unit_price),0) FROM po_lines WHERE po_id=po.id) AS total
             FROM purchase_orders po LEFT JOIN suppliers s ON s.id=po.supplier_id"""
    rows = db.q(sql + (" WHERE po.status=?" if status else "") + " ORDER BY po.id DESC",
                (status,) if status else ())
    return [dict(r) | {"status_name": PO_STATUSES.get(r["status"], r["status"])} for r in rows]


# ------------------------------------------------------------------ trạng thái vật tư theo đơn
def order_material_status(db: Database, order_id: int) -> dict:
    rows = order_materials(db, order_id)
    today = date.today()
    missing = []
    expected: Optional[date] = None
    for r in rows:
        if r["missing"] <= _EPS:
            continue
        lines = _open_po_qty(db, r["item_id"])
        mine = [ln for ln in lines if ln["order_id"] == order_id] or lines
        on_order = sum(float(ln["open_qty"]) for ln in mine)
        dates = [parse_date(ln["expected_date"]) for ln in mine if ln["expected_date"]]
        if on_order + _EPS >= r["missing"] and dates:
            exp = max(dates)
            has_po = True
        else:
            exp = add_work_days(today, int(r["lead_days"] or 0), db)
            if dates:
                exp = max(exp, max(dates))
            has_po = bool(mine)
        exp = max(exp, today)
        missing.append({"item_id": r["item_id"], "code": r["code"], "name": r["name"], "unit": r["unit"],
                        "qty_needed": r["qty_needed"], "qty_allocated": r["qty_allocated"],
                        "missing": r["missing"], "on_order": on_order, "has_po": has_po,
                        "expected_date": exp})
        expected = exp if expected is None else max(expected, exp)
    return {"ready": not missing, "planned": bool(rows), "missing": missing,
            "expected_date": expected if missing else (today if rows else None)}


def material_ready_date(db: Database, order_id: int) -> Optional[date]:
    """Ngày vật tư về đủ (hôm nay nếu đã đủ). None nếu đơn chưa lập nhu cầu vật tư."""
    st = order_material_status(db, order_id)
    if not st["planned"]:
        return None
    return st["expected_date"]


# ------------------------------------------------------------------ xuất kho
_CONSUME_EVENT = "Xuất kho vật tư cho đơn"


def _consumed(db: Database, order_id: int) -> bool:
    return bool(db.q1("SELECT 1 FROM order_history WHERE order_id=? AND event LIKE ?",
                      (order_id, _CONSUME_EVENT + "%")))


def consume_order_materials(db: Database, order_id: int) -> bool:
    """Xuất kho phần vật tư đã giữ cho đơn (chạy 1 lần duy nhất)."""
    if _consumed(db, order_id):
        return False
    rows = db.q("SELECT item_id, qty_allocated FROM order_materials WHERE order_id=?", (order_id,))
    if not rows:
        return False
    for r in rows:
        a = float(r["qty_allocated"] or 0)
        if a > 0:
            db.x("UPDATE items SET stock_qty = MAX(0, stock_qty - ?), reserved_qty = MAX(0, reserved_qty - ?)"
                 " WHERE id=?", (a, a, r["item_id"]))
    db.insert("order_history", order_id=order_id, at=now_str(), event=f"{_CONSUME_EVENT} ({len(rows)} mã)")
    return True


# ------------------------------------------------------------------ cho báo giá
def estimate_material_cost(db: Database, design: JigDesign, sets: Optional[int] = None) -> float:
    sets = sets or design_sets(db, design)
    return float(sum(n["qty"] * float(n["unit_price"] or 0) for n in material_needs(db, design, sets)))


def purchase_lead_days(db: Database, design: JigDesign, sets: Optional[int] = None) -> int:
    """Số ngày làm việc chờ vật tư (0 nếu tồn kho tự do đủ cho mọi mã)."""
    sets = sets or design_sets(db, design)
    lead = 0
    for n in material_needs(db, design, sets):
        if n["free"] + _EPS < n["qty"]:
            lead = max(lead, int(n["lead_days"] or 0))
    return lead
