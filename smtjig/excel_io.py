"""Xuất / nhập Excel: khách hàng, đơn hàng, vật tư.

Một file .xlsx gồm các sheet «Khach hang», «Don hang», «Vat tu» (+ «Huong dan»). Có thể xuất cả 3
hoặc từng sheet. Khi nhập, tiêu đề cột được so khớp không phân biệt dấu/hoa thường nên người dùng
có thể sắp xếp lại cột hoặc bỏ bớt cột không cần.

Quy tắc nhập:
- Khách hàng: khớp theo tên; có rồi → cập nhật ô không trống; chưa có → thêm mới.
- Đơn hàng: khớp theo «Mã đơn»; có rồi → cập nhật số lượng, tên bo, đơn giá, ngày, ghi chú
  (KHÔNG đổi trạng thái — trạng thái đi theo quy trình trong phần mềm); chưa có / để trống → tạo đơn mới
  ở trạng thái Đang báo giá (khách chưa có thì tự thêm).
- Vật tư: khớp theo «Mã vật tư»; có rồi → cập nhật; chưa có → thêm. Nhà cung cấp chưa có thì tự thêm.
- Ô trống = giữ nguyên giá trị cũ. Dòng lỗi được bỏ qua và báo lại (sheet, số dòng, lý do).
"""
from __future__ import annotations

import unicodedata
from pathlib import Path
from typing import Any, Callable, Optional

from .auth import require
from .costdata import _num
from .db import Database
from .documents.fmt import parse_date
from .models import JIG_TYPES, ORDER_STATUSES

# (khóa, tiêu đề, chỉ xuất?)
CUSTOMER_COLS = [("name", "Tên khách hàng", False), ("address", "Địa chỉ", False), ("phone", "Điện thoại", False),
                 ("contact", "Người liên hệ", False), ("tax_code", "Mã số thuế", False), ("email", "Email", False),
                 ("distance_km", "Khoảng cách giao (km)", False)]
ORDER_COLS = [("code", "Mã đơn", False), ("customer", "Khách hàng", False), ("jig_type", "Loại jig", False),
              ("quantity", "Số lượng", False), ("board_name", "Tên bo mạch", False),
              ("unit_price", "Đơn giá (VND)", False), ("requested_date", "Ngày khách yêu cầu", False),
              ("promised_date", "Ngày hẹn giao", False), ("notes", "Ghi chú", False),
              ("status", "Trạng thái", True), ("created_at", "Ngày tạo", True),
              ("amount", "Thành tiền (VND)", True), ("est_cost", "Giá vốn ước tính", True)]
ITEM_CATEGORIES = {"raw_plate": "Phôi tấm", "pin": "Chốt", "bushing": "Bạc", "screw": "Vít", "spring": "Lò xo",
                   "clamp": "Kẹp", "magnet": "Nam châm", "handle": "Tay cầm", "other": "Khác"}
ITEM_COLS = [("code", "Mã vật tư", False), ("name", "Tên vật tư", False), ("category", "Loại", False),
             ("spec", "Quy cách", False), ("unit", "Đơn vị", False), ("supplier", "Nhà cung cấp", False),
             ("unit_price", "Đơn giá (VND)", False), ("lead_days", "Ngày giao (ngày)", False),
             ("stock_qty", "Tồn kho", False), ("min_stock", "Tồn tối thiểu", False),
             ("reserved_qty", "Đã giữ cho đơn", True)]

SHEETS = {"customers": ("Khach hang", CUSTOMER_COLS), "orders": ("Don hang", ORDER_COLS),
          "items": ("Vat tu", ITEM_COLS)}

