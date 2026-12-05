"""Nghiệp vụ đơn hàng: khách hàng, đơn, file đầu vào, trạng thái, bản vẽ, giao hàng, thanh toán, chi phí."""
from __future__ import annotations

import shutil
from datetime import date, datetime
from pathlib import Path
from typing import Any, Optional

from .auth import require as _require
from .db import Database, now_str
from .models import JIG_TYPES, ORDER_STATUSES, FILE_KINDS, JigDesign
from .documents.fmt import parse_date

CUSTOMER_FIELDS = ("address", "phone", "contact", "tax_code", "email", "distance_km")
OPEN_STATUSES = ("quoting", "design_review", "machining", "assembly", "waiting_delivery")
EXPENSE_CATEGORIES: dict[str, str] = {
    "material": "Vật liệu",
    "purchase": "Mua hàng",
    "labor": "Nhân công",
    "electricity": "Điện",
    "tooling": "Dao cụ",
    "rent": "Mặt bằng",
    "other": "Khác",
}


def _date_str(v: Any) -> Optional[str]:
    if v is None or v == "":
        return None
    d = parse_date(v)
    return d.isoformat() if d else str(v)


def _dt_str(v: Any) -> str:
    if v is None or v == "":
        return now_str()
    if isinstance(v, datetime):
        return v.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(v, date):
        return v.strftime("%Y-%m-%d") + " 00:00:00"
    return str(v)


# ------------------------------------------------------------------ khách hàng
def get_or_create_customer(db: Database, name: str, **info: Any) -> int:
    name = (name or "").strip()
    if not name:
        raise ValueError("Tên khách hàng không được để trống")
    vals = {k: str(v) for k, v in info.items() if k in CUSTOMER_FIELDS and v not in (None, "")}
    r = db.q1("SELECT id FROM customers WHERE name=?", (name,))
    if r:
        if vals:
            db.update("customers", r["id"], **vals)
        return r["id"]
    return db.insert("customers", name=name, **vals)


# ------------------------------------------------------------------ đơn hàng
def _log(db: Database, order_id: int, event: str) -> None:
    db.insert("order_history", order_id=order_id, at=now_str(), event=event)


def create_order(db: Database, customer_name: str, jig_type: str, quantity: int,
                 board_name: str = "", requested_date: Any = None, unit_price: float = 0,
                 notes: str = "", promised_date: Any = None, **customer_info: Any) -> int:
    _require(db, "order.create")
    if jig_type not in JIG_TYPES:
        raise ValueError(f"Loại jig không hợp lệ: {jig_type}")
    if int(quantity) < 1:
        raise ValueError("Số lượng phải ≥ 1")
    cid = get_or_create_customer(db, customer_name, **customer_info)
    code = db.next_code("order_code_prefix", "orders")
    oid = db.insert("orders", code=code, customer_id=cid, jig_type=jig_type, quantity=int(quantity),
                    board_name=board_name or "", unit_price=float(unit_price or 0), status="quoting",
                    created_at=now_str(), requested_date=_date_str(requested_date),
                    promised_date=_date_str(promised_date), notes=notes or "")
    _log(db, oid, f"Tạo đơn {code}: {JIG_TYPES[jig_type]} × {quantity}")
    db.files_dir("orders", code, "input")
    return oid


def order_dir(db: Database, order_id: int) -> Path:
    r = db.q1("SELECT code FROM orders WHERE id=?", (order_id,))
    if not r:
        raise KeyError(f"Không tìm thấy đơn hàng id={order_id}")
    return db.files_dir("orders", r["code"])


def add_order_file(db: Database, order_id: int, src_path: Any, kind: str) -> Path:
    src = Path(src_path)
    if not src.is_file():
        raise FileNotFoundError(str(src))
    if kind not in FILE_KINDS:
        kind = "other"
    code = db.q1("SELECT code FROM orders WHERE id=?", (order_id,))["code"]
    dest_dir = db.files_dir("orders", code, "input")
    dest = dest_dir / src.name
    n = 1
    while dest.exists() and dest.resolve() != src.resolve():
        dest = dest_dir / f"{src.stem}_{n}{src.suffix}"
        n += 1
    if dest.resolve() != src.resolve():
        shutil.copy2(src, dest)
    db.insert("order_files", order_id=order_id, kind=kind, path=str(dest),
              original_name=src.name, added_at=now_str())
    _log(db, order_id, f"Thêm file {FILE_KINDS[kind]}: {src.name}")
    return dest


def order_files(db: Database, order_id: int) -> list[dict]:
    return [dict(r) for r in db.q("SELECT * FROM order_files WHERE order_id=? ORDER BY id", (order_id,))]


