"""Trang Mua hàng & Kho: thiếu hụt vật tư, đơn mua hàng (PO) + nhập hàng về, kho vật tư, nhà cung cấp."""
from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from typing import Any, Optional

from PySide6.QtCore import QDate, Qt, Signal
from PySide6.QtWidgets import (QComboBox, QDateEdit, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout,
                               QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit, QMessageBox,
                               QPushButton, QSplitter, QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout,
                               QWidget)

from ..db import Database
from ..documents.fmt import parse_date
from ..purchasing import service as P
from .common import busy, confirm, error_box, fmt_dt, info_box, money
from .page_production import BLUE, GREEN, LATE_FG, ColorTable, make_button
from .page_settings import ask_record

ITEM_CATEGORIES = [("raw_plate", "Phôi tấm"), ("pin", "Chốt định vị"), ("bushing", "Bạc dẫn hướng"),
                   ("screw", "Ốc vít"), ("spring", "Lò xo"), ("clamp", "Kẹp"), ("magnet", "Nam châm"),
                   ("handle", "Tay cầm"), ("other", "Khác")]
CAT_NAME = dict(ITEM_CATEGORIES)
UNITS = [(u, u) for u in ("cái", "bộ", "tấm", "con", "chiếc", "m", "mm", "kg", "hộp")]


def _q(v: Any) -> str:
    try:
        return f"{float(v):g}"
    except (TypeError, ValueError):
        return ""


def po_is_overdue(po: dict, today: Optional[date] = None) -> bool:
    if po.get("status") not in P.OPEN_PO_STATUSES:
        return False
    d = parse_date(po.get("expected_date"))
    return bool(d and d < (today or date.today()))