GUIDE = [
    "HƯỚNG DẪN NHẬP EXCEL — SMT Jig Manager",
    "",
    "1. Không đổi tên sheet: «Khach hang», «Don hang», «Vat tu». Có thể xóa sheet không cần nhập.",
    "2. Dòng 1 là tiêu đề cột. Được đổi thứ tự hoặc bỏ cột; cột tô xám chỉ để xem, khi nhập bị bỏ qua.",
    "3. Ô để trống = giữ nguyên giá trị cũ trong phần mềm.",
    "4. Khách hàng khớp theo TÊN. Đơn hàng khớp theo MÃ ĐƠN (để trống = tạo đơn mới). Vật tư khớp theo MÃ VẬT TƯ.",
    "5. Loại jig ghi tên tiếng Việt như danh sách bên dưới hoặc mã (wave_pallet...).",
    "6. Ngày ghi dd/mm/yyyy hoặc chọn kiểu Date trong Excel. Số tiền ghi 350000 hoặc 350.000.",
    "7. Nhập đơn hàng KHÔNG đổi trạng thái đơn; trạng thái đi theo quy trình (báo giá → duyệt → sản xuất → giao).",
    "",
    "Loại jig:",
    *[f"   {k}  =  {v}" for k, v in JIG_TYPES.items()],
    "",
    "Loại vật tư:",
    *[f"   {k}  =  {v}" for k, v in ITEM_CATEGORIES.items()],
]


def norm(s: Any) -> str:
    """Bỏ dấu, chữ thường, bỏ khoảng trắng/ký tự đặc biệt: 'Mã đơn' -> 'madon'."""
    s = unicodedata.normalize("NFD", str(s or "")).replace("đ", "d").replace("Đ", "D")
    s = "".join(c for c in s if unicodedata.category(c) != "Mn").lower()
    return "".join(c for c in s if c.isalnum())


def _lookup(mapping: dict[str, str], v: Any) -> Optional[str]:
    """Tìm khóa theo mã hoặc tên hiển thị (không dấu)."""
    if v in (None, ""):
        return None
    n = norm(v)
    for k, lb in mapping.items():
        if n in (norm(k), norm(lb)) or norm(lb).startswith(n) and len(n) >= 6:
            return k
    return None


# ------------------------------------------------------------------ đọc dữ liệu để xuất
def _rows(db: Database, kind: str) -> list[dict]:
    if kind == "customers":
        return [dict(r) for r in db.q("SELECT * FROM customers ORDER BY name")]
    if kind == "orders":
        out = []
        for r in db.q("SELECT o.*, c.name customer FROM orders o LEFT JOIN customers c ON c.id=o.customer_id "
                      "ORDER BY o.code"):
            d = dict(r)
            d["jig_type"] = JIG_TYPES.get(d["jig_type"], d["jig_type"])
            d["status"] = ORDER_STATUSES.get(d["status"], d["status"])
            d["amount"] = (d["unit_price"] or 0) * (d["quantity"] or 0)
            for k in ("requested_date", "promised_date", "created_at"):
                pd = parse_date(d.get(k))
                d[k] = pd if pd else d.get(k)
            out.append(d)
        return out
    rows = []
    for r in db.q("SELECT i.*, s.name supplier FROM items i LEFT JOIN suppliers s ON s.id=i.supplier_id "
                  "ORDER BY i.category, i.code"):
        d = dict(r)
        d["category"] = ITEM_CATEGORIES.get(d["category"], d["category"])
        rows.append(d)
    return rows


def export_excel(db: Database, path: Any, kinds: tuple[str, ...] = ("customers", "orders", "items")) -> Path:
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter
    path = Path(path)
    wb = Workbook()
    wb.remove(wb.active)
    for kind in kinds:
        title, cols = SHEETS[kind]
        ws = wb.create_sheet(title)
        ws.append([c[1] for c in cols])
        for i, (_, _, ro) in enumerate(cols, start=1):
            cell = ws.cell(1, i)
            cell.font = Font(bold=True, color="666666" if ro else "000000")
            cell.fill = PatternFill("solid", fgColor="E5E7EB" if ro else "DDEBF7")
            ws.column_dimensions[get_column_letter(i)].width = max(12, min(40, len(cols[i - 1][1]) + 6))
        for r in _rows(db, kind):
            ws.append([r.get(k) for k, _, _ in cols])
        for row in ws.iter_rows(min_row=2):
            for c in row:
                if hasattr(c.value, "year"):
                    c.number_format = "DD/MM/YYYY"
        ws.freeze_panes = "A2"
    g = wb.create_sheet("Huong dan")
    for line in GUIDE:
        g.append([line])
    g.column_dimensions["A"].width = 110
    g["A1"].font = Font(bold=True, size=13)
    wb.save(path)
    return path


