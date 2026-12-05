"""Dữ liệu chi phí thật: giá phôi, đơn giá giờ máy, thông số cắt.

Bản cài mới có sẵn số GIẢ ĐỊNH (cột verified=0). Khi người dùng sửa trong Cài đặt hoặc nhập từ
file Excel/CSV, bản ghi được đánh dấu verified=1. Báo giá sẽ cảnh báo nếu còn dùng số giả định.
"""
from __future__ import annotations

import csv
import re
from pathlib import Path
from typing import Any, Iterable, Optional

from .db import Database

# cột file mẫu: (khóa DB, tiêu đề)
MATERIAL_COLS = [("name", "Vat lieu"), ("price_per_dm3", "Gia phoi (VND/dm3)"), ("vc", "vc (m/phut)"),
                 ("fz", "fz (mm/rang, dao D6)"), ("ap_factor", "ap (x D)"), ("density", "Khoi luong rieng (g/cm3)")]
MACHINE_COLS = [("name", "May"), ("hourly_cost", "Don gia gio may (VND/gio)")]
_LIMITS = {"price_per_dm3": (0, 1e9), "vc": (1, 2000), "fz": (0.001, 1), "ap_factor": (0.05, 3),
           "density": (0.1, 25), "hourly_cost": (0, 1e8)}


# ------------------------------------------------------------------ kiểm tra số giả định
def assumed_items(db: Database, materials: Optional[Iterable[str]] = None) -> list[str]:
    """Danh sách mục còn dùng số giả định. materials=None: tất cả vật liệu."""
    out: list[str] = []
    if materials is None:
        rows = db.q("SELECT name FROM materials WHERE COALESCE(verified,0)=0 ORDER BY name")
    else:
        names = sorted({m for m in materials if m})
        rows = [r for n in names for r in db.q(
            "SELECT name FROM materials WHERE lower(name)=lower(?) AND COALESCE(verified,0)=0", (n,))]
    out += [f"Vật liệu {r['name']}: giá phôi/thông số cắt còn là số giả định" for r in rows]
    for r in db.q("SELECT name FROM machines WHERE kind='cnc_mill' AND active=1 AND COALESCE(verified,0)=0"):
        out.append(f"Máy {r['name']}: đơn giá giờ máy còn là số giả định")
    if db.get_setting("labor_cost_verified", "0") != "1":
        out.append("Chi phí nhân công/giờ còn là số giả định")
    return out


# ------------------------------------------------------------------ xuất / nhập bảng giá
def export_template(db: Database, path: Any) -> Path:
    """Xuất file Excel chứa giá/thông số hiện tại để người dùng sửa rồi nhập lại."""
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    path = Path(path)
    wb = Workbook()
    ws = wb.active
    ws.title = "Vat lieu"
    sheets = [(ws, MATERIAL_COLS, db.q("SELECT * FROM materials ORDER BY name")),
              (wb.create_sheet("May"), MACHINE_COLS,
               db.q("SELECT * FROM machines WHERE kind='cnc_mill' ORDER BY name"))]
    for sh, cols, rows in sheets:
        sh.append([c[1] for c in cols] + ["Trang thai"])
        for c in sh[1]:
            c.font = Font(bold=True)
            c.fill = PatternFill("solid", fgColor="DDEBF7")
        for r in rows:
            sh.append([r[k] for k, _ in cols] + ["DA NHAP" if r["verified"] else "GIA DINH"])
        for i in range(len(cols) + 1):
            sh.column_dimensions[chr(65 + i)].width = 24
    wb.save(path)
    return path


def _read_rows(path: Path) -> dict[str, list[list[Any]]]:
    if path.suffix.lower() == ".csv":
        with open(path, encoding="utf-8-sig", newline="") as f:
            rows = list(csv.reader(f))
        # CSV chỉ một bảng: nhận dạng theo tiêu đề cột 2
        key = "May" if rows and len(rows[0]) > 1 and "gio may" in rows[0][1].lower() else "Vat lieu"
        return {key: rows}
    from openpyxl import load_workbook
    wb = load_workbook(path, data_only=True, read_only=True)
    return {ws.title: [list(r) for r in ws.iter_rows(values_only=True)] for ws in wb.worksheets}


def _num(v: Any) -> Optional[float]:
    """Đọc số kiểu Excel/VN: 350000, 350.000, 350,000, 0,03, 0.03, 1.234,5 ..."""
    if v is None or str(v).strip() == "":
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().replace(" ", "").replace("đ", "").replace("VND", "")
    if "." in s and "," in s:
        dec = "." if s.rfind(".") > s.rfind(",") else ","
        s = s.replace("," if dec == "." else ".", "").replace(",", ".")
    else:
        sep = "." if "." in s else ("," if "," in s else "")
        if sep and re.fullmatch(rf"[1-9]\d{{0,2}}(\{sep}\d{{3}})+", s):
            s = s.replace(sep, "")            # dấu phân cách hàng nghìn
        else:
            s = s.replace(",", ".")
    return float(s)


def import_cost_data(db: Database, path: Any) -> dict:
    """Nhập giá phôi/thông số cắt (sheet 'Vat lieu') và đơn giá giờ máy (sheet 'May').

    Vật liệu chưa có sẽ được thêm mới. Ô trống = giữ nguyên. Dòng có số thay đổi, hoặc cột
    «Trang thai» ghi DA NHAP (xác nhận số cũ là đúng), được đánh dấu là số thật.
    Trả về số dòng cập nhật và lỗi.
    """
    path = Path(path)
    data = _read_rows(path)
    res = {"materials": 0, "machines": 0, "added": 0, "errors": []}
    for sheet, cols, table in (("Vat lieu", MATERIAL_COLS, "materials"), ("May", MACHINE_COLS, "machines")):
        rows = data.get(sheet)
        if not rows:
            continue
        for i, row in enumerate(rows[1:], start=2):
            if not row or row[0] is None or str(row[0]).strip() == "":
                continue
            name = str(row[0]).strip()
            vals: dict[str, float] = {}
            try:
                for (k, label), v in zip(cols[1:], row[1:]):
                    x = _num(v)
                    if x is None:
                        continue
                    lo, hi = _LIMITS[k]
                    if not lo <= x <= hi:
                        raise ValueError(f"{label} = {x:g} ngoài khoảng {lo:g}..{hi:g}")
                    vals[k] = x
            except ValueError as e:
                res["errors"].append(f"{sheet} dòng {i} ({name}): {e}")
                continue
            r = db.q1(f"SELECT * FROM {table} WHERE lower(name)=lower(?)", (name,))
            status = str(row[len(cols)] or "").strip().upper() if len(row) > len(cols) else ""
            if r:
                changed = any(abs(float(r[k] or 0) - v) > 1e-9 for k, v in vals.items())
                if not changed and (status != "DA NHAP" or r["verified"]):
                    continue        # giữ nguyên số cũ, vẫn là giả định nếu chưa xác nhận
                db.update(table, r["id"], verified=1, **vals)
            elif table == "materials":
                db.insert(table, name=name, verified=1, **vals)
                res["added"] += 1
            else:
                res["errors"].append(f"{sheet} dòng {i}: không có máy «{name}» (thêm máy trong Cài đặt trước)")
                continue
            res[table] += 1
    return res