def set_status(db: Database, order_id: int, status: str, note: str = "") -> None:
    if status not in ORDER_STATUSES:
        raise ValueError(f"Trạng thái không hợp lệ: {status}")
    r = db.q1("SELECT status, confirmed_at FROM orders WHERE id=?", (order_id,))
    if not r:
        raise KeyError(f"Không tìm thấy đơn hàng id={order_id}")
    vals: dict[str, Any] = {"status": status}
    if status not in ("quoting", "cancelled") and not r["confirmed_at"]:
        vals["confirmed_at"] = now_str()
    if status == "delivered":
        vals["delivered_at"] = now_str()
    db.update("orders", order_id, **vals)
    ev = f"Trạng thái: {ORDER_STATUSES.get(r['status'], r['status'])} → {ORDER_STATUSES[status]}"
    _log(db, order_id, ev + (f" ({note})" if note else ""))


def order_history(db: Database, order_id: int) -> list[dict]:
    return [dict(r) for r in db.q("SELECT * FROM order_history WHERE order_id=? ORDER BY id", (order_id,))]


def _due(row: Any) -> Optional[str]:
    return row["promised_date"] or row["requested_date"]


def _enrich(db: Database, r: Any) -> dict:
    d = dict(r)
    d["jig_type_name"] = JIG_TYPES.get(d["jig_type"], d["jig_type"])
    d["status_name"] = ORDER_STATUSES.get(d["status"], d["status"])
    d["due_date"] = _due(r)
    due = parse_date(d["due_date"])
    today = date.today()
    d["overdue"] = bool(due and d["status"] in OPEN_STATUSES and due < today)
    dlv = parse_date(d.get("delivered_at"))
    d["late_delivered"] = bool(due and dlv and dlv > due)
    d["amount"] = (d.get("unit_price") or 0) * (d.get("quantity") or 0)
    return d


_ORDER_SQL = """
SELECT o.*, c.name AS customer_name, c.address AS customer_address, c.phone AS customer_phone,
       c.contact AS customer_contact, c.tax_code AS customer_tax_code, c.email AS customer_email,
       c.design_params AS customer_design_params,
       COALESCE((SELECT SUM(qty) FROM deliveries d WHERE d.order_id=o.id),0) AS delivered_qty,
       COALESCE((SELECT SUM(amount) FROM payments p WHERE p.order_id=o.id),0) AS paid_amount
FROM orders o LEFT JOIN customers c ON c.id=o.customer_id
"""


def list_orders(db: Database, status: Optional[str] = None, search: str = "") -> list[dict]:
    where, params = [], []
    if status:
        if isinstance(status, (list, tuple, set)):
            where.append(f"o.status IN ({','.join('?' * len(status))})")
            params += list(status)
        else:
            where.append("o.status=?")
            params.append(status)
    if search:
        s = f"%{search.strip()}%"
        where.append("(o.code LIKE ? OR c.name LIKE ? OR o.board_name LIKE ? OR o.notes LIKE ?)")
        params += [s, s, s, s]
    sql = _ORDER_SQL + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY o.id DESC"
    return [_enrich(db, r) for r in db.q(sql, params)]


def customer_design_params(db: Database, customer: str | int | None) -> dict:
    """Tham số thiết kế mặc định riêng của khách (JSON trong customers.design_params)."""
    import json
    if customer in (None, ""):
        return {}
    col = "id" if isinstance(customer, int) else "name"
    r = db.q1(f"SELECT design_params FROM customers WHERE {col}=?", (customer,))
    if not r or not (r["design_params"] or "").strip():
        return {}
    try:
        d = json.loads(r["design_params"])
    except ValueError:
        return {}
    return d if isinstance(d, dict) else {}


def set_customer_design_params(db: Database, customer_name: str, params: dict) -> None:
    import json
    cid = get_or_create_customer(db, customer_name)
    db.x("UPDATE customers SET design_params=? WHERE id=?",
         (json.dumps(params or {}, ensure_ascii=False, indent=1), cid))


def get_order(db: Database, order_id: int) -> dict:
    r = db.q1(_ORDER_SQL + " WHERE o.id=?", (order_id,))
    if not r:
        raise KeyError(f"Không tìm thấy đơn hàng id={order_id}")
    return _enrich(db, r)


def update_order(db: Database, order_id: int, **values: Any) -> None:
    allowed = {"quantity", "board_name", "unit_price", "est_cost", "requested_date", "promised_date",
               "notes", "board_json", "jig_type"}
    vals = {k: v for k, v in values.items() if k in allowed}
    for k in ("requested_date", "promised_date"):
        if k in vals:
            vals[k] = _date_str(vals[k])
    if vals:
        db.update("orders", order_id, **vals)