# --------------------------------------------------------------------------- hộp thoại nhập hàng
class ReceiveDialog(QDialog):
    """Thủ kho nhập số lượng thực nhận cho từng dòng PO."""
    COLS = ["Mã hàng", "Tên hàng", "Quy cách", "ĐVT", "SL đặt", "Đã nhận", "Còn thiếu", "Nhập lần này"]

    def __init__(self, po: dict, parent=None):
        super().__init__(parent)
        self.po = po
        self.setWindowTitle(f"Nhập hàng về — {po['code']}")
        self.resize(980, 520)
        lay = QVBoxLayout(self)
        head = QLabel(f"<b style='font-size:16px'>NHẬP HÀNG VỀ KHO — {po['code']}</b><br>"
                      f"Nhà cung cấp: <b>{po.get('supplier_name') or ''}</b> • "
                      f"Ngày cần hàng: {fmt_dt(po.get('expected_date'), False)}")
        lay.addWidget(head)
        hint = QLabel("Ghi số lượng THỰC NHẬN ở cột «Nhập lần này» (để 0 nếu dòng đó chưa về). "
                      "Phần mềm tự cộng tồn kho và giữ hàng cho đơn đang thiếu.")
        hint.setWordWrap(True)
        hint.setStyleSheet("color:#555;")
        lay.addWidget(hint)
        self.lines = [ln for ln in po["lines"]]
        self.table = QTableWidget(len(self.lines), len(self.COLS))
        self.table.setHorizontalHeaderLabels(self.COLS)
        self.table.verticalHeader().setVisible(False)
        self.spins: list[QDoubleSpinBox] = []
        for r, ln in enumerate(self.lines):
            remain = max(0.0, float(ln["qty"]) - float(ln["received_qty"] or 0))
            vals = [ln["code"], ln["name"], ln.get("spec") or "", ln.get("unit") or "", _q(ln["qty"]),
                    _q(ln["received_qty"]), _q(remain)]
            for c, v in enumerate(vals):
                it = QTableWidgetItem(str(v))
                it.setFlags(it.flags() & ~Qt.ItemIsEditable)
                if c >= 4:
                    it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.table.setItem(r, c, it)
            sp = QDoubleSpinBox()
            sp.setDecimals(0 if (ln.get("unit") or "") in ("cái", "bộ", "tấm", "con", "chiếc") else 2)
            sp.setRange(0, max(remain, float(ln["qty"])) * 10 + 1000)
            sp.setValue(remain)
            sp.setAlignment(Qt.AlignRight)
            sp.setStyleSheet("font-weight:600;")
            self.spins.append(sp)
            self.table.setCellWidget(r, 7, sp)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(1, QHeaderView.Stretch)
        lay.addWidget(self.table, 1)
        quick = QHBoxLayout()
        quick.addWidget(make_button("Nhận đủ tất cả", self.fill_all))
        quick.addWidget(make_button("Xóa hết về 0", self.clear_all))
        quick.addStretch(1)
        lay.addLayout(quick)
        form = QFormLayout()
        self.ed_by = QLineEdit()
        self.ed_by.setPlaceholderText("Tên thủ kho / người nhận hàng")
        self.de_at = QDateEdit(QDate.currentDate())
        self.de_at.setCalendarPopup(True)
        self.de_at.setDisplayFormat("dd/MM/yyyy")
        self.ed_note = QLineEdit()
        self.ed_note.setPlaceholderText("Số phiếu giao của NCC, tình trạng hàng...")
        form.addRow("Người nhận *:", self.ed_by)
        form.addRow("Ngày nhận:", self.de_at)
        form.addRow("Ghi chú:", self.ed_note)
        lay.addLayout(form)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Nhập kho")
        bb.button(QDialogButtonBox.Ok).setStyleSheet(GREEN)
        bb.button(QDialogButtonBox.Cancel).setText("Hủy")
        bb.accepted.connect(self._accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def fill_all(self) -> None:
        for ln, sp in zip(self.lines, self.spins):
            sp.setValue(max(0.0, float(ln["qty"]) - float(ln["received_qty"] or 0)))

    def clear_all(self) -> None:
        for sp in self.spins:
            sp.setValue(0)

    def entries(self) -> list[tuple[int, float]]:
        return [(ln["id"], sp.value()) for ln, sp in zip(self.lines, self.spins) if sp.value() > 0]

    def received_by(self) -> str:
        return self.ed_by.text().strip()

    def note(self) -> str:
        return self.ed_note.text().strip()

    def received_at(self) -> str:
        d = self.de_at.date().toPython()
        if d == date.today():
            return datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        return f"{d.isoformat()} 08:00:00"

    def _accept(self) -> None:
        if not self.entries():
            QMessageBox.warning(self, "Chưa nhập số lượng", "Chưa có dòng nào có số lượng nhận > 0.")
            return
        if not self.received_by():
            QMessageBox.warning(self, "Thiếu người nhận", "Hãy ghi tên người nhận hàng.")
            return
        over = [ln["code"] for ln, sp in zip(self.lines, self.spins)
                if sp.value() > float(ln["qty"]) - float(ln["received_qty"] or 0) + 1e-9]
        if over and QMessageBox.question(self, "Nhận vượt số đặt",
                                         "Các mã sau nhận NHIỀU HƠN số còn thiếu:\n" + "\n".join(over) +
                                         "\n\nVẫn nhập kho?") != QMessageBox.Yes:
            return
        self.accept()


# --------------------------------------------------------------------------- trang
class PurchasingPage(QWidget):
    open_order_requested = Signal(int)

    def __init__(self, db: Database, parent=None):
        super().__init__(parent)
        self.db = db
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 12)
        title = QLabel("Mua hàng & Kho vật tư")
        title.setStyleSheet("font-size:20px; font-weight:700;")
        lay.addWidget(title)
        self.tabs = QTabWidget()
        lay.addWidget(self.tabs, 1)
        self.tabs.addTab(self._build_shortages(), "Thiếu hụt && đề xuất mua")
        self.tabs.addTab(self._build_pos(), "Đơn mua hàng")
        self.tabs.addTab(self._build_items(), "Kho vật tư")
        self.tabs.addTab(self._build_suppliers(), "Nhà cung cấp")
        self.refresh()

    # ================================================================ thiếu hụt
    def _build_shortages(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        bar = QHBoxLayout()
        self.btn_auto = make_button("Tạo đơn mua hàng tự động", self.auto_create,
                                    "Gom phần còn thiếu (chưa đặt) theo nhà cung cấp thành các PO nháp", GREEN)
        bar.addWidget(self.btn_auto)
        bar.addWidget(make_button("Làm mới", self.refresh_shortages))
        bar.addStretch(1)
        self.lb_short = QLabel()
        bar.addWidget(self.lb_short)
        lay.addLayout(bar)
        note = QLabel("«Cần mua thêm» = thiếu cho các đơn đang mở − số lượng đã đặt ở PO chưa về. "
                      "Dòng đỏ: chưa có PO cho phần thiếu.")
        note.setStyleSheet("color:#555;")
        lay.addWidget(note)
        self.tbl_short = ColorTable([
            ("code", "Mã hàng"), ("name", "Tên hàng"), ("spec", "Quy cách"), ("unit", "ĐVT"),
            ("supplier_name", "Nhà cung cấp"), ("missing", "Thiếu", _q), ("on_order", "Đang đặt", _q),
            ("to_buy", "Cần mua thêm", _q), ("unit_price", "Đơn giá", money), ("lead_days", "Ngày giao (ngày)"),
            ("orders", "Cho đơn hàng"),
        ])
        self.tbl_short.set_style(fg=lambda r: LATE_FG if r.get("to_buy", 0) > 1e-9 else None,
                                 bold=lambda r: r.get("to_buy", 0) > 1e-9)
        lay.addWidget(self.tbl_short, 1)
        return w

    def refresh_shortages(self) -> None:
        rows = []
        for s in P.shortages(self.db):
            s = dict(s)
            s["orders"] = ", ".join(s.get("order_codes") or [])
            rows.append(s)
        self.tbl_short.set_rows(rows)
        need = sum(1 for r in rows if r["to_buy"] > 1e-9)
        self.lb_short.setText(f"{len(rows)} mã đang thiếu • {need} mã cần đặt mua thêm")
        self.btn_auto.setEnabled(need > 0)

    def auto_create(self) -> list[int]:
        try:
            ids = busy(lambda: P.auto_create_pos(self.db))
        except Exception as e:  # noqa: BLE001
            error_box(self, "Không tạo được đơn mua hàng", e)
            return []
        self.refresh()
        if ids:
            codes = [self.db.q1("SELECT code FROM purchase_orders WHERE id=?", (i,))["code"] for i in ids]
            info_box(self, "Đã tạo đơn mua hàng",
                     f"Đã tạo {len(ids)} đơn mua hàng NHÁP: {', '.join(codes)}.\n\n"
                     "Kiểm tra rồi bấm «In/Xuất PDF» gửi nhà cung cấp và «Đánh dấu đã gửi».")
            self.tabs.setCurrentIndex(1)
            self.tbl_po.select_where(lambda r: r["id"] == ids[0])
        else:
            info_box(self, "Không cần mua thêm", "Mọi phần thiếu đều đã có đơn mua hàng.")
        return ids

    # ================================================================ PO
    def _build_pos(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        bar = QHBoxLayout()
        bar.addWidget(QLabel("Trạng thái:"))
        self.cb_po_status = QComboBox()
        self.cb_po_status.addItem("Đang mở (chưa nhận đủ)", "open")
        self.cb_po_status.addItem("Tất cả", None)
        for k, v in P.PO_STATUSES.items():
            self.cb_po_status.addItem(v, k)
        self.cb_po_status.currentIndexChanged.connect(lambda *_: self.refresh_pos())
        bar.addWidget(self.cb_po_status)
        bar.addSpacing(16)
        self.btn_receive = make_button("NHẬP HÀNG VỀ", self.receive_selected,
                                       "Ghi nhận hàng của PO đang chọn đã về kho", GREEN)
        self.btn_receive.setMinimumWidth(160)
        bar.addWidget(self.btn_receive)
        bar.addWidget(make_button("In/Xuất PDF", self.print_po))
        bar.addWidget(make_button("Đánh dấu đã gửi", self.mark_sent, "PO đã gửi cho nhà cung cấp"))
        bar.addWidget(make_button("Hủy PO", self.cancel_selected))
        bar.addStretch(1)
        lay.addLayout(bar)
        split = QSplitter(Qt.Vertical)
        self.tbl_po = ColorTable([
            ("code", "Mã PO"), ("supplier_name", "Nhà cung cấp"), ("status_name", "Trạng thái"),
            ("created_at", "Ngày lập", lambda v: fmt_dt(v, False)), ("sent_at", "Ngày gửi", lambda v: fmt_dt(v, False)),
            ("expected_date", "Ngày cần hàng", lambda v: fmt_dt(v, False)), ("total", "Giá trị (chưa VAT)", money),
            ("overdue_text", "Ghi chú"),
        ])
        self.tbl_po.set_style(fg=lambda r: LATE_FG if r.get("overdue") else
                              ("#9ca3af" if r.get("status") == "cancelled" else None),
                              bold=lambda r: bool(r.get("overdue")))
        self.tbl_po.selectionModel().currentRowChanged.connect(lambda *_: self.load_po_lines())
        self.tbl_po.doubleClicked.connect(lambda *_: self.receive_selected())
        split.addWidget(self.tbl_po)
        box = QWidget()
        bl = QVBoxLayout(box)
        bl.setContentsMargins(0, 0, 0, 0)
        self.lb_po = QLabel("Chọn một đơn mua hàng để xem chi tiết")
        self.lb_po.setStyleSheet("font-weight:600; margin-top:4px;")
        bl.addWidget(self.lb_po)
        self.tbl_lines = ColorTable([
            ("code", "Mã hàng"), ("name", "Tên hàng"), ("spec", "Quy cách"), ("unit", "ĐVT"),
            ("qty", "SL đặt", _q), ("received_qty", "Đã nhận", _q), ("remain", "Còn thiếu", _q),
            ("unit_price", "Đơn giá", money), ("amount", "Thành tiền", money), ("order_code", "Cho đơn hàng"),
        ])
        self.tbl_lines.set_style(fg=lambda r: "#15803d" if r.get("remain", 0) <= 1e-9 else None)
        bl.addWidget(self.tbl_lines)
        split.addWidget(box)
        split.setStretchFactor(0, 1)
        split.setStretchFactor(1, 1)
        lay.addWidget(split, 1)
        return w

    def refresh_pos(self) -> None:
        cur = self.selected_po_id()
        st = self.cb_po_status.currentData()
        rows = P.list_pos(self.db, None if st in (None, "open") else st)
        if st == "open":
            rows = [r for r in rows if r["status"] in P.OPEN_PO_STATUSES]
        today = date.today()
        for r in rows:
            r["overdue"] = po_is_overdue(r, today)
            r["overdue_text"] = "QUÁ HẠN GIAO" if r["overdue"] else (r.get("notes") or "")
        self.tbl_po.set_rows(rows)
        if cur is not None:
            self.tbl_po.select_where(lambda r: r["id"] == cur)
        self.load_po_lines()

    def selected_po_id(self) -> Optional[int]:
        r = self.tbl_po.selected_row() if hasattr(self, "tbl_po") else None
        return r["id"] if r else None

    def load_po_lines(self) -> None:
        pid = self.selected_po_id()
        if pid is None:
            self.tbl_lines.set_rows([])
            self.lb_po.setText("Chọn một đơn mua hàng để xem chi tiết")
            return
        d = P.po_detail(self.db, pid)
        for ln in d["lines"]:
            ln["remain"] = max(0.0, float(ln["qty"]) - float(ln["received_qty"] or 0))
        self.tbl_lines.set_rows(d["lines"])
        self.lb_po.setText(f"Chi tiết {d['code']} — {d['supplier_name'] or ''} — {d['status_name']} — "
                           f"tổng {money(d['subtotal'])} (chưa VAT)")

    def _need_po(self) -> Optional[dict]:
        pid = self.selected_po_id()
        if pid is None:
            info_box(self, "Chưa chọn PO", "Hãy chọn một đơn mua hàng trong danh sách.")
            return None
        return P.po_detail(self.db, pid)

    def print_po(self) -> Optional[Path]:
        from ..documents.pdf import open_file, purchase_order_pdf
        po = self._need_po()
        if not po:
            return None
        path = self.db.files_dir("don_mua_hang") / f"{po['code']}.pdf"
        try:
            busy(lambda: purchase_order_pdf(self.db, po["id"], path))
        except Exception as e:  # noqa: BLE001
            error_box(self, "Không tạo được PDF", e)
            return None
        if not open_file(path):
            info_box(self, "Đã tạo PDF", f"Đã lưu đơn mua hàng tại:\n{path}")
        return path

    def mark_sent(self) -> bool:
        po = self._need_po()
        if not po:
            return False
        try:
            P.mark_po_sent(self.db, po["id"])
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "Không cập nhật được", str(e))
            return False
        self.refresh_pos()
        return True

    def cancel_selected(self) -> bool:
        po = self._need_po()
        if not po:
            return False
        if po["status"] in ("received", "cancelled"):
            QMessageBox.warning(self, "Không thể hủy", f"PO {po['code']} đang ở trạng thái «{po['status_name']}».")
            return False
        msg = f"Hủy đơn mua hàng {po['code']}?"
        if any(float(ln["received_qty"] or 0) > 0 for ln in po["lines"]):
            msg += "\n\nLưu ý: PO đã nhận một phần, phần đã nhập kho vẫn giữ nguyên."
        if not confirm(self, "Hủy đơn mua hàng", msg):
            return False
        P.cancel_po(self.db, po["id"])
        self.refresh()
        return True

    def receive_selected(self) -> int:
        po = self._need_po()
        if not po:
            return 0
        if po["status"] == "cancelled":
            QMessageBox.warning(self, "PO đã hủy", f"PO {po['code']} đã hủy, không nhập hàng được.")
            return 0
        if po["status"] == "received" and not confirm(self, "PO đã nhận đủ",
                                                      f"PO {po['code']} đã nhận đủ. Vẫn nhập thêm?"):
            return 0
        dlg = ReceiveDialog(po, self)
        if dlg.exec() != QDialog.Accepted:
            return 0
        return self.do_receive(dlg.entries(), dlg.received_by(), dlg.note(), dlg.received_at())

    def do_receive(self, entries: list[tuple[int, float]], received_by: str, note: str = "",
                   received_at: Any = None) -> int:
        n = 0
        errors = []
        for line_id, qty in entries:
            try:
                P.receive(self.db, line_id, qty, received_by=received_by, note=note, received_at=received_at)
                n += 1
            except Exception as e:  # noqa: BLE001
                errors.append(str(e))
        self.refresh()
        msg = f"Đã nhập kho {n} dòng hàng."
        if errors:
            msg += "\n\nLỗi:\n" + "\n".join(errors)
            QMessageBox.warning(self, "Nhập hàng", msg)
        else:
            info_box(self, "Nhập hàng", msg + "\nTồn kho và vật tư giữ cho đơn hàng đã được cập nhật.")
        return n

    # ================================================================ kho
    def _build_items(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        bar = QHBoxLayout()
        self.ed_item_search = QLineEdit()
        self.ed_item_search.setPlaceholderText("Tìm mã / tên / quy cách...")
        self.ed_item_search.setClearButtonEnabled(True)
        self.ed_item_search.setMinimumWidth(240)
        self.ed_item_search.textChanged.connect(lambda *_: self.refresh_items())
        bar.addWidget(self.ed_item_search)
        self.cb_item_cat = QComboBox()
        self.cb_item_cat.addItem("Tất cả nhóm", None)
        for k, v in ITEM_CATEGORIES:
            self.cb_item_cat.addItem(v, k)
        self.cb_item_cat.currentIndexChanged.connect(lambda *_: self.refresh_items())
        bar.addWidget(self.cb_item_cat)
        bar.addSpacing(12)
        bar.addWidget(make_button("Thêm vật tư", self.add_item, style=BLUE))
        bar.addWidget(make_button("Sửa", self.edit_item))
        bar.addWidget(make_button("Xóa", self.delete_item))
        bar.addWidget(make_button("Điều chỉnh tồn (kiểm kê)", self.adjust_stock,
                                  "Nhập số lượng thực tế đếm được trong kho"))
        bar.addStretch(1)
        lay.addLayout(bar)
        self.tbl_items = ColorTable([
            ("code", "Mã"), ("name", "Tên"), ("category", "Nhóm", lambda v: CAT_NAME.get(v, v or "")),
            ("spec", "Quy cách"), ("unit", "ĐVT"), ("stock_qty", "Tồn kho", _q), ("reserved_qty", "Đã giữ chỗ", _q),
            ("free_qty", "Còn tự do", _q), ("min_stock", "Tồn tối thiểu", _q), ("unit_price", "Đơn giá", money),
            ("supplier_name", "Nhà cung cấp"), ("lead_days", "Ngày giao TB"),
        ])
        self.tbl_items.set_style(fg=lambda r: LATE_FG if r.get("low") else None, bold=lambda r: bool(r.get("low")))
        self.tbl_items.doubleClicked.connect(lambda *_: self.edit_item())
        lay.addWidget(self.tbl_items, 1)
        self.lb_items = QLabel()
        lay.addWidget(self.lb_items)
        return w

    def refresh_items(self) -> None:
        rows = [dict(r) for r in self.db.q("""SELECT i.*, s.name AS supplier_name FROM items i
                                             LEFT JOIN suppliers s ON s.id=i.supplier_id ORDER BY i.category, i.code""")]
        txt = self.ed_item_search.text().strip().lower()
        cat = self.cb_item_cat.currentData()
        out = []
        for r in rows:
            if cat and r["category"] != cat:
                continue
            if txt and txt not in f"{r['code']} {r['name']} {r['spec']}".lower():
                continue
            r["free_qty"] = float(r["stock_qty"] or 0) - float(r["reserved_qty"] or 0)
            r["low"] = float(r["min_stock"] or 0) > 0 and float(r["stock_qty"] or 0) < float(r["min_stock"])
            out.append(r)
        self.tbl_items.set_rows(out)
        low = sum(1 for r in out if r["low"])
        self.lb_items.setText(f"{len(out)} mã vật tư • giá trị tồn: "
                              f"{money(sum(float(r['stock_qty'] or 0) * float(r['unit_price'] or 0) for r in out))}"
                              + (f" • <span style='color:{LATE_FG}'><b>{low} mã dưới tồn tối thiểu</b></span>"
                                 if low else ""))

    def _supplier_choices(self) -> list[tuple]:
        return [(None, "(chưa chọn)")] + [(r["id"], r["name"]) for r in
                                          self.db.q("SELECT id, name FROM suppliers ORDER BY name")]

    def _item_fields(self, new: bool) -> list[tuple]:
        return [
            ("code", "Mã vật tư", "text", {"required": True}),
            ("name", "Tên vật tư", "text", {"required": True}),
            ("category", "Nhóm", "choice", {"choices": ITEM_CATEGORIES, "default": "other"}),
            ("spec", "Quy cách", "text"),
            ("unit", "Đơn vị tính", "choice", {"choices": UNITS, "editable": True, "default": "cái"}),
            ("supplier_id", "Nhà cung cấp", "choice", {"choices": self._supplier_choices()}),
            ("unit_price", "Đơn giá", "money", {"suffix": " đ"}),
            ("lead_days", "Ngày giao hàng TB", "int", {"max": 365, "suffix": " ngày", "default": 3}),
            ("min_stock", "Tồn tối thiểu", "float", {"max": 1e7, "decimals": 2}),
        ] + ([("stock_qty", "Tồn kho ban đầu", "float", {"max": 1e7, "decimals": 2})] if new else [])

    def _item_validator(self, old: Optional[dict]):
        def v(vals: dict) -> Optional[str]:
            r = self.db.q1("SELECT id FROM items WHERE code=?", (vals["code"],))
            if r and (not old or r["id"] != old["id"]):
                return f"Mã vật tư «{vals['code']}» đã tồn tại."
            if not vals.get("unit"):
                return "Chưa nhập đơn vị tính."
            return None
        return v

    def add_item(self, values: Optional[dict] = None) -> Optional[int]:
        vals = values or ask_record(self, "Thêm vật tư", self._item_fields(True), None, self._item_validator(None))
        if not vals:
            return None
        try:
            iid = self.db.insert("items", **vals)
        except Exception as e:  # noqa: BLE001
            error_box(self, "Không lưu được", e)
            return None
        self.refresh_items()
        self.refresh_suppliers()
        return iid

    def edit_item(self, values: Optional[dict] = None) -> bool:
        row = self.tbl_items.selected_row()
        if not row:
            info_box(self, "Chưa chọn vật tư", "Hãy chọn một vật tư trong bảng.")
            return False
        vals = values or ask_record(self, f"Sửa vật tư {row['code']}", self._item_fields(False), row,
                                    self._item_validator(row))
        if not vals:
            return False
        try:
            self.db.update("items", row["id"], **vals)
        except Exception as e:  # noqa: BLE001
            error_box(self, "Không lưu được", e)
            return False
        self.refresh()
        return True

    def delete_item(self) -> bool:
        row = self.tbl_items.selected_row()
        if not row:
            info_box(self, "Chưa chọn vật tư", "Hãy chọn một vật tư trong bảng.")
            return False
        used = self.db.q1("SELECT (SELECT COUNT(*) FROM po_lines WHERE item_id=?) + "
                          "(SELECT COUNT(*) FROM order_materials WHERE item_id=?) n", (row["id"], row["id"]))["n"]
        if used:
            QMessageBox.warning(self, "Không thể xóa",
                                f"Vật tư {row['code']} đã dùng trong đơn hàng / đơn mua hàng nên không xóa được.")
            return False
        if not confirm(self, "Xóa vật tư", f"Xóa vật tư {row['code']} — {row['name']}?"):
            return False
        self.db.x("DELETE FROM items WHERE id=?", (row["id"],))
        self.refresh_items()
        self.refresh_suppliers()
        return True

    def adjust_stock(self) -> bool:
        row = self.tbl_items.selected_row()
        if not row:
            info_box(self, "Chưa chọn vật tư", "Hãy chọn vật tư cần kiểm kê.")
            return False
        cur = float(row["stock_qty"] or 0)
        v, ok = QInputDialog.getDouble(
            self, "Kiểm kê tồn kho",
            f"{row['code']} — {row['name']}\nTồn trên phần mềm: {cur:g} {row['unit']}\n"
            f"Đang giữ cho đơn hàng: {float(row['reserved_qty'] or 0):g}\n\nSố lượng THỰC TẾ đếm được:",
            cur, 0, 1e9, 2)
        if not ok:
            return False
        self.db.update("items", row["id"], stock_qty=float(v))
        if v > cur:
            try:
                from ..purchasing.service import _allocate_item
                _allocate_item(self.db, row["id"])
            except Exception:  # noqa: BLE001
                pass
        elif float(row["reserved_qty"] or 0) > v:
            QMessageBox.warning(self, "Lưu ý", "Tồn thực tế nhỏ hơn số đang giữ cho đơn hàng. "
                                              "Kiểm tra lại nhu cầu vật tư các đơn liên quan.")
        self.refresh()
        return True

    # ================================================================ NCC
    SUP_FIELDS = [("name", "Tên nhà cung cấp", "text", {"required": True}), ("contact", "Người liên hệ", "text"),
                  ("phone", "Điện thoại", "text"), ("email", "Email", "text"), ("address", "Địa chỉ", "text")]

    def _build_suppliers(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        bar = QHBoxLayout()
        bar.addWidget(make_button("Thêm nhà cung cấp", self.add_supplier, style=BLUE))
        bar.addWidget(make_button("Sửa", self.edit_supplier))
        bar.addWidget(make_button("Xóa", self.delete_supplier))
        bar.addStretch(1)
        lay.addLayout(bar)
        self.tbl_sup = ColorTable([("name", "Tên nhà cung cấp"), ("contact", "Người liên hệ"), ("phone", "Điện thoại"),
                                  ("email", "Email"), ("address", "Địa chỉ"), ("n_items", "Số mã hàng"),
                                  ("n_po", "Số PO")])
        self.tbl_sup.doubleClicked.connect(lambda *_: self.edit_supplier())
        lay.addWidget(self.tbl_sup, 1)
        return w

    def refresh_suppliers(self) -> None:
        self.tbl_sup.set_rows(dict(r) for r in self.db.q(
            """SELECT s.*, (SELECT COUNT(*) FROM items WHERE supplier_id=s.id) n_items,
                      (SELECT COUNT(*) FROM purchase_orders WHERE supplier_id=s.id) n_po
               FROM suppliers s ORDER BY s.name"""))

    def _sup_validator(self, old: Optional[dict]):
        def v(vals: dict) -> Optional[str]:
            r = self.db.q1("SELECT id FROM suppliers WHERE lower(name)=lower(?)", (vals["name"],))
            if r and (not old or r["id"] != old["id"]):
                return f"Đã có nhà cung cấp «{vals['name']}»."
            return None
        return v

    def add_supplier(self, values: Optional[dict] = None) -> Optional[int]:
        vals = values or ask_record(self, "Thêm nhà cung cấp", self.SUP_FIELDS, None, self._sup_validator(None))
        if not vals:
            return None
        sid = self.db.insert("suppliers", **vals)
        self.refresh_suppliers()
        return sid

    def edit_supplier(self, values: Optional[dict] = None) -> bool:
        row = self.tbl_sup.selected_row()
        if not row:
            info_box(self, "Chưa chọn", "Hãy chọn một nhà cung cấp.")
            return False
        vals = values or ask_record(self, "Sửa nhà cung cấp", self.SUP_FIELDS, row, self._sup_validator(row))
        if not vals:
            return False
        self.db.update("suppliers", row["id"], **vals)
        self.refresh()
        return True

    def delete_supplier(self) -> bool:
        row = self.tbl_sup.selected_row()
        if not row:
            info_box(self, "Chưa chọn", "Hãy chọn một nhà cung cấp.")
            return False
        if row["n_items"] or row["n_po"]:
            QMessageBox.warning(self, "Không thể xóa", "Nhà cung cấp đã có vật tư hoặc đơn mua hàng.")
            return False
        if not confirm(self, "Xóa nhà cung cấp", f"Xóa «{row['name']}»?"):
            return False
        self.db.x("DELETE FROM suppliers WHERE id=?", (row["id"],))
        self.refresh_suppliers()
        return True

    # ================================================================ chung
    def refresh(self) -> None:
        self.refresh_shortages()
        self.refresh_pos()
        self.refresh_items()
        self.refresh_suppliers()