# ------------------------------------------------------------------ nhập
def _read(path: Path) -> dict[str, list[dict]]:
    """Đọc file → {kind: [ {khóa: giá trị, '_row': số dòng} ]}."""
    from openpyxl import load_workbook
    wb = load_workbook(path, data_only=True, read_only=True)
    sheet_of = {norm(t): k for k, (t, _) in SHEETS.items()}
    sheet_of.update({"khachhang": "customers", "donhang": "orders", "vattu": "items"})
    out: dict[str, list[dict]] = {}
    for ws in wb.worksheets:
        kind = sheet_of.get(norm(ws.title))
        if not kind:
            continue
        rows = list(ws.iter_rows(values_only=True))
        if not rows:
            continue
        cols = {norm(lb): k for k, lb, ro in SHEETS[kind][1] if not ro}
        head = [cols.get(norm(h)) for h in rows[0]]
        data = []
        for i, r in enumerate(rows[1:], start=2):
            d = {k: v for k, v in zip(head, r) if k and v not in (None, "") and str(v).strip() != ""}
            if d:
                d = {k: (v.strip() if isinstance(v, str) else v) for k, v in d.items()}
                d["_row"] = i
                data.append(d)
        out[kind] = data
    wb.close()
    return out


def _date(v: Any) -> str:
    d = parse_date(v)
    if not d:
        raise ValueError(f"ngày không hợp lệ «{v}» (ghi dd/mm/yyyy)")
    return d.isoformat()


def _pos(v: Any, label: str, integer: bool = False) -> float:
    x = _num(v)
    if x is None or x < 0:
        raise ValueError(f"{label} không hợp lệ «{v}»")
    return int(round(x)) if integer else x


def _import_customers(db: Database, rows: list[dict], res: dict) -> None:
    from .orders import get_or_create_customer
    for d in rows:
        name = str(d.get("name", "")).strip()
        if not name:
            continue
        info = {k: d[k] for k in ("address", "phone", "contact", "tax_code", "email") if k in d}
        if "distance_km" in d:
            info["distance_km"] = _pos(d["distance_km"], "Khoảng cách")
        new = db.q1("SELECT 1 FROM customers WHERE name=?", (name,)) is None
        get_or_create_customer(db, name, **info)
        res["added" if new else "updated"] += 1


def _import_orders(db: Database, rows: list[dict], res: dict) -> None:
    from .orders import create_order, get_or_create_customer
    for d in rows:
        code = str(d.get("code", "")).strip()
        old = db.q1("SELECT * FROM orders WHERE code=?", (code,)) if code else None
        vals: dict[str, Any] = {}
        if "quantity" in d:
            vals["quantity"] = _pos(d["quantity"], "Số lượng", True)
            if vals["quantity"] < 1:
                raise ValueError("Số lượng phải ≥ 1")
        if "unit_price" in d:
            vals["unit_price"] = _pos(d["unit_price"], "Đơn giá")
        for k in ("requested_date", "promised_date"):
            if k in d:
                vals[k] = _date(d[k])
        for k in ("board_name", "notes"):
            if k in d:
                vals[k] = str(d[k])
        jt = None
        if "jig_type" in d:
            jt = _lookup(JIG_TYPES, d["jig_type"])
            if not jt:
                raise ValueError(f"loại jig không rõ «{d['jig_type']}»")
        if old:
            if "customer" in d:
                vals["customer_id"] = get_or_create_customer(db, str(d["customer"]))
            if jt and jt != old["jig_type"]:
                if old["status"] != "quoting":
                    raise ValueError("chỉ đổi được loại jig khi đơn còn đang báo giá")
                vals["jig_type"] = jt
            vals = {k: v for k, v in vals.items() if old[k] != v}
            if vals:
                db.update("orders", old["id"], **vals)
                db.insert("order_history", order_id=old["id"], at=_now(), event="Cập nhật từ file Excel")
                res["updated"] += 1
            continue
        if not d.get("customer") or not jt:
            raise ValueError("đơn mới cần có Khách hàng và Loại jig")
        oid = create_order(db, str(d["customer"]), jt, vals.pop("quantity", 1),
                           board_name=vals.pop("board_name", ""), notes=vals.pop("notes", ""),
                           unit_price=vals.pop("unit_price", 0), requested_date=vals.pop("requested_date", None),
                           promised_date=vals.pop("promised_date", None))
        if code and not db.q1("SELECT 1 FROM orders WHERE code=? AND id<>?", (code, oid)):
            old_code = db.q1("SELECT code FROM orders WHERE id=?", (oid,))["code"]
            db.update("orders", oid, code=code)       # giữ mã đơn theo file
            src = db.data_dir / "files" / "orders" / old_code
            if src.is_dir() and not (db.data_dir / "files" / "orders" / code).exists():
                src.rename(db.data_dir / "files" / "orders" / code)
        res["added"] += 1