# ------------------------------------------------------------------ bản vẽ thiết kế
def save_design(db: Database, order_id: int, design: JigDesign, pdf: Any = None, png: Any = None,
                advance_status: bool = True) -> int:
    r = db.q1("SELECT COALESCE(MAX(version),0) AS v FROM designs WHERE order_id=?", (order_id,))
    ver = int(r["v"]) + 1
    ddir = order_dir(db, order_id) / "design"
    ddir.mkdir(parents=True, exist_ok=True)

    def keep(p: Any) -> Optional[str]:
        if not p:
            return None
        p = Path(p)
        if not p.is_file():
            return str(p)
        if p.parent.resolve() == ddir.resolve():
            return str(p)
        dest = ddir / f"v{ver}_{p.name}"
        shutil.copy2(p, dest)
        return str(dest)

    did = db.insert("designs", order_id=order_id, version=ver, design_json=design.to_json(),
                    drawing_pdf=keep(pdf), drawing_png=keep(png), created_at=now_str())
    _log(db, order_id, f"Lưu bản thiết kế phiên bản {ver}")
    o = db.q1("SELECT status FROM orders WHERE id=?", (order_id,))
    if advance_status and o and o["status"] == "quoting":
        set_status(db, order_id, "design_review", "đã có bản vẽ")
    return did


def latest_design(db: Database, order_id: int) -> Optional[tuple[dict, JigDesign]]:
    r = db.q1("SELECT * FROM designs WHERE order_id=? ORDER BY version DESC LIMIT 1", (order_id,))
    if not r:
        return None
    return dict(r), JigDesign.from_json(r["design_json"])


def approve_design(db: Database, order_id: int, comment: str = "") -> None:
    r = db.q1("SELECT id, version FROM designs WHERE order_id=? ORDER BY version DESC LIMIT 1", (order_id,))
    if not r:
        raise ValueError("Đơn hàng chưa có bản thiết kế để duyệt")
    t = now_str()
    db.update("designs", r["id"], approved_at=t, comment=comment or "")
    db.update("orders", order_id, design_approved_at=t)
    _log(db, order_id, f"Duyệt bản vẽ phiên bản {r['version']}" + (f": {comment}" if comment else ""))
    o = db.q1("SELECT status FROM orders WHERE id=?", (order_id,))
    if o["status"] in ("quoting", "design_review"):
        set_status(db, order_id, "machining", "bản vẽ đã duyệt")


# ------------------------------------------------------------------ giao hàng / thanh toán / chi phí
def record_delivery(db: Database, order_id: int, qty: int, receiver: str = "", note: str = "",
                    delivered_at: Any = None, make_pdf: bool = True) -> int:
    o = get_order(db, order_id)
    if int(qty) <= 0:
        raise ValueError("Số lượng giao phải > 0")
    code = db.next_code("delivery_code_prefix", "deliveries")
    at = _dt_str(delivered_at)
    did = db.insert("deliveries", order_id=order_id, code=code, qty=int(qty), delivered_at=at,
                    receiver=receiver or "", note=note or "")
    _log(db, order_id, f"Giao hàng {code}: {qty} bộ" + (f" cho {receiver}" if receiver else ""))
    if make_pdf:
        from .documents.pdf import delivery_note_pdf
        path = db.files_dir("orders", o["code"], "delivery") / f"{code}.pdf"
        delivery_note_pdf(db, did, path)
        db.update("deliveries", did, pdf_path=str(path))
    total = db.q1("SELECT COALESCE(SUM(qty),0) s FROM deliveries WHERE order_id=?", (order_id,))["s"]
    if total >= o["quantity"] and o["status"] != "delivered":
        set_status(db, order_id, "delivered", f"đã giao đủ {total}/{o['quantity']} bộ")
        db.update("orders", order_id, delivered_at=at)
        try:
            from .purchasing.service import consume_order_materials
            consume_order_materials(db, order_id)
        except Exception:  # pragma: no cover - không chặn giao hàng vì lỗi kho
            pass
    return did


def deliveries(db: Database, order_id: Optional[int] = None) -> list[dict]:
    sql = ("SELECT d.*, o.code AS order_code FROM deliveries d JOIN orders o ON o.id=d.order_id")
    if order_id:
        return [dict(r) for r in db.q(sql + " WHERE d.order_id=? ORDER BY d.id", (order_id,))]
    return [dict(r) for r in db.q(sql + " ORDER BY d.id DESC")]


def record_payment(db: Database, order_id: Optional[int], amount: float, paid_at: Any = None,
                   note: str = "") -> int:
    _require(db, "order.deliver")
    if float(amount) == 0:
        raise ValueError("Số tiền thanh toán phải khác 0")
    pid = db.insert("payments", order_id=order_id, paid_at=_dt_str(paid_at), amount=float(amount),
                    note=note or "")
    if order_id:
        from .documents.fmt import money
        _log(db, order_id, f"Khách thanh toán {money(amount)}" + (f" ({note})" if note else ""))
    return pid


def add_expense(db: Database, category: str, amount: float, spent_at: Any = None,
                order_id: Optional[int] = None, po_id: Optional[int] = None, note: str = "") -> int:
    return db.insert("expenses", spent_at=_dt_str(spent_at), category=category or "other",
                     amount=float(amount), order_id=order_id, po_id=po_id, note=note or "")


def order_balance(db: Database, order_id: int) -> dict:
    o = get_order(db, order_id)
    amount = o["amount"]
    return {"amount": amount, "paid": o["paid_amount"], "remaining": amount - o["paid_amount"]}
