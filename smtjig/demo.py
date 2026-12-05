"""Dữ liệu mẫu cho từng loại jig — để tập dùng phần mềm, không ảnh hưởng dữ liệu thật.

`load_demo(db)` tạo khách «KHÁCH MẪU (tập dùng)» và mỗi loại jig một đơn, nạp sẵn bộ Gerber mẫu
(bảng mạch 120×80, 35 linh kiện), xác nhận kích thước linh kiện và tạo thiết kế sơ bộ.
`remove_demo(db)` xóa sạch các đơn mẫu đó (kèm thư mục file).
"""
from __future__ import annotations

import shutil
import sys
from pathlib import Path
from typing import Callable, Optional

from .db import Database

DEMO_CUSTOMER = "KHÁCH MẪU (tập dùng)"
DEMO_TAG = "[MẪU]"

# loại jig -> (tên bo, số lượng, tham số thiết kế riêng, ghi chú hướng dẫn)
DEMO_ORDERS: dict[str, tuple[str, int, dict, str]] = {
    "smt_carrier": ("DEMO-MAIN V1", 4, {"jig_w": 180, "jig_h": 140, "engrave_code": "MAU-CR01"},
                    "Carrier nhôm 5 mm chạy suốt dây chuyền. Khách cho kích thước jig 180×140 → nhập jig_w/jig_h; "
                    "hốc hạ PCB sâu = dày PCB − 0.1; ray mặt sau 10 mm; khắc mã MAU-CR01."),
    "wave_pallet": ("DEMO-MAIN V1", 2, {"thickness": 8.0},
                    "Pallet hàn sóng Durostone 8 mm: cửa sổ hàn quanh chân THT, che linh kiện SMD mặt dưới, "
                    "vát 45° mặt dưới cửa sổ, chừa 6 mm vùng kẹp ray."),
    "reflow_carrier": ("DEMO-MAIN V1", 3, {"thickness": 5.0},
                       "Carrier reflow Durostone 5 mm: hốc ôm PCB, lỗ thoát nhiệt D5.5, hốc tránh linh kiện mặt dưới."),
    "print_support": ("DEMO-MAIN V1", 1, {},
                      "Jig đỡ in kem: đỡ mặt dưới khi in mặt trên; chiều dày tự tính theo linh kiện mặt dưới "
                      "cao nhất; đỉnh chốt thấp hơn mặt PCB 0.3 mm (không chạm stencil)."),
    "router_fixture": ("DEMO-MAIN V1", 1, {},
                       "Đồ gá phân bản/router POM 10 mm + tấm ép Bakelite 8 mm: rãnh dao router D2 + 1, "
                       "định vị bằng chốt lỗ PCB."),
    "assembly_jig": ("DEMO-MAIN V1", 2, {},
                     "Jig lắp ráp POM 15 mm: hốc ôm PCB sâu 1 mm, hốc tránh chân THT, lỗ bắt vít."),
}


def sample_zip() -> Path:
    """Bộ Gerber mẫu (chạy mã nguồn: samples/; bản EXE: đóng gói kèm trong thư mục samples)."""
    here = Path(__file__).resolve().parent
    cands = [here.parent / "samples" / "demo_board.zip", here / "resources" / "samples" / "demo_board.zip"]
    if hasattr(sys, "_MEIPASS"):
        cands.insert(0, Path(sys._MEIPASS) / "samples" / "demo_board.zip")  # type: ignore[attr-defined]
    for p in cands:
        if p.is_file():
            return p
    raise FileNotFoundError("Không tìm thấy bộ file mẫu demo_board.zip")


def demo_orders(db: Database) -> list[dict]:
    return [dict(r) for r in db.q(
        "SELECT o.id, o.code, o.jig_type, o.status FROM orders o JOIN customers c ON c.id=o.customer_id "
        "WHERE c.name=? ORDER BY o.id", (DEMO_CUSTOMER,))]