def _import_items(db: Database, rows: list[dict], res: dict) -> None:
    from .purchasing.service import get_or_create_supplier
    for d in rows:
        code = str(d.get("code", "")).strip()
        if not code:
            raise ValueError("thiếu Mã vật tư")
        vals: dict[str, Any] = {}
        for k in ("name", "spec", "unit"):
            if k in d:
                vals[k] = str(d[k])
        if "category" in d:
            vals["category"] = _lookup(ITEM_CATEGORIES, d["category"]) or "other"
        for k, lb in (("unit_price", "Đơn giá"), ("stock_qty", "Tồn kho"), ("min_stock", "Tồn tối thiểu")):
            if k in d:
                vals[k] = _pos(d[k], lb)
        if "lead_days" in d:
            vals["lead_days"] = _pos(d["lead_days"], "Ngày giao", True)
        if "supplier" in d:
            vals["supplier_id"] = get_or_create_supplier(db, str(d["supplier"]))
        old = db.q1("SELECT * FROM items WHERE code=?", (code,))
        if old:
            vals = {k: v for k, v in vals.items() if old[k] != v}
            if vals:
                db.update("items", old["id"], **vals)
                res["updated"] += 1
        else:
            if not vals.get("name"):
                raise ValueError("vật tư mới cần có Tên vật tư")
            db.insert("items", code=code, **vals)
            res["added"] += 1


def _now() -> str:
    from .db import now_str
    return now_str()


IMPORTERS: dict[str, tuple[Callable, str]] = {
    "customers": (_import_customers, "order.create"),
    "orders": (_import_orders, "order.create"),
    "items": (_import_items, "purchase"),
}


def import_excel(db: Database, path: Any, kinds: Optional[tuple[str, ...]] = None) -> dict:
    """Nhập file Excel. Trả {kind: {'added','updated'}, 'errors': [...]}."""
    require(db, "excel.import")
    data = _read(Path(path))
    if not data:
        raise ValueError("File không có sheet «Khach hang», «Don hang» hoặc «Vat tu»")
    res: dict[str, Any] = {"errors": []}
    for kind in ("customers", "items", "orders"):       # khách trước, đơn sau
        if kind not in data or (kinds and kind not in kinds):
            continue
        fn, perm = IMPORTERS[kind]
        require(db, perm)
        r = res[kind] = {"added": 0, "updated": 0}
        for d in data[kind]:
            try:
                fn(db, [d], r)
            except Exception as e:  # noqa: BLE001
                res["errors"].append(f"{SHEETS[kind][0]} dòng {d['_row']}: {e}")
    db.log_action("system", "import", None, Path(path).name,
                  "; ".join(f"{SHEETS[k][0]}: +{v['added']} / sửa {v['updated']}"
                            for k, v in res.items() if k != "errors"))
    return res


def summary(res: dict) -> str:
    lines = [f"{SHEETS[k][0]}: thêm {v['added']}, cập nhật {v['updated']}" for k, v in res.items() if k != "errors"]
    if res.get("errors"):
        lines += ["", f"Lỗi ({len(res['errors'])} dòng bỏ qua):"] + res["errors"][:30]
    return "\n".join(lines)