def load_demo(db: Database, jig_types: Optional[list[str]] = None, design: bool = True,
              progress: Optional[Callable[[str], None]] = None) -> list[int]:
    """Tạo đơn mẫu cho từng loại jig. Trả danh sách id đơn đã tạo."""
    from . import orders as O, workflow as W
    zp = sample_zip()
    ids = []
    for jt in jig_types or list(DEMO_ORDERS):
        board, qty, params, note = DEMO_ORDERS[jt]
        if progress:
            progress(f"Tạo đơn mẫu {jt}...")
        oid = O.create_order(db, DEMO_CUSTOMER, jt, qty, board_name=board, notes=f"{DEMO_TAG} {note}",
                             contact="Anh Mẫu", phone="0900 000 000", distance_km=12)
        ids.append(oid)
        if not design:
            continue
        _, missing = W.import_board_files(db, oid, [zp])
        for c in {c.package: c for c in missing}.values():
            W.set_component_dims(db, oid, c.package, c.length or 2, c.width or 2, c.height or 1.5)
        W.make_preliminary_design(db, oid, params or None)
    return ids


def remove_demo(db: Database) -> int:
    rows = demo_orders(db)
    for r in rows:
        db.x("DELETE FROM production_jobs WHERE order_id=?", (r["id"],))
        db.x("DELETE FROM order_materials WHERE order_id=?", (r["id"],))
        db.x("UPDATE po_lines SET order_id=NULL WHERE order_id=?", (r["id"],))
        db.x("DELETE FROM orders WHERE id=?", (r["id"],))
        shutil.rmtree(db.data_dir / "files" / "orders" / r["code"], ignore_errors=True)
    c = db.q1("SELECT id FROM customers WHERE name=?", (DEMO_CUSTOMER,))
    if c and not db.q1("SELECT 1 FROM orders WHERE customer_id=?", (c["id"],)):
        db.x("DELETE FROM customers WHERE id=?", (c["id"],))
    return len(rows)


def write_excel_template(path) -> Path:
    """File Excel mẫu có sẵn vài dòng ví dụ (mỗi loại jig một đơn) để tập nhập dữ liệu."""
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    from .excel_io import GUIDE, SHEETS
    from .models import JIG_TYPES
    examples = {
        "customers": [["Công ty Điện tử ABC", "KCN Quang Minh, Hà Nội", "0912 345 678", "Chị Lan", "0101234567",
                       "lan@abc.vn", 25],
                      ["Công ty XYZ Việt Nam", "KCN Yên Phong, Bắc Ninh", "0987 654 321", "Anh Hùng", "", "", 40]],
        "orders": [["", "Công ty Điện tử ABC", JIG_TYPES[jt], q, f"MAIN-{i + 1:02d}", 0, "", "", n[:60]]
                   for i, (jt, (_, q, _, n)) in enumerate(DEMO_ORDERS.items())],
        "items": [["CHOT-D3x10", "Chốt định vị SUS304 D3×10", "Chốt", "D3 h6 × 10", "cái", "Cơ khí Minh Phát",
                   8000, 3, 50, 20],
                  ["PHOI-DURO-8", "Phôi Durostone dày 8", "Phôi tấm", "500×600×8", "tấm", "Vật liệu Á Châu",
                   1500000, 5, 2, 1]],
    }
    path = Path(path)
    wb = Workbook()
    wb.remove(wb.active)
    for kind, (title, cols) in SHEETS.items():
        ws = wb.create_sheet(title)
        cols = [c for c in cols if not c[2]]
        ws.append([c[1] for c in cols])
        for c in ws[1]:
            c.font = Font(bold=True)
            c.fill = PatternFill("solid", fgColor="DDEBF7")
        for r in examples[kind]:
            ws.append(r)
        for i in range(len(cols)):
            ws.column_dimensions[chr(65 + i)].width = 22
    g = wb.create_sheet("Huong dan")
    for line in GUIDE:
        g.append([line])
    g.column_dimensions["A"].width = 110
    wb.save(path)
    return path
