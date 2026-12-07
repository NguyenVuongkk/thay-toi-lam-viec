"""Hộp thoại đơn hàng: tạo đơn mới, chọn file bảng mạch, cửa sổ chi tiết đơn (6 tab theo quy trình)."""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any, Callable, Optional

from PySide6.QtCore import QDate, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDateEdit, QDialog, QDialogButtonBox,
                               QDoubleSpinBox, QFileDialog, QFormLayout, QFrame, QGridLayout, QGroupBox,
                               QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QPlainTextEdit, QProgressBar, QPushButton, QScrollArea, QSpinBox, QSplitter,
                               QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget)

from .. import orders as O
from .. import workflow as W
from ..db import Database
from ..models import JIG_TYPES, ORDER_STATUSES, FILE_KINDS, BoardData, JigDesign
from .common import DataTable, busy, error_box, fmt_dt, fmt_minutes, money
from .order_widgets import BoardView, ImageViewer, JigParamSketch, StepBar, TaskRunner, hint, kpi, make_table
from .style import set_kind

TAB_INFO, TAB_BOARD, TAB_DESIGN, TAB_QUOTE, TAB_RELEASE, TAB_DELIVERY = range(6)
EDITABLE_BOARD = ("quoting", "design_review")
DIMS_SOURCE = {"library": "Thư viện", "estimated": "Ước lượng", "manual": "Nhập tay", "unknown": "Chưa rõ",
               "builtin": "Thư viện", "learned": "Đã học", "cad": "File CAD",
               "photo": "Đo trên ảnh", "tentative": "Tạm (chưa chắc)", "": ""}
MAKE_NAMES = {"cnc": "Gia công CNC", "lathe": "Tiện", "purchase": "Mua sẵn"}
PHOTO_EXT = (".jpg", ".jpeg", ".png", ".bmp")


def _f(v: Any, nd: int = 1) -> str:
    if v is None or v == "":
        return ""
    try:
        return f"{float(v):.{nd}f}"
    except (TypeError, ValueError):
        return str(v)


def _open(path: Any, parent=None) -> None:
    """Mở file/thư mục bằng ứng dụng mặc định; báo lỗi nếu không mở được."""
    from ..documents.pdf import open_file
    if not path or not Path(str(path)).exists():
        error_box(parent, "Không mở được", f"Không tìm thấy: {path}")
        return
    if not open_file(path):
        error_box(parent, "Không mở được", f"Hệ điều hành không mở được tệp/thư mục:\n{path}")


def _btn(text: str, kind: str = "", tip: str = "") -> QPushButton:
    b = QPushButton(text)
    if kind:
        set_kind(b, kind)
    if tip:
        b.setToolTip(tip)
    return b


def _set_table(tw: QTableWidget, headers: list[str]) -> None:
    tw.setColumnCount(len(headers))
    tw.setHorizontalHeaderLabels(headers)
    tw.verticalHeader().setVisible(False)
    tw.setAlternatingRowColors(True)
    tw.setSelectionBehavior(QAbstractItemView.SelectRows)


class DateOpt(QWidget):
    """Ô ngày + ô chọn 'không có'. value() -> 'YYYY-MM-DD' hoặc None."""

    def __init__(self, none_text: str = "Không yêu cầu", parent=None):
        super().__init__(parent)
        h = QHBoxLayout(self)
        h.setContentsMargins(0, 0, 0, 0)
        self.de = QDateEdit()
        self.de.setCalendarPopup(True)
        self.de.setDisplayFormat("dd/MM/yyyy")
        self.de.setDate(QDate.currentDate().addDays(14))
        self.de.setMinimumWidth(130)
        self.none = QCheckBox(none_text)
        self.none.toggled.connect(lambda on: self.de.setEnabled(not on))
        h.addWidget(self.de)
        h.addWidget(self.none)
        h.addStretch(1)

    def set_value(self, v: Any) -> None:
        if v:
            d = QDate.fromString(str(v)[:10], "yyyy-MM-dd")
            if d.isValid():
                self.de.setDate(d)
                self.none.setChecked(False)
                return
        self.none.setChecked(True)

    def value(self) -> Optional[str]:
        return None if self.none.isChecked() else self.de.date().toString("yyyy-MM-dd")


def _money_spin(maxv: float = 1e11) -> QDoubleSpinBox:
    s = QDoubleSpinBox()
    s.setDecimals(0)
    s.setRange(0, maxv)
    s.setSingleStep(10000)
    s.setGroupSeparatorShown(True)
    s.setSuffix(" đ")
    s.setMinimumWidth(150)
    return s


# =====================================================================================
# Tạo đơn mới
# =====================================================================================
class NewOrderDialog(QDialog):
    """Bước 1: thông tin đơn hàng. Sau khi bấm Tạo: self.order_id, self.thickness."""

    def __init__(self, db: Database, parent=None):
        super().__init__(parent)
        self.db = db
        self.order_id: Optional[int] = None
        self.setWindowTitle("Đơn hàng mới — Bước 1/2: Thông tin đơn")
        self.setMinimumWidth(620)
        v = QVBoxLayout(self)
        v.addWidget(hint("Nhập thông tin khách đặt. Sau khi bấm <b>Tạo đơn</b>, phần mềm sẽ hỏi ngay các file "
                         "bảng mạch (Gerber, Pick&amp;Place, BOM) để phân tích."))
        f = QFormLayout()
        f.setLabelAlignment(Qt.AlignRight)
        self.customer = QComboBox()
        self.customer.setEditable(True)
        self.customers = {r["name"]: dict(r) for r in db.q("SELECT * FROM customers ORDER BY name")}
        self.customer.addItems(list(self.customers))
        self.customer.setCurrentIndex(-1)
        self.customer.lineEdit().setPlaceholderText("Chọn khách cũ hoặc gõ tên khách mới")
        self.customer.currentTextChanged.connect(self._customer_changed)
        f.addRow("Khách hàng *", self.customer)
        self.jig = QComboBox()
        for k, n in JIG_TYPES.items():
            self.jig.addItem(n, k)
        f.addRow("Loại jig *", self.jig)
        self.qty = QSpinBox()
        self.qty.setRange(1, 10000)
        self.qty.setSuffix(" bộ")
        f.addRow("Số lượng *", self.qty)
        self.board = QLineEdit()
        self.board.setPlaceholderText("Để trống: lấy theo tên file Gerber")
        f.addRow("Tên bảng mạch", self.board)
        self.req = DateOpt("Khách không yêu cầu ngày")
        f.addRow("Ngày khách yêu cầu", self.req)
        self.thick = QDoubleSpinBox()
        self.thick.setRange(0.2, 6.0)
        self.thick.setSingleStep(0.1)
        self.thick.setValue(1.6)
        self.thick.setSuffix(" mm")
        f.addRow("Độ dày PCB", self.thick)
        self.notes = QPlainTextEdit()
        self.notes.setFixedHeight(60)
        self.notes.setPlaceholderText("Yêu cầu đặc biệt của khách (vật liệu, máy hàn sóng, chiều chạy băng tải...)")
        f.addRow("Ghi chú", self.notes)
        v.addLayout(f)

        self.contact_box = QGroupBox("Thông tin liên hệ (khách mới)")
        cf = QFormLayout(self.contact_box)
        self.c_contact = QLineEdit()
        self.c_phone = QLineEdit()
        self.c_email = QLineEdit()
        self.c_address = QLineEdit()
        self.c_tax = QLineEdit()
        self.c_km = QDoubleSpinBox()
        self.c_km.setRange(0, 5000)
        self.c_km.setDecimals(1)
        self.c_km.setSuffix(" km")
        self.c_km.setToolTip("Khoảng cách từ xưởng tới khách — dùng tính phí giao hàng khi báo giá")
        cf.addRow("Người liên hệ", self.c_contact)
        cf.addRow("Điện thoại", self.c_phone)
        cf.addRow("Email", self.c_email)
        cf.addRow("Địa chỉ", self.c_address)
        cf.addRow("Mã số thuế", self.c_tax)
        cf.addRow("Khoảng cách giao hàng", self.c_km)
        v.addWidget(self.contact_box)

        bb = QDialogButtonBox()
        self.ok = bb.addButton("Tạo đơn → Bước 2: nạp file", QDialogButtonBox.AcceptRole)
        set_kind(self.ok, "primary")
        bb.addButton("Hủy", QDialogButtonBox.RejectRole)
        bb.accepted.connect(self.create)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)
        self._customer_changed("")

    def _customer_changed(self, name: str) -> None:
        c = self.customers.get(name.strip())
        self.contact_box.setTitle("Thông tin liên hệ (khách cũ — sửa nếu thay đổi)" if c
                                  else "Thông tin liên hệ (khách mới)")
        for w, k in ((self.c_contact, "contact"), (self.c_phone, "phone"), (self.c_email, "email"),
                     (self.c_address, "address"), (self.c_tax, "tax_code")):
            w.setText((c or {}).get(k) or "")
        self.c_km.setValue(float((c or {}).get("distance_km") or 0))

    @property
    def thickness(self) -> float:
        return self.thick.value()

    def values(self) -> dict:
        return dict(customer_name=self.customer.currentText().strip(), jig_type=self.jig.currentData(),
                    quantity=self.qty.value(), board_name=self.board.text().strip(),
                    requested_date=self.req.value(), notes=self.notes.toPlainText().strip(),
                    contact=self.c_contact.text().strip(), phone=self.c_phone.text().strip(),
                    email=self.c_email.text().strip(), address=self.c_address.text().strip(),
                    tax_code=self.c_tax.text().strip(), distance_km=self.c_km.value())

    def create(self) -> None:
        vals = self.values()
        if not vals["customer_name"]:
            error_box(self, "Thiếu thông tin", "Hãy nhập tên khách hàng.")
            return
        try:
            self.order_id = O.create_order(self.db, **vals)
        except Exception as e:  # noqa: BLE001
            error_box(self, "Không tạo được đơn", e)
            return
        self.accept()


class BoardFilesDialog(QDialog):
    """Chọn file bảng mạch: Gerber (zip / nhiều file / thư mục), Pick&Place, BOM, ảnh."""

    GROUPS = [
        ("gerber", "1. Gerber + file khoan  hoặc  ODB++ / IPC-2581  (BẮT BUỘC)",
         "File .zip của khách, hoặc chọn nhiều file / cả thư mục. Cần có lớp viền bảng mạch (Edge_Cuts / GKO / GM1), "
         "lớp kem hàn hoặc lớp đồng, và file khoan (.drl / .txt). Panel (%SR%) được tự trải ra. "
         "Nếu khách gửi ODB++ (.tgz hoặc thư mục) hoặc IPC-2581 (.xml / .cvg) thì chỉ cần file đó — "
         "đã có sẵn vị trí, kích thước linh kiện."),
        ("pnp", "2. Pick & Place / Centroid  (rất nên có)",
         "File tọa độ linh kiện (.csv / .pos / .txt) — để biết vị trí và góc xoay linh kiện."),
        ("bom", "3. BOM  (rất nên có)",
         "Danh sách linh kiện (.csv / .xlsx) — để biết mã linh kiện, suy ra chiều cao."),
        ("photo", "4. Ảnh bảng mạch  (tùy chọn)", "Ảnh chụp bảng mạch thật (.jpg / .png) để đối chiếu."),
    ]

    def __init__(self, parent=None, thickness: float = 1.6, title: str = "Nạp file bảng mạch"):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumSize(760, 640)
        self.lists: dict[str, QListWidget] = {}
        v = QVBoxLayout(self)
        v.addWidget(hint("<b>Bắt buộc:</b> Gerber (gồm lớp viền + lớp kem/đồng) và file khoan. "
                         "<b>Rất nên có:</b> Pick&amp;Place + BOM để biết vị trí và chiều cao linh kiện.<br>"
                         "Nếu khách gửi 1 file .zip chứa tất cả, chỉ cần chọn file .zip đó ở mục 1. "
                         "Khi nạp lại, hãy chọn <b>đầy đủ</b> các file (phần mềm phân tích lại từ đầu)."))
        for key, title_, desc in self.GROUPS:
            g = QGroupBox(title_)
            gl = QVBoxLayout(g)
            d = QLabel(desc)
            d.setWordWrap(True)
            d.setStyleSheet("font-weight:400;color:#4b5563;")
            gl.addWidget(d)
            row = QHBoxLayout()
            lst = QListWidget()
            lst.setFixedHeight(54 if key != "gerber" else 70)
            lst.setSelectionMode(QAbstractItemView.ExtendedSelection)
            self.lists[key] = lst
            row.addWidget(lst, 1)
            col = QVBoxLayout()
            b1 = QPushButton("Chọn file...")
            b1.clicked.connect(lambda _=False, k=key: self._pick_files(k))
            col.addWidget(b1)
            if key == "gerber":
                b2 = QPushButton("Chọn thư mục...")
                b2.clicked.connect(lambda _=False, k=key: self._pick_dir(k))
                col.addWidget(b2)
            b3 = QPushButton("Bỏ chọn")
            b3.clicked.connect(lambda _=False, k=key: self._remove(k))
            col.addWidget(b3)
            col.addStretch(1)
            row.addLayout(col)
            gl.addLayout(row)
            v.addWidget(g)
        h = QHBoxLayout()
        h.addWidget(QLabel("Độ dày PCB:"))
        self.thick = QDoubleSpinBox()
        self.thick.setRange(0.2, 6.0)
        self.thick.setSingleStep(0.1)
        self.thick.setValue(thickness or 1.6)
        self.thick.setSuffix(" mm")
        h.addWidget(self.thick)
        h.addStretch(1)
        v.addLayout(h)
        bb = QDialogButtonBox()
        self.ok = bb.addButton("Nạp && phân tích", QDialogButtonBox.AcceptRole)
        set_kind(self.ok, "primary")
        bb.addButton("Bỏ qua, nạp sau", QDialogButtonBox.RejectRole)
        bb.accepted.connect(self._accept)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)

    _FILTERS = {
        "gerber": "Gerber / Zip / Khoan (*.zip *.gbr *.ger *.gtl *.gbl *.gto *.gbo *.gts *.gbs *.gtp *.gbp *.gko *.gm1 "
                  "*.gml *.drl *.txt *.xln *.exc *.nc *.art *.pho *.cmp *.sol);;"
                  "ODB++ / IPC-2581 (*.tgz *.tar.gz *.tar *.zip *.xml *.cvg);;Tất cả (*.*)",
        "pnp": "Pick & Place (*.csv *.pos *.txt *.xlsx *.mnt *.mnb);;Tất cả (*.*)",
        "bom": "BOM (*.csv *.xlsx *.xls *.txt);;Tất cả (*.*)",
        "photo": "Ảnh (*.jpg *.jpeg *.png *.bmp);;Tất cả (*.*)",
    }

    def add_paths(self, key: str, paths: list[str]) -> None:
        lst = self.lists[key]
        have = {lst.item(i).data(Qt.UserRole) for i in range(lst.count())}
        for p in paths:
            if p and p not in have:
                it = QListWidgetItem(("📁 " if Path(p).is_dir() else "") + Path(p).name)
                it.setToolTip(p)
                it.setData(Qt.UserRole, p)
                lst.addItem(it)

    def _pick_files(self, key: str) -> None:
        files, _ = QFileDialog.getOpenFileNames(self, "Chọn file", "", self._FILTERS[key])
        self.add_paths(key, files)

    def _pick_dir(self, key: str) -> None:
        d = QFileDialog.getExistingDirectory(self, "Chọn thư mục chứa file Gerber")
        if d:
            self.add_paths(key, [d])

    def _remove(self, key: str) -> None:
        lst = self.lists[key]
        for it in lst.selectedItems() or ([lst.item(lst.count() - 1)] if lst.count() else []):
            lst.takeItem(lst.row(it))

    def paths(self, key: Optional[str] = None) -> list[str]:
        keys = [key] if key else list(self.lists)
        return [self.lists[k].item(i).data(Qt.UserRole) for k in keys for i in range(self.lists[k].count())]

    def thickness(self) -> float:
        return self.thick.value()

    def _accept(self) -> None:
        if not self.paths():
            error_box(self, "Chưa chọn file", "Hãy chọn ít nhất file Gerber (.zip hoặc các file lớp + file khoan).")
            return
        if not self.paths("gerber") and self.paths("pnp") + self.paths("bom"):
            error_box(self, "Thiếu Gerber", "Phân tích bảng mạch cần file Gerber + file khoan. "
                                             "Hãy chọn ở mục 1 (có thể chọn lại cả file .zip của khách).")
            return
        self.accept()


def expand_paths(paths: list[str]) -> list[str]:
    """Thư mục -> các file bên trong (bỏ file ẩn), để mọi file đều được lưu vào đơn hàng."""
    out: list[str] = []
    for p in paths:
        pp = Path(p)
        if pp.is_dir():
            out += [str(q) for q in sorted(pp.rglob("*")) if q.is_file()
                    and not any(part.startswith(".") or part == "__MACOSX" for part in q.relative_to(pp).parts)]
        elif pp.is_file():
            out.append(str(pp))
    return out


def start_new_order(parent: QWidget, db: Database, opener: Callable[..., Any]) -> Optional[int]:
    """Luồng tạo đơn: thông tin -> chọn file -> mở cửa sổ đơn ở tab Bảng mạch (tự phân tích)."""
    dlg = NewOrderDialog(db, parent)
    if dlg.exec() != QDialog.Accepted or not dlg.order_id:
        return None
    oid = dlg.order_id
    code = O.get_order(db, oid)["code"]
    fd = BoardFilesDialog(parent, dlg.thickness, f"Đơn {code} — Bước 2/2: Nạp file bảng mạch")
    paths, thick = None, dlg.thickness
    if fd.exec() == QDialog.Accepted:
        paths, thick = fd.paths(), fd.thickness()
    opener(oid, tab=TAB_BOARD, import_paths=paths, thickness=thick)
    return oid


# =====================================================================================
# Xác nhận kích thước linh kiện
# =====================================================================================
class ComponentDimsDialog(QDialog):
    """Nhập L/W/H/THT theo package -> set_component_dims (thư viện tự học).

    Bên phải có hình bảng mạch: chọn dòng -> linh kiện cùng package sáng lên trên hình;
    nhấp vào linh kiện trên hình -> dòng package tương ứng sáng lên trong bảng."""

    COLS = ["Package", "SL", "Ví dụ", "Dài L (mm)", "Rộng W (mm)", "Cao H (mm)", "Cắm (THT)", "Chưa chắc",
            "Nguồn hiện tại", "Mã linh kiện (MPN)"]
    C_THT, C_UNSURE, C_SRC, C_MPN = 6, 7, 8, 9

    def __init__(self, db: Database, order_id: Optional[int], board: BoardData, only: Optional[list[str]] = None, parent=None):
        super().__init__(parent)
        self.db, self.order_id, self.board = db, order_id, board
        self.only = only
        self.updated = 0
        self.rows: list[dict] = []
        self._focus_ref: Optional[str] = None
        self.setWindowTitle("Xác nhận kích thước linh kiện")
        self.resize(1500, 760)
        v = QVBoxLayout(self)
        v.addWidget(hint(
            "Nhập kích thước <b>thân</b> linh kiện cho từng loại package (đã điền sẵn giá trị ước lượng). "
            "L = dài theo trục X khi góc 0°, W = rộng, H = cao tính từ mặt bảng mạch. "
            "Tích <b>Cắm (THT)</b> nếu là linh kiện chân cắm xuyên lỗ.<br>"
            "<b>Tìm linh kiện:</b> chọn một dòng → linh kiện đó sáng <span style='background:#facc15'>&nbsp;vàng"
            "&nbsp;</span> trên hình; nhấp vào linh kiện trên hình → dòng tương ứng sáng lên. Lăn chuột để phóng to.<br>"
            "<b>Không chắc chiều cao?</b> Tích <b>Chưa chắc</b>: phần mềm nhớ giá trị làm gợi ý nhưng lần sau "
            "<u>vẫn hỏi lại</u>, và khi thiết kế tự khoét hốc sâu thêm cho an toàn. Chỉ bỏ tích khi đã đo "
            "thực tế hoặc tra datasheet.<br>"
            "<b>Lỡ học sai?</b> Mở lại hộp này (tích “Hiện tất cả package”) hoặc trang <b>Thư viện linh kiện</b>, "
            "sửa số rồi lưu — giá trị mới ghi đè giá trị cũ cho mọi đơn sau."))
        top = QHBoxLayout()
        self.show_all = QCheckBox("Hiện tất cả package (kể cả đã có kích thước tin cậy)")
        self.show_all.toggled.connect(self._fill)
        top.addWidget(self.show_all)
        top.addSpacing(16)
        self.auto_zoom = QCheckBox("Tự phóng tới linh kiện khi chọn dòng")
        self.auto_zoom.setChecked(True)
        top.addWidget(self.auto_zoom)
        top.addStretch(1)
        v.addLayout(top)

        split = QSplitter(Qt.Horizontal)
        self.table = QTableWidget()
        _set_table(self.table, self.COLS)
        self.table.setAlternatingRowColors(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setStyleSheet("QTableWidget::item:selected{background:#facc15;color:#111827;}")
        self.table.currentCellChanged.connect(lambda r, *_: self._row_selected(r))
        split.addWidget(self.table)
        right = QWidget()
        rv = QVBoxLayout(right)
        rv.setContentsMargins(0, 0, 0, 0)
        self.board_view = BoardView()
        self.board_view.component_clicked.connect(self._component_clicked)
        rv.addWidget(self.board_view, 1)
        self.sel_info = QLabel("Chọn một dòng hoặc nhấp vào linh kiện trên hình.")
        self.sel_info.setWordWrap(True)
        self.sel_info.setStyleSheet("padding:4px;color:#374151;")
        rv.addWidget(self.sel_info)
        split.addWidget(right)
        split.setSizes([860, 600])
        v.addWidget(split, 1)

        bb = QDialogButtonBox()
        ok = bb.addButton("Lưu && học vào thư viện", QDialogButtonBox.AcceptRole)
        set_kind(ok, "primary")
        bb.addButton("Đóng", QDialogButtonBox.RejectRole)
        bb.accepted.connect(self.save)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)
        need_comps = W.components_to_confirm(board)
        self.need = {c.package for c in need_comps}
        self.board_view.set_board(board, {c.ref for c in need_comps})
        if not only and not self.need:
            self.show_all.blockSignals(True)
            self.show_all.setChecked(True)
            self.show_all.blockSignals(False)
        self._fill()

    def _groups(self) -> dict[str, list]:
        g: dict[str, list] = {}
        for c in self.board.components:
            g.setdefault(c.package, []).append(c)
        return g

    def _fill(self) -> None:
        groups = self._groups()
        if self.only:
            keys = [k for k in self.only if k in groups]
        elif self.show_all.isChecked():
            keys = sorted(groups, key=lambda k: (k not in self.need, k))
        else:
            keys = sorted(k for k in groups if k in self.need)
        self.table.blockSignals(True)
        self.table.setRowCount(len(keys))
        self.rows = []
        for i, k in enumerate(keys):
            cs = groups[k]
            c0 = next((c for c in cs if c.has_dims()), cs[0])
            refs = ", ".join(c.ref for c in cs[:4]) + ("…" if len(cs) > 4 else "")
            need = k in self.need
            bg = QColor("#fef3c7") if need else QColor("white")
            for col, txt in ((0, k or "(không tên)"), (1, str(len(cs))), (2, refs),
                             (self.C_SRC, DIMS_SOURCE.get(c0.dims_source, c0.dims_source) +
                              (f" ({(c0.dims_confidence or 0) * 100:.0f}%)" if c0.dims_source else "")),
                             (self.C_MPN, c0.part_number or "")):
                it = QTableWidgetItem(txt)
                if col != self.C_MPN:
                    it.setFlags(it.flags() & ~Qt.ItemIsEditable)
                it.setBackground(bg)
                if col == 2:
                    it.setToolTip(", ".join(c.ref for c in cs))
                self.table.setItem(i, col, it)
            spins = []
            for col, val, dflt in ((3, c0.length, 2.0), (4, c0.width, 2.0), (5, c0.height, 1.0)):
                s = QDoubleSpinBox()
                s.setRange(0, 500)
                s.setDecimals(2)
                s.setSingleStep(0.1)
                s.setValue(float(val) if val else dflt)
                s.setProperty("row", i)
                s.installEventFilter(self)
                self.table.setCellWidget(i, col, s)
                spins.append(s)
            cb = self._cell_check(i, self.C_THT, bool(c0.is_tht))
            # mặc định "Chưa chắc" nếu giá trị đang là ước lượng / tạm
            unsure = self._cell_check(i, self.C_UNSURE, c0.dims_source in ("estimated", "tentative", "unknown", ""),
                                      "Tích nếu chưa đo/tra datasheet: thư viện nhớ làm gợi ý nhưng lần sau vẫn hỏi "
                                      "lại; hốc tránh được khoét sâu thêm cho an toàn")
            self.rows.append({"package": k, "spins": spins, "tht": cb, "unsure": unsure, "need": need,
                              "refs": [c.ref for c in cs],
                              "init": (spins[0].value(), spins[1].value(), spins[2].value(), cb.isChecked(),
                                       unsure.isChecked())})
        self.table.blockSignals(False)
        self.table.resizeColumnsToContents()
        for col in (3, 4, 5):
            self.table.setColumnWidth(col, 100)
        self.table.setColumnWidth(2, min(self.table.columnWidth(2), 170))
        self.table.horizontalHeader().setStretchLastSection(True)
        self.board_view.set_highlight(set())

    def _cell_check(self, row: int, col: int, checked: bool, tip: str = "") -> QCheckBox:
        cb = QCheckBox()
        cb.setChecked(checked)
        cb.setToolTip(tip)
        cb.setProperty("row", row)
        cb.installEventFilter(self)
        cw = QWidget()
        hl = QHBoxLayout(cw)
        hl.setContentsMargins(8, 0, 0, 0)
        hl.addWidget(cb)
        self.table.setCellWidget(row, col, cw)
        return cb

    def eventFilter(self, obj, ev) -> bool:  # noqa: N802 - Qt API
        # bấm vào ô nhập số / ô tích cũng coi như chọn dòng đó
        if ev.type() == ev.Type.FocusIn and obj.property("row") is not None:
            r = int(obj.property("row"))
            if r != self.table.currentRow():
                self.table.setCurrentCell(r, 0)
        return super().eventFilter(obj, ev)

    # ------------------------------------------------------------ liên kết bảng <-> hình
    def _row_selected(self, row: int) -> None:
        if not (0 <= row < len(self.rows)):
            return
        r = self.rows[row]
        focus, self._focus_ref = self._focus_ref, None
        self.board_view.set_highlight(r["refs"], focus)
        if focus is None and self.auto_zoom.isChecked():
            self.board_view.zoom_to(r["refs"])
        self._show_info(r["package"], r["refs"], focus)

    def _show_info(self, pkg: str, refs: list[str], focus: Optional[str]) -> None:
        txt = f"<b>Package:</b> {pkg or '(không tên)'} — {len(refs)} linh kiện"
        c = next((c for c in self.board.components if c.ref == focus), None) if focus else None
        if c is not None:
            txt += (f"<br><b>Đang chỉ:</b> {c.ref} · X={c.x:.2f} Y={c.y:.2f} · góc {c.rotation:g}° · "
                    f"mặt {'trên' if c.side == 'top' else 'dưới'}" + (f" · {c.value}" if c.value else ""))
        self.sel_info.setText(txt)

    def _component_clicked(self, ref: str) -> None:
        c = next((c for c in self.board.components if c.ref == ref), None)
        if c is None:
            return
        idx = self.select_package(c.package, ref)
        if idx < 0:
            self.board_view.set_highlight([ref], ref)
            self.sel_info.setText(f"<b>{ref}</b> (package {c.package or '?'}) không nằm trong danh sách đang "
                                  "sửa của hộp thoại này.")

    def select_package(self, package: str, focus_ref: Optional[str] = None) -> int:
        """Chọn dòng của package; tự bật “Hiện tất cả” nếu dòng đang bị ẩn. Trả chỉ số dòng (-1 nếu không có)."""
        idx = next((i for i, r in enumerate(self.rows) if r["package"] == package), -1)
        if idx < 0 and not self.only and not self.show_all.isChecked():
            self.show_all.setChecked(True)  # -> _fill
            idx = next((i for i, r in enumerate(self.rows) if r["package"] == package), -1)
        if idx < 0:
            return -1
        self._focus_ref = focus_ref
        if self.table.currentRow() == idx:
            self._row_selected(idx)
        else:
            self.table.setCurrentCell(idx, 0)
        self._focus_ref = None
        self.table.scrollToItem(self.table.item(idx, 0), QAbstractItemView.PositionAtCenter)
        return idx

    def save(self) -> None:
        from ..library.components import normalize_package
        try:
            todo = []
            for i, r in enumerate(self.rows):
                L, Wd, H = (s.value() for s in r["spins"])
                tht = r["tht"].isChecked()
                unsure = r["unsure"].isChecked()
                changed = (L, Wd, H, tht, unsure) != r["init"]
                if not (r["need"] or changed or self.only):
                    continue
                if min(L, Wd, H) <= 0:
                    raise ValueError(f"Package {r['package']}: kích thước phải > 0")
                pn = (self.table.item(i, self.C_MPN).text() if self.table.item(i, self.C_MPN) else "").strip()
                todo.append((r["package"], L, Wd, H, tht, unsure, pn))
            # Nhiều tên (VD R_0805 / C_0805) cùng 1 mục thư viện: thư viện lưu bao LỚN NHẤT (an toàn cho hốc
            # tránh) và "chưa chắc" nếu có một tên chưa chắc; bảng mạch đơn này vẫn dùng đúng số từng dòng.
            env: dict[str, list] = {}
            for pkg, L, Wd, H, tht, unsure, _ in todo:
                k = normalize_package(pkg) or pkg
                e = env.setdefault(k, [L, Wd, H, unsure])
                e[0], e[1], e[2], e[3] = max(e[0], L), max(e[1], Wd), max(e[2], H), e[3] or unsure
            n = 0
            for pkg, L, Wd, H, tht, unsure, pn in todo:
                e = env[normalize_package(pkg) or pkg]
                kw = dict(is_tht=tht, part_number=pn, sure=not (unsure or e[3]), lib_dims=(e[0], e[1], e[2]))
                if self.order_id is None:      # không gắn đơn hàng (phần mềm pallet hàn sóng riêng)
                    n += W.apply_component_dims(self.db, self.board, pkg, L, Wd, H, **kw)
                else:
                    n += W.set_component_dims(self.db, self.order_id, pkg, L, Wd, H, **kw)
            self.updated = n
        except Exception as e:  # noqa: BLE001
            error_box(self, "Không lưu được kích thước", e)
            return
        self.accept()


class DeliverDialog(QDialog):
    def __init__(self, remaining: int, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Giao hàng & in phiếu")
        f = QFormLayout(self)
        self.qty = QSpinBox()
        self.qty.setRange(1, 100000)
        self.qty.setValue(max(1, remaining))
        self.qty.setSuffix(" bộ")
        self.receiver = QLineEdit()
        self.receiver.setPlaceholderText("Tên người nhận bên khách")
        self.note = QLineEdit()
        f.addRow(hint(f"Còn phải giao: <b>{remaining}</b> bộ. Phần mềm tạo phiếu giao hàng PDF và mở để in."))
        f.addRow("Số lượng giao", self.qty)
        f.addRow("Người nhận", self.receiver)
        f.addRow("Ghi chú", self.note)
        bb = QDialogButtonBox()
        ok = bb.addButton("Giao hàng && in phiếu", QDialogButtonBox.AcceptRole)
        set_kind(ok, "primary")
        bb.addButton("Hủy", QDialogButtonBox.RejectRole)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        f.addRow(bb)


# =====================================================================================
# Cửa sổ chi tiết đơn hàng
# =====================================================================================
class OrderDialog(QDialog, TaskRunner):
    """Cửa sổ làm việc với 1 đơn hàng theo đúng thứ tự quy trình (không modal)."""

    changed = Signal(int)

    # (key, ký hiệu trên hình, tên, giải thích ngắn, min, max, bước)
    PARAM_GROUPS = [
        ("Kích thước tấm jig", [
            ("thickness", "A", "Chiều dày tấm jig",
             "Độ dày tấm phôi. Để «Tự động» thì phần mềm tự chọn theo linh kiện cao nhất.", 0, 100, 0.5),
            ("margin_x", "B", "Lề từ mép bảng mạch ra mép jig — theo X",
             "Theo chiều dài bảng mạch. Pallet hàn sóng: đủ chỗ tay cầm / chắn sóng.", 0, 200, 1),
            ("margin_y", "C", "Lề từ mép bảng mạch ra mép jig — theo Y",
             "Theo chiều rộng bảng mạch. Pallet: đủ phần mép tì lên ray băng tải.", 0, 200, 1),
            ("stock_allowance", "H", "Phôi thô lớn hơn chi tiết (mỗi cạnh)",
             "Dư để kẹp trên máy CNC và phay biên. Ảnh hưởng giá phôi. Thường 3–5.", 0, 30, 0.5),
        ]),
        ("Hốc đặt bảng mạch", [
            ("board_clearance", "D", "Khe hở bảng mạch trong hốc (mỗi bên)",
             "Nhỏ quá khó đặt bảng, lớn quá bảng bị xê dịch. Thường 0.1–0.2.", 0, 3, 0.05),
        ]),
        ("Hốc tránh linh kiện", [
            ("comp_clearance_xy", "E", "Khe hở quanh thân linh kiện (mỗi bên)",
             "Hốc rộng hơn thân linh kiện bấy nhiêu mỗi phía. Thường 0.5–1.", 0, 5, 0.05),
            ("comp_clearance_z", "F", "Hốc sâu hơn chiều cao linh kiện",
             "Để linh kiện không chạm đáy hốc. Thường 0.3–1.", 0, 5, 0.1),
            ("comp_unsure_extra_z", "F+", "Sâu thêm khi chiều cao chưa chắc",
             "Cộng thêm vào F cho linh kiện có chiều cao ước lượng / đánh dấu «Chưa chắc».", 0, 10, 0.5),
            ("min_floor", "G", "Đáy hốc còn lại tối thiểu",
             "Mỏng hơn mức này thì khoét thủng và có cảnh báo. Thường 1.5–2.", 0, 10, 0.1),
        ]),
    ]
    PARAM_FIELDS = [(k, n, lo, hi, st) for _, rows in PARAM_GROUPS for k, _l, n, _h, lo, hi, st in rows]


    def __init__(self, db: Database, order_id: int, parent=None, tab: Optional[int] = None,
                 import_paths: Optional[list[str]] = None, thickness: Optional[float] = None):
        super().__init__(parent)
        self.db = db
        self.order_id = order_id
        self.o: dict = {}
        self.board: Optional[BoardData] = None
        self.ld: Optional[tuple[dict, JigDesign]] = None
        self.estimate: Optional[dict] = None
        self.release_result: Optional[dict] = None
        self._busy = False
        self._filled_from_design: Optional[int] = None
        self._default_thick = thickness or 1.6
        self.setWindowFlags(self.windowFlags() | Qt.WindowMinMaxButtonsHint)
        self.setModal(False)
        self.resize(1400, 900)
        self._build()
        self._apply_permissions()
        self.reload()
        if tab is not None:
            self.tabs.setCurrentIndex(tab)
        if import_paths:
            QTimer.singleShot(50, lambda: self.start_import(import_paths, thickness or self._default_thick))

    # nút -> quyền cần có (không có quyền thì ẩn nút; nghiệp vụ cũng kiểm tra lại)
    PERM_BUTTONS = {
        "order.design": ("b_import", "b_dims", "b_photo", "b_align", "b_save_cust", "b_defaults", "b_design",
                         "b_step", "b_approve", "b_revise"),
        "order.quote": ("b_estimate", "b_use_sugg", "b_quote_pdf", "b_confirm"),
        "order.create": ("b_save_info",),
        "order.deliver": ("b_deliver", "b_pay"),
    }

    def _apply_permissions(self) -> None:
        from ..auth import can
        for perm, names in self.PERM_BUTTONS.items():
            if not can(self.db, perm):
                for n in names:
                    if hasattr(self, n):
                        getattr(self, n).setVisible(False)

    # ------------------------------------------------------------------ khung
    def _build(self) -> None:
        v = QVBoxLayout(self)
        v.setContentsMargins(12, 10, 12, 10)
        top = QHBoxLayout()
        self.title_lb = QLabel()
        self.title_lb.setObjectName("pageTitle")
        top.addWidget(self.title_lb)
        top.addStretch(1)
        self.sub_lb = QLabel()
        self.sub_lb.setStyleSheet("color:#4b5563;")
        top.addWidget(self.sub_lb)
        v.addLayout(top)
        self.steps = StepBar()
        v.addWidget(self.steps)
        nf = QFrame()
        nf.setObjectName("nextStep")
        nh = QHBoxLayout(nf)
        nh.setContentsMargins(10, 4, 6, 4)
        self.next_lb = QLabel()
        self.next_lb.setWordWrap(True)
        self.next_lb.setTextFormat(Qt.RichText)
        nh.addWidget(self.next_lb, 1)
        self.busy_bar = QProgressBar()
        self.busy_bar.setRange(0, 0)
        self.busy_bar.setFixedWidth(160)
        self.busy_bar.hide()
        nh.addWidget(self.busy_bar)
        self.next_btn = _btn("Đi tới bước này →", "primary")
        self.next_btn.clicked.connect(lambda: self.tabs.setCurrentIndex(self._next_tab))
        nh.addWidget(self.next_btn)
        v.addWidget(nf)
        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_info(), "1. Thông tin")
        self.tabs.addTab(self._build_board(), "2. Bảng mạch")
        self.tabs.addTab(self._build_design(), "3. Thiết kế sơ bộ")
        self.tabs.addTab(self._build_quote(), "4. Báo giá && tiến độ")
        self.tabs.addTab(self._build_release(), "5. Duyệt && sản xuất")
        self.tabs.addTab(self._build_delivery(), "6. Giao hàng && thanh toán")
        v.addWidget(self.tabs, 1)
        self._next_tab = TAB_BOARD

    # ------------------------------------------------------------------ tab Thông tin
    def _build_info(self) -> QWidget:
        w = QWidget()
        h = QHBoxLayout(w)
        g = QGroupBox("Thông tin đơn hàng")
        f = QFormLayout(g)
        f.setLabelAlignment(Qt.AlignRight)
        self.i_code = QLabel()
        self.i_customer = QLabel()
        self.i_customer.setWordWrap(True)
        self.i_status = QLabel()
        self.i_jig = QComboBox()
        for k, n in JIG_TYPES.items():
            self.i_jig.addItem(n, k)
        self.i_qty = QSpinBox()
        self.i_qty.setRange(1, 100000)
        self.i_qty.setSuffix(" bộ")
        self.i_board = QLineEdit()
        self.i_price = _money_spin()
        self.i_req = DateOpt("Không yêu cầu")
        self.i_prom = DateOpt("Chưa hứa")
        self.i_notes = QPlainTextEdit()
        self.i_notes.setFixedHeight(80)
        for lb, wd in (("Mã đơn", self.i_code), ("Khách hàng", self.i_customer), ("Trạng thái", self.i_status),
                       ("Loại jig", self.i_jig), ("Số lượng", self.i_qty), ("Tên bảng mạch", self.i_board),
                       ("Đơn giá / bộ", self.i_price), ("Ngày khách yêu cầu", self.i_req),
                       ("Ngày hứa giao", self.i_prom), ("Ghi chú", self.i_notes)):
            f.addRow(lb, wd)
        for wd in (self.i_code, self.i_customer, self.i_status):
            wd.setStyleSheet("font-weight:400;")
        self.b_save_info = _btn("Lưu thay đổi", "primary")
        self.b_save_info.clicked.connect(self.save_info)
        f.addRow("", self.b_save_info)
        self.i_jig_note = QLabel("Loại jig chỉ đổi được khi đơn đang báo giá.")
        self.i_jig_note.setStyleSheet("color:#6b7280;font-weight:400;")
        f.addRow("", self.i_jig_note)
        h.addWidget(g, 4)

        right = QVBoxLayout()
        gh = QGroupBox("Lịch sử đơn hàng")
        lh = QVBoxLayout(gh)
        self.t_hist = make_table([("at", "Thời điểm", fmt_dt), ("event", "Sự kiện")])
        lh.addWidget(self.t_hist)
        ba = _btn("Nhật ký sửa đổi (ai sửa, lúc nào)...")
        ba.clicked.connect(self.show_audit)
        lh.addWidget(ba)
        right.addWidget(gh, 3)
        gf = QGroupBox("Tệp đính kèm")
        lf = QVBoxLayout(gf)
        self.t_files = make_table([("kind_name", "Loại"), ("original_name", "Tên tệp"), ("added_at", "Ngày thêm", fmt_dt)])
        self.t_files.doubleClicked.connect(lambda _: self._open_selected_file())
        lf.addWidget(self.t_files)
        bh = QHBoxLayout()
        b1 = _btn("Mở tệp")
        b1.clicked.connect(self._open_selected_file)
        b2 = _btn("Thêm tệp khác...")
        b2.clicked.connect(self._add_other_file)
        b3 = _btn("Mở thư mục đơn")
        b3.clicked.connect(lambda: _open(O.order_dir(self.db, self.order_id), self))
        for b in (b1, b2, b3):
            bh.addWidget(b)
        bh.addStretch(1)
        lf.addLayout(bh)
        right.addWidget(gf, 2)
        h.addLayout(right, 5)
        return w

    def show_audit(self) -> None:
        from .page_datasafety import order_audit_dialog
        order_audit_dialog(self, self.db, self.order_id).exec()

    def _open_selected_file(self) -> None:
        r = self.t_files.selected_row()
        if r:
            _open(r["path"], self)

    def _add_other_file(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(self, "Thêm tệp vào đơn hàng")
        try:
            for f in files:
                O.add_order_file(self.db, self.order_id, f, "photo" if f.lower().endswith(PHOTO_EXT) else "other")
        except Exception as e:  # noqa: BLE001
            error_box(self, "Không thêm được tệp", e)
        self.reload(emit=True)

    def save_info(self) -> None:
        try:
            vals = dict(quantity=self.i_qty.value(), board_name=self.i_board.text().strip(),
                        unit_price=self.i_price.value(), requested_date=self.i_req.value(),
                        promised_date=self.i_prom.value(), notes=self.i_notes.toPlainText().strip())
            if self.o.get("status") == "quoting":
                vals["jig_type"] = self.i_jig.currentData()
            O.update_order(self.db, self.order_id, **vals)
            if vals.get("jig_type") and vals["jig_type"] != self.o.get("jig_type"):
                O._log(self.db, self.order_id, f"Đổi loại jig: {JIG_TYPES[vals['jig_type']]}")
                self._load_param_defaults()
            for k in ("requested_date", "promised_date"):
                if vals[k] is None:
                    self.db.update("orders", self.order_id, **{k: None})
        except Exception as e:  # noqa: BLE001
            error_box(self, "Không lưu được", e)
            return
        self.reload(emit=True)

    # ------------------------------------------------------------------ tab Bảng mạch
    def _build_board(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        bar = QHBoxLayout()
        self.b_import = _btn("Nạp file...", "primary", "Chọn Gerber / Pick&Place / BOM / ảnh và phân tích bảng mạch")
        self.b_import.clicked.connect(self.import_clicked)
        self.b_dims = _btn("Xác nhận kích thước linh kiện...", "", "Nhập kích thước theo package; thư viện tự học")
        self.b_dims.clicked.connect(lambda: self.open_dims_dialog())
        self.b_photo = _btn("Thêm ảnh bảng mạch...")
        self.b_photo.clicked.connect(self.add_photo_clicked)
        self.b_align = _btn("Căn ảnh với Gerber / đo chiều cao...", "",
                            "Chồng ảnh chụp lên Gerber, vẽ khối linh kiện theo chiều cao để đối chiếu, "
                            "chấm đỉnh linh kiện trên ảnh để đo chiều cao")
        self.b_align.clicked.connect(self.align_photo_clicked)
        for b in (self.b_import, self.b_dims, self.b_photo, self.b_align):
            bar.addWidget(b)
        bar.addStretch(1)
        v.addLayout(bar)
        self.board_hint = hint("")
        v.addWidget(self.board_hint)

        split = QSplitter(Qt.Vertical)
        upper = QSplitter(Qt.Horizontal)
        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 0, 0)
        gi = QGroupBox("Thông tin bảng mạch")
        gl = QGridLayout(gi)
        self.bkpi: dict[str, QLabel] = {}
        for i, (k, t) in enumerate((("size", "Kích thước"), ("thick", "Độ dày"), ("holes", "Số lỗ (định vị)"),
                                    ("top", "Linh kiện mặt trên"), ("bottom", "Linh kiện mặt dưới"),
                                    ("tht", "Linh kiện cắm (THT)"), ("need", "Cần xác nhận"))):
            lb = QLabel(t)
            lb.setStyleSheet("font-weight:400;color:#6b7280;")
            val = QLabel("—")
            val.setStyleSheet("font-weight:600;")
            gl.addWidget(lb, i, 0)
            gl.addWidget(val, i, 1)
            self.bkpi[k] = val
        lv.addWidget(gi)
        gw = QGroupBox("Cảnh báo khi phân tích")
        gwl = QVBoxLayout(gw)
        self.board_warn = QListWidget()
        self.board_warn.setWordWrap(True)
        gwl.addWidget(self.board_warn)
        lv.addWidget(gw, 1)
        upper.addWidget(left)
        self.board_view = BoardView()
        upper.addWidget(self.board_view)
        self.photo_lb = QLabel("Chưa có ảnh bảng mạch")
        self.photo_lb.setAlignment(Qt.AlignCenter)
        self.photo_lb.setStyleSheet("background:white;border:1px solid #d6dbe3;color:#9ca3af;")
        self.photo_lb.setMinimumWidth(160)
        upper.addWidget(self.photo_lb)
        upper.setSizes([330, 700, 230])
        split.addWidget(upper)

        lower = QWidget()
        ll = QVBoxLayout(lower)
        ll.setContentsMargins(0, 0, 0, 0)
        cap = QLabel("Danh sách linh kiện — dòng <span style='background:#fef3c7'>&nbsp;tô vàng&nbsp;</span> cần "
                     "xác nhận kích thước. Nhấp đúp một dòng để sửa kích thước của cả package đó.")
        cap.setTextFormat(Qt.RichText)
        ll.addWidget(cap)
        self.t_comp = make_table([
            ("ref", "Ref"), ("package", "Package"), ("value", "Giá trị"), ("side_name", "Mặt"),
            ("x", "X", _f), ("y", "Y", _f), ("rotation", "Góc", lambda v: _f(v, 0)),
            ("length", "L", lambda v: _f(v, 2)), ("width", "W", lambda v: _f(v, 2)), ("height", "H", lambda v: _f(v, 2)),
            ("tht", "THT"), ("src", "Nguồn kích thước"),
            ("dims_confidence", "Độ tin cậy", lambda v: f"{float(v or 0) * 100:.0f}%"), ("part_number", "Mã linh kiện"),
        ])
        self.t_comp.model_.row_background = lambda r: "#fef3c7" if r.get("_need") else None
        self.t_comp.doubleClicked.connect(self._comp_double_clicked)
        ll.addWidget(self.t_comp)
        split.addWidget(lower)
        split.setSizes([420, 330])
        v.addWidget(split, 1)
        return w

    def import_clicked(self) -> None:
        fd = BoardFilesDialog(self, self.board.thickness if self.board else self._default_thick)
        if fd.exec() == QDialog.Accepted:
            self.start_import(fd.paths(), fd.thickness())

    def add_photo_clicked(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(self, "Chọn ảnh bảng mạch", "", BoardFilesDialog._FILTERS["photo"])
        if files:
            self.start_import(files, self.board.thickness if self.board else self._default_thick)

    def align_photo_clicked(self) -> None:
        from .photo_align import PhotoAlignDialog
        if not self.board:
            error_box(self, "Chưa có bảng mạch", "Hãy nạp file Gerber / ODB++ / IPC-2581 trước.")
            return
        photos = [f for f in O.order_files(self.db, self.order_id)
                  if f["kind"] == "photo" and Path(f["path"]).is_file()]
        if not photos:
            files, _ = QFileDialog.getOpenFileNames(self, "Chọn ảnh bảng mạch", "",
                                                    BoardFilesDialog._FILTERS["photo"])
            if not files:
                return
            try:
                for p in files:
                    O.add_order_file(self.db, self.order_id, p, "photo")
            except Exception as e:  # noqa: BLE001
                error_box(self, "Không thêm được ảnh", e)
                return
            photos = [f for f in O.order_files(self.db, self.order_id)
                      if f["kind"] == "photo" and Path(f["path"]).is_file()]
        dlg = PhotoAlignDialog(self, self.board, [f["path"] for f in photos])
        if dlg.exec() == QDialog.Accepted and dlg.heights():
            try:
                W.apply_photo_heights(self.db, self.order_id, dlg.heights())
            except Exception as e:  # noqa: BLE001
                error_box(self, "Không lưu được chiều cao", e)
            self.reload(emit=True)

    def start_import(self, paths: list[str], thickness: float = 1.6) -> None:
        paths = expand_paths(list(paths or []))
        if not paths:
            return
        photos = [p for p in paths if p.lower().endswith(PHOTO_EXT)]
        if len(photos) == len(paths):  # chỉ thêm ảnh: không phân tích lại
            try:
                for p in photos:
                    O.add_order_file(self.db, self.order_id, p, "photo")
            except Exception as e:  # noqa: BLE001
                error_box(self, "Không thêm được ảnh", e)
            self.reload(emit=True)
            return
        oid = self.order_id
        self.run_task("Đang phân tích file bảng mạch (Gerber, khoan, Pick&Place, BOM)...",
                      lambda d: W.import_board_files(d, oid, paths, thickness), self._import_done)

    def _import_done(self, res) -> None:
        board, missing = res
        self.reload(emit=True)
        self.tabs.setCurrentIndex(TAB_BOARD)

    def _comp_double_clicked(self, _idx) -> None:
        r = self.t_comp.selected_row()
        if r and self.o.get("status") in EDITABLE_BOARD:
            self.open_dims_dialog([r["package"]])

    def open_dims_dialog(self, only: Optional[list[str]] = None) -> int:
        if not self.board:
            return 0
        dlg = ComponentDimsDialog(self.db, self.order_id, self.board, only, self)
        n = 0
        if dlg.exec() == QDialog.Accepted:
            n = dlg.updated
            self.reload(emit=True)
        return n

    def _refresh_board(self) -> None:
        b = self.board
        need = {c.ref for c in W.components_to_confirm(b)} if b else set()
        self._need_refs = need
        if b:
            top, bot = b.components_on("top"), b.components_on("bottom")
            vals = {"size": f"{b.width:.1f} × {b.height:.1f} mm", "thick": f"{b.thickness:g} mm",
                    "holes": f"{len(b.holes)} ({len(b.mounting_holes())})", "top": str(len(top)),
                    "bottom": str(len(bot)), "tht": str(sum(1 for c in b.components if c.is_tht)),
                    "need": f"{len(need)} linh kiện"}
        else:
            vals = {k: "—" for k in self.bkpi}
        for k, lb in self.bkpi.items():
            lb.setText(vals[k])
        self.bkpi["need"].setStyleSheet("font-weight:700;color:%s;" % ("#b45309" if need else "#15803d"))
        self.board_warn.clear()
        for wmsg in (b.warnings if b else []):
            it = QListWidgetItem("⚠ " + wmsg)
            it.setBackground(QColor("#fef3c7"))
            self.board_warn.addItem(it)
        if b and not b.warnings:
            self.board_warn.addItem("Không có cảnh báo.")
        self.board_view.set_board(b, need)
        rows = []
        for c in (b.components if b else []):
            d = dict(c.__dict__)
            d["side_name"] = "Trên" if c.side == "top" else "Dưới"
            d["tht"] = "Có" if c.is_tht else ""
            d["src"] = DIMS_SOURCE.get(c.dims_source, c.dims_source)
            d["_need"] = c.ref in need
            rows.append(d)
        rows.sort(key=lambda r: (not r["_need"], r["ref"]))
        self.t_comp.set_rows(rows)
        # ảnh
        photos = [f for f in O.order_files(self.db, self.order_id) if f["kind"] == "photo" and Path(f["path"]).is_file()]
        if photos:
            pm = QPixmap(photos[-1]["path"])
            self.photo_lb.setPixmap(pm.scaled(300, 300, Qt.KeepAspectRatio, Qt.SmoothTransformation))
            self.photo_lb.setToolTip(photos[-1]["original_name"] or "")
        else:
            self.photo_lb.setPixmap(QPixmap())
            self.photo_lb.setText("Chưa có ảnh bảng mạch\n(tùy chọn)")
        self.photo_lb.setVisible(bool(photos))
        if not b:
            self.board_hint.setText("<b>Bước 2:</b> bấm <b>Nạp file...</b> và chọn file của khách: Gerber (.zip hoặc "
                                    "các file lớp) + file khoan; nên có thêm Pick&amp;Place và BOM.")
        elif need:
            self.board_hint.setText(f"Có <b>{len(need)}</b> linh kiện chưa rõ kích thước (tô vàng). Bấm "
                                    "<b>Xác nhận kích thước linh kiện...</b> để nhập — thư viện sẽ tự học cho lần sau.")
        else:
            self.board_hint.setText("✓ Dữ liệu bảng mạch đầy đủ. Kiểm tra hình xem trước và các cảnh báo, "
                                    "sau đó sang tab <b>3. Thiết kế sơ bộ</b>.")

    # ------------------------------------------------------------------ tab Thiết kế
    def _build_design(self) -> QWidget:
        w = QWidget()
        h = QHBoxLayout(w)
        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 6, 0)
        lv.addWidget(hint("Giá trị đã điền sẵn theo loại jig — <b>thường không cần sửa</b>. Muốn chỉnh thì bấm vào "
                          "ô: kích thước tương ứng sẽ <b style='color:#dc2626'>sáng đỏ</b> trên hình mặt cắt. "
                          "Xong bấm <b>Tạo thiết kế sơ bộ</b>; mỗi lần tạo là một phiên bản mới."))
        self.p_sketch = JigParamSketch()
        lv.addWidget(self.p_sketch)
        gp = QGroupBox("Tham số chính (đơn vị mm)")
        f = QFormLayout(gp)
        f.setLabelAlignment(Qt.AlignLeft)
        self.p_mat = QComboBox()
        for r in self.db.q("SELECT name FROM materials ORDER BY category, name"):
            self.p_mat.addItem(r["name"])
        f.addRow("Vật liệu tấm jig", self.p_mat)
        self.p_steel = QCheckBox("Khách yêu cầu tấm thép đè")
        self.p_steel.setToolTip("Không tích: jig chỉ gồm TẤM CHÍNH (không chốt, kẹp, nam châm, vít, keo).\n"
                                "Tích: thêm chốt định vị và cơ cấu giữ bảng mạch (nam châm / kẹp).")
        steel_lb = QLabel("Chi tiết phụ<br><span style='color:#6b7280;font-size:11px'>Jig SMT (pallet, carrier, "
                          "đỡ in): không tích = chỉ có tấm chính</span>")
        steel_lb.setTextFormat(Qt.RichText)
        steel_lb.setWordWrap(True)
        f.addRow(steel_lb, self.p_steel)
        self.p_spins: dict[str, QDoubleSpinBox] = {}
        for title, rows in self.PARAM_GROUPS:
            sec = QLabel(title)
            sec.setStyleSheet("font-weight:700;color:#1e3a8a;border-bottom:1px solid #c7d2fe;"
                              "padding-top:6px;")
            f.addRow(sec)
            for key, letter, name, helptxt, lo, hi, step in rows:
                s = QDoubleSpinBox()
                s.setRange(lo, hi)
                s.setDecimals(2)
                s.setSingleStep(step)
                s.setMinimumWidth(80)
                if key == "thickness":
                    s.setSpecialValueText("Tự động")
                s.setToolTip(f"<b>{letter} — {name}</b><br>{helptxt}")
                s.setProperty("pkey", key)
                s.installEventFilter(self)
                self.p_spins[key] = s
                lb = QLabel(f"<b style='color:#2563eb'>{letter}</b>&nbsp; {name}<br>"
                            f"<span style='color:#6b7280;font-size:11px'>{helptxt}</span>")
                lb.setTextFormat(Qt.RichText)
                lb.setWordWrap(True)
                lb.setToolTip(s.toolTip())
                f.addRow(lb, s)
        lv.addWidget(gp)
        ga = QGroupBox("Tham số nâng cao (JSON, tùy chọn)")
        gal = QVBoxLayout(ga)
        self.p_json = QPlainTextEdit()
        self.p_json.setPlaceholderText('VD: {"finger_notch": false, "clip_count": 6}')
        self.p_json.setFixedHeight(54)
        gal.addWidget(self.p_json)
        self.p_cust = QLabel()
        self.p_cust.setWordWrap(True)
        gal.addWidget(self.p_cust)
        self.b_save_cust = _btn("Lưu làm mặc định cho khách hàng này")
        self.b_save_cust.setToolTip("Lưu vật liệu, độ dày, kích thước jig, ray, mã khắc… để các đơn sau của "
                                    "khách này tự dùng")
        self.b_save_cust.clicked.connect(self._save_customer_params)
        gal.addWidget(self.b_save_cust)
        lv.addWidget(ga)
        bh = QHBoxLayout()
        self.b_defaults = _btn("Khôi phục mặc định")
        self.b_defaults.clicked.connect(self._load_param_defaults)
        self.b_design = _btn("Tạo thiết kế sơ bộ", "primary")
        self.b_design.clicked.connect(self.make_design)
        bh.addWidget(self.b_defaults)
        bh.addWidget(self.b_design, 1)
        lv.addLayout(bh)
        gv = QGroupBox("Các phiên bản thiết kế")
        gvl = QVBoxLayout(gv)
        self.t_versions = make_table([("version", "Phiên bản"), ("created_at", "Ngày tạo", fmt_dt),
                                     ("approved", "Duyệt"), ("comment", "Ý kiến")])
        self.t_versions.clicked.connect(lambda _: self._show_version(self.t_versions.selected_row()))
        self.t_versions.setMinimumHeight(150)
        gvl.addWidget(self.t_versions)
        lv.addWidget(gv, 1)
        left_scroll = QScrollArea()
        left_scroll.setWidget(left)
        left_scroll.setWidgetResizable(True)
        left_scroll.setFrameShape(QFrame.NoFrame)
        left_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        left_scroll.setMinimumWidth(470)
        left_scroll.setMaximumWidth(500)
        h.addWidget(left_scroll)

        right = QSplitter(Qt.Vertical)
        top = QWidget()
        tv = QVBoxLayout(top)
        tv.setContentsMargins(0, 0, 0, 0)
        hb = QHBoxLayout()
        self.d_title = QLabel("Bản vẽ sơ bộ")
        self.d_title.setStyleSheet("font-weight:700;font-size:14px;")
        hb.addWidget(self.d_title)
        hb.addStretch(1)
        self.b_pdf = _btn("Mở bản vẽ PDF")
        self.b_pdf.clicked.connect(lambda: _open((self._shown_design or {}).get("drawing_pdf"), self))
        self.b_ddir = _btn("Mở thư mục bản vẽ")
        self.b_ddir.clicked.connect(lambda: _open(O.order_dir(self.db, self.order_id) / "design", self))
        self.b_step = _btn("Xuất 3D STEP")
        self.b_step.setToolTip("Xuất mô hình 3D từng chi tiết + bản lắp ráp với bảng mạch (kiểm tra va chạm) "
                               "để mở trong SolidWorks/Inventor/NX/FreeCAD")
        self.b_step.clicked.connect(self.export_step)
        from ..design import step3d
        self.b_step.setVisible(step3d.available())   # phần 3D tạm gác (bản đóng gói không kèm OpenCascade)
        hb.addWidget(self.b_pdf)
        hb.addWidget(self.b_step)
        hb.addWidget(self.b_ddir)
        tv.addLayout(hb)
        self.d_view = ImageViewer(empty_text="Chưa có bản vẽ — bấm “Tạo thiết kế sơ bộ”")
        tv.addWidget(self.d_view, 1)
        right.addWidget(top)
        sub = QTabWidget()
        self.t_parts = make_table([("part_no", "Mã chi tiết"), ("name", "Tên"), ("material", "Vật liệu"),
                                  ("thickness", "Dày", lambda v: _f(v, 1)), ("stock", "Phôi (mm)"),
                                  ("qty", "SL/bộ"), ("make_name", "Cách làm"), ("nfeat", "Số nguyên công"),
                                  ("notes", "Ghi chú")])
        self.t_purch = make_table([("code", "Mã vật tư"), ("name", "Tên"), ("spec", "Quy cách"),
                                  ("qty", "SL/bộ", lambda v: f"{float(v):g}"), ("unit", "ĐVT")])
        self.d_notes = QListWidget()
        self.d_notes.setWordWrap(True)
        sub.addTab(self.t_parts, "Chi tiết jig")
        sub.addTab(self.t_purch, "Vật tư mua")
        sub.addTab(self.d_notes, "Ghi chú && cảnh báo thiết kế")
        self.t_dfm = make_table([("severity", "Mức"), ("part_no", "Chi tiết"), ("rule_name", "Quy tắc"),
                                ("message", "Nội dung"), ("value", "Thực tế", lambda v: f"{float(v):g}"),
                                ("limit", "Ngưỡng", lambda v: f"{float(v):g}")])
        sub.addTab(self.t_dfm, "Kiểm tra thiết kế")
        self.d_subtabs = sub
        right.addWidget(sub)
        right.setSizes([900, 130])   # bản vẽ to nhất; kéo vạch chia để mở rộng phần ghi chú
        h.addWidget(right, 1)
        self._shown_design: Optional[dict] = None
        return w

    def eventFilter(self, obj, ev) -> bool:  # noqa: N802 - Qt API
        # bấm vào ô tham số -> tô đỏ kích thước tương ứng trên hình mặt cắt
        if ev.type() == ev.Type.FocusIn and obj.property("pkey"):
            self.p_sketch.set_active(obj.property("pkey"))
        return super().eventFilter(obj, ev)

    def _customer_params(self) -> dict:
        return O.customer_design_params(self.db, self.o.get("customer_id"))

    def _base_rules(self) -> dict:
        from ..design.rules import get_rules
        return get_rules(self.o.get("jig_type") or "wave_pallet", self._customer_params())

    def _show_customer_params(self) -> None:
        cp = self._customer_params()
        self.p_cust.setText(("Mặc định của khách: " + json.dumps(cp, ensure_ascii=False)) if cp else
                            "Khách hàng này chưa có tham số mặc định riêng.")

    def _save_customer_params(self) -> None:
        name = (self.o.get("customer_name") or "").strip()
        if not name:
            error_box(self, "Chưa có khách hàng", "Đơn hàng chưa gắn khách hàng.")
            return
        try:
            p = {**self._customer_params(), **self.design_params()}
        except Exception as e:  # noqa: BLE001
            error_box(self, "Tham số không hợp lệ", e)
            return
        O.set_customer_design_params(self.db, name, p)
        self._show_customer_params()

    def _load_param_defaults(self) -> None:
        self._fill_params(self._base_rules())
        self.p_json.clear()
        self._show_customer_params()

    def _fill_params(self, r: dict) -> None:
        mat = r.get("material") or ""
        i = self.p_mat.findText(mat)
        if i < 0 and mat:
            self.p_mat.addItem(mat)
            i = self.p_mat.findText(mat)
        self.p_mat.setCurrentIndex(max(0, i))
        self.p_steel.setChecked(bool(r.get("steel_cover")))
        for k, s in self.p_spins.items():
            val = r.get(k)
            s.setValue(float(val) if isinstance(val, (int, float)) and val is not None else 0.0)

    def design_params(self) -> dict:
        """Chỉ trả tham số khác mặc định (loại jig + mặc định khách hàng) + JSON nâng cao."""
        rules = self._base_rules()
        p: dict = {}
        if self.p_mat.currentText() and self.p_mat.currentText() != rules.get("material"):
            p["material"] = self.p_mat.currentText()
        if self.p_steel.isChecked() != bool(rules.get("steel_cover")):
            p["steel_cover"] = self.p_steel.isChecked()
        for k, s in self.p_spins.items():
            val = s.value()
            d = rules.get(k)
            if k == "thickness" and val == 0:
                continue
            if d is None or abs(float(d) - val) > 1e-9:
                p[k] = val
        txt = self.p_json.toPlainText().strip()
        if txt:
            try:
                extra = json.loads(txt)
            except json.JSONDecodeError as e:
                raise ValueError(f"Tham số nâng cao không đúng định dạng JSON: {e}") from e
            if not isinstance(extra, dict):
                raise ValueError("Tham số nâng cao phải là một đối tượng JSON {\"khóa\": giá trị}")
            p.update(extra)
        return p

    def make_design(self) -> None:
        try:
            params = self.design_params()
        except Exception as e:  # noqa: BLE001
            error_box(self, "Tham số không hợp lệ", e)
            return
        oid = self.order_id
        self.run_task("Đang tạo thiết kế sơ bộ và bản vẽ...",
                      lambda d: W.make_preliminary_design(d, oid, params or None), self._design_done)

    def _design_done(self, res) -> None:
        self.estimate = None
        self.reload(emit=True)
        self.tabs.setCurrentIndex(TAB_DESIGN)

    def _refresh_design(self) -> None:
        rows = [dict(r) for r in self.db.q("SELECT id, version, created_at, approved_at, comment, drawing_pdf, "
                                           "drawing_png, design_json FROM designs WHERE order_id=? "
                                           "ORDER BY version DESC", (self.order_id,))]
        for r in rows:
            r["approved"] = "✓ " + fmt_dt(r["approved_at"]) if r["approved_at"] else ""
        self.t_versions.set_rows(rows)
        if self.ld and self._filled_from_design != self.ld[0]["id"]:
            self._filled_from_design = self.ld[0]["id"]
            self._fill_params({**self.ld[1].params})
        elif self._filled_from_design is None and not self.ld and not getattr(self, "_defaults_loaded", False):
            self._defaults_loaded = True
            self._load_param_defaults()
        self._show_version(rows[0] if rows else None)

    def _show_version(self, row: Optional[dict]) -> None:
        self._shown_design = row
        if not row:
            self.d_title.setText("Bản vẽ sơ bộ")
            self.d_view.set_image(None)
            self.t_parts.set_rows([])
            self.t_purch.set_rows([])
            self.d_notes.clear()
            self.t_dfm.set_rows([])
            self.b_pdf.setEnabled(False)
            self.b_step.setEnabled(False)
            return
        self.b_step.setEnabled(True)
        self.b_pdf.setEnabled(bool(row.get("drawing_pdf")))
        des = JigDesign.from_json(row["design_json"])
        self.d_title.setText(f"Bản vẽ sơ bộ — phiên bản {row['version']}"
                             + ("  (ĐÃ DUYỆT)" if row.get("approved_at") else ""))
        self.d_view.set_image(row.get("drawing_png"))
        self.t_parts.set_rows([{"part_no": p.part_no, "name": p.name, "material": p.material, "thickness": p.thickness,
                                "stock": f"{p.stock_x:g} × {p.stock_y:g}", "qty": p.qty,
                                "make_name": MAKE_NAMES.get(p.make, p.make), "nfeat": len(p.features),
                                "notes": p.notes} for p in des.parts])
        self.t_purch.set_rows([x.__dict__ for x in des.purchased])
        self.d_notes.clear()
        for n in des.notes:
            it = QListWidgetItem(n)
            if "CẢNH BÁO" in n.upper() or n.startswith("LỖI"):
                it.setBackground(QColor("#fee2e2"))
                it.setForeground(QColor("#991b1b"))
            self.d_notes.addItem(it)
        self._show_dfm(des)

    def _show_dfm(self, des: JigDesign) -> None:
        """Chạy lại kiểm tra quy tắc thiết kế với ngưỡng hiện tại trong Cài đặt."""
        from ..design.dfm import RULE_NAMES, check_design
        try:
            issues = check_design(des, self.db, des.params)
        except Exception as e:  # noqa: BLE001
            self.t_dfm.set_rows([{"severity": "LỖI", "part_no": "", "rule_name": "", "message": str(e),
                                  "value": 0, "limit": 0}])
            return
        rows = [{**i.__dict__, "rule_name": RULE_NAMES.get(i.rule, i.rule)} for i in issues]
        if not rows:
            rows = [{"severity": "ĐẠT", "part_no": "", "rule_name": "Tất cả quy tắc",
                     "message": "Không phát hiện thành mỏng, đáy mỏng, hốc sát mép hay lỗi lỗ chốt.",
                     "value": 0, "limit": 0}]
        self.t_dfm.set_rows(rows)
        n = len(issues)
        self.d_subtabs.setTabText(self.d_subtabs.indexOf(self.t_dfm),
                                  f"Kiểm tra thiết kế ({n})" if n else "Kiểm tra thiết kế ✓")

    def export_step(self) -> None:
        row = self._shown_design
        if not row:
            return
        des = JigDesign.from_json(row["design_json"])
        oid = self.order_id
        self.run_task("Đang dựng mô hình 3D và xuất STEP...", lambda d: W.export_step(d, oid, des),
                      self._step_done)

    def _step_done(self, res) -> None:
        files = len(res.part_files) + (1 if res.assembly_file else 0)
        msg = f"Đã xuất {files} file STEP vào thư mục:<br>{O.order_dir(self.db, self.order_id) / 'step'}"
        if res.assembly_file:
            msg += f"<br><br>Bản lắp ráp: <b>{res.assembly_file.name}</b> (jig + bảng mạch + thân linh kiện)."
        if res.collisions:
            msg += "<br><br><b style='color:#b91c1c'>Phát hiện va chạm:</b><br>" + "<br>".join(res.collisions[:15])
        else:
            msg += "<br><br>Không phát hiện va chạm giữa linh kiện và jig."
        if res.notes:
            msg += "<br>" + "<br>".join(res.notes)
        from .common import info_box
        info_box(self, "Xuất STEP 3D", msg)

    # ------------------------------------------------------------------ tab Báo giá
    def _build_quote(self) -> QWidget:
        w = QWidget()
        outer = QVBoxLayout(w)
        bar = QHBoxLayout()
        self.b_estimate = _btn("Ước tính thời gian && ngày giao", "primary",
                               "Chạy CAM thật để tính thời gian gia công, xếp vào hàng đợi máy hiện tại")
        self.b_estimate.clicked.connect(self.run_estimate)
        bar.addWidget(self.b_estimate)
        self.q_hint = QLabel("")
        self.q_hint.setStyleSheet("color:#4b5563;")
        self.q_hint.setWordWrap(True)
        bar.addWidget(self.q_hint, 1)
        outer.addLayout(bar)
        h = QHBoxLayout()
        outer.addLayout(h, 1)
        # cột trái: kết quả
        left = QVBoxLayout()
        card = QFrame()
        card.setObjectName("card")
        cl = QHBoxLayout(card)
        dcol = QVBoxLayout()
        cap = QLabel("NGÀY CÓ THỂ GIAO")
        cap.setStyleSheet("color:#6b7280;font-weight:600;")
        self.q_date = QLabel("—")
        self.q_date.setObjectName("bigDate")
        self.q_meet = QLabel("")
        self.q_meet.setWordWrap(True)
        dcol.addWidget(cap)
        dcol.addWidget(self.q_date)
        dcol.addWidget(self.q_meet)
        cl.addLayout(dcol, 2)
        grid = QGridLayout()
        self.qk: dict[str, QLabel] = {}
        for i, (k, t) in enumerate((("mach", "Tổng giờ gia công"), ("asm", "Giờ lắp ráp"),
                                    ("mat", "Ngày vật tư về"), ("queue", "Hàng đợi máy hiện tại"),
                                    ("days", "Số ngày làm việc"), ("price", "Giá đề xuất / bộ"))):
            fr, val = kpi(t)
            self.qk[k] = val
            grid.addWidget(fr, i // 3, i % 3)
        cl.addLayout(grid, 5)
        left.addWidget(card)
        gc = QGroupBox("Cơ cấu chi phí (cả đơn)")
        gcl = QVBoxLayout(gc)
        self.t_cost = make_table([("item", "Khoản mục"), ("value", "Số tiền", money), ("pct", "Tỷ lệ")])
        self.t_cost.setSortingEnabled(False)
        self.t_cost.proxy.sort(-1)
        self.t_cost.setSortingEnabled(False)
        gcl.addWidget(self.t_cost)
        left.addWidget(gc, 3)
        gd = QGroupBox("Chi tiết công việc dự kiến")
        gdl = QVBoxLayout(gd)
        self.t_qdetail = make_table([("title", "Công việc"), ("machine", "Máy / tổ"),
                                    ("minutes", "Thời gian", fmt_minutes), ("start", "Bắt đầu", fmt_dt),
                                    ("end", "Kết thúc", fmt_dt)])
        gdl.addWidget(self.t_qdetail)
        left.addWidget(gd, 2)
        h.addLayout(left, 3)
        # cột phải: chốt giá
        right = QVBoxLayout()
        gq = QGroupBox("Chốt giá && gửi báo giá")
        fq = QFormLayout(gq)
        # --- giao hàng
        self.q_urgent = QComboBox()
        self.q_urgent.addItem("Không gấp — giao thường (trong ngày)", False)
        self.q_urgent.addItem("Gấp — giao hỏa tốc", True)
        self.q_km = QDoubleSpinBox()
        self.q_km.setRange(0, 5000)
        self.q_km.setDecimals(1)
        self.q_km.setSingleStep(1)
        self.q_km.setSuffix(" km")
        self.q_km.setToolTip("Khoảng cách từ xưởng tới khách. Tự điền theo khách hàng; sửa ở đây sẽ nhớ cho "
                             "khách này ở các đơn sau.")
        kh = QHBoxLayout()
        kh.addWidget(self.q_urgent, 2)
        kh.addWidget(self.q_km, 1)
        fq.addRow("Giao hàng", kh)
        self.q_ship = QLabel("—")
        self.q_ship.setToolTip("Bảng giá giao hàng sửa trong Cài đặt → Giao hàng")
        fq.addRow("Phí giao hàng", self.q_ship)
        self.q_urgent.currentIndexChanged.connect(self._delivery_changed)
        self.q_km.editingFinished.connect(self._delivery_changed)
        # --- lãi <-> giá (sửa 1 ô, ô kia tự tính)
        self.q_margin = QDoubleSpinBox()
        self.q_margin.setRange(-100, 95)
        self.q_margin.setDecimals(1)
        self.q_margin.setSingleStep(1)
        self.q_margin.setSuffix(" %")
        self.q_margin.setToolTip("Lãi tính trên giá bán: (Doanh thu − Tổng chi phí) / Doanh thu.\n"
                                 "Sửa lãi → đơn giá tự tính; sửa đơn giá → lãi tự tính.")
        fq.addRow("Lãi mong muốn", self.q_margin)
        self.q_price = _money_spin()
        self.b_use_sugg = _btn("Dùng giá đề xuất")
        self.b_use_sugg.clicked.connect(lambda: self.estimate and self.q_price.setValue(
            float(self.estimate["suggested_unit_price"])))
        ph = QHBoxLayout()
        ph.addWidget(self.q_price, 1)
        ph.addWidget(self.b_use_sugg)
        fq.addRow("Đơn giá chốt / bộ", ph)
        self.q_total = QLabel("—")
        fq.addRow("Thành tiền", self.q_total)
        self.q_profit = QLabel("—")
        fq.addRow("Tiền lãi cả đơn", self.q_profit)
        self._syncing = False
        self.q_price.valueChanged.connect(self._price_changed)
        self.q_margin.valueChanged.connect(self._margin_changed)
        self.q_prom = DateOpt("Chưa hứa")
        fq.addRow("Ngày hứa giao", self.q_prom)
        self.b_quote_pdf = _btn("Xuất báo giá PDF")
        self.b_quote_pdf.clicked.connect(self.export_quote)
        fq.addRow(self.b_quote_pdf)
        self.b_confirm = _btn("✔  KHÁCH ĐÃ ĐẶT HÀNG → gửi bản vẽ duyệt", "success",
                              "Chốt đơn giá + ngày hứa giao, chuyển đơn sang 'Chờ duyệt bản vẽ'")
        self.b_confirm.clicked.connect(self.confirm_clicked)
        fq.addRow(self.b_confirm)
        self.q_result = QLabel("")
        self.q_result.setWordWrap(True)
        self.q_result.setTextInteractionFlags(Qt.TextSelectableByMouse)
        fq.addRow(self.q_result)
        right.addWidget(gq)
        gw = QGroupBox("Lưu ý từ CAM && lập lịch")
        gwl = QVBoxLayout(gw)
        self.q_warn = QListWidget()
        self.q_warn.setWordWrap(True)
        gwl.addWidget(self.q_warn)
        right.addWidget(gw, 1)
        h.addLayout(right, 2)
        return w

    def _update_total(self) -> None:
        qty = int(self.o.get("quantity") or 1)
        self.q_total.setText(money(self.q_price.value() * qty))
        e = self.estimate
        if e:
            profit = self.q_price.value() * qty - float(e["total_cost"])
            self.q_profit.setText(money(profit))
            self.q_profit.setStyleSheet("font-weight:700;color:%s;" % ("#15803d" if profit >= 0 else "#b91c1c"))
        else:
            self.q_profit.setText("— (bấm Ước tính để biết giá vốn)")
            self.q_profit.setStyleSheet("color:#6b7280;")
        self.q_margin.setEnabled(bool(e))

    def _sets(self) -> int:
        return int((self.estimate or {}).get("sets") or self.o.get("quantity") or 1)

    def _price_changed(self, *_a) -> None:
        if not self._syncing and self.estimate:
            self._syncing = True
            try:
                m = W.margin_from_price(self.estimate["total_cost"], self.q_price.value(), self._sets())
                self.q_margin.setValue(m * 100)
            finally:
                self._syncing = False
        self._update_total()

    def _margin_changed(self, *_a) -> None:
        if not self._syncing and self.estimate:
            self._syncing = True
            try:
                self.q_price.setValue(W.price_from_margin(self.estimate["total_cost"], self.q_margin.value() / 100,
                                                          self._sets(), round_to=1000))
            finally:
                self._syncing = False
        self._update_total()

    def _delivery_changed(self, *_a) -> None:
        """Đổi gấp/không gấp hoặc km: lưu cho đơn + khách, tính lại phí giao và giá vốn (giữ nguyên % lãi)."""
        if self._syncing:
            return
        km, urgent = self.q_km.value(), bool(self.q_urgent.currentData())
        try:
            W.set_delivery(self.db, self.order_id, km, urgent)
        except Exception as e:  # noqa: BLE001
            error_box(self, "Không lưu được thông tin giao hàng", e)
            return
        self.o["delivery_km"], self.o["urgent_delivery"] = km, int(urgent)
        ship = W.shipping_cost(self.db, km, urgent)
        e = self.estimate
        if e:
            margin = self.q_margin.value() / 100
            e["total_cost"] = round(float(e["total_cost"]) - float(e.get("shipping_cost") or 0) + ship)
            e["shipping_cost"], e["delivery_km"], e["urgent_delivery"] = round(ship), km, urgent
            e["suggested_unit_price"] = W.price_from_margin(
                e["total_cost"], float(self.db.get_setting("default_margin", "0.35")), self._sets())
            self._refresh_quote()
            self._syncing = True
            try:
                self.q_margin.setValue(margin * 100)
            finally:
                self._syncing = False
            self._margin_changed()
        self._show_ship(ship, km, urgent)

    def _show_ship(self, ship: float, km: float, urgent: bool) -> None:
        if km <= 0:
            self.q_ship.setText("0 đ — chưa nhập khoảng cách (khách tự lấy hàng?)")
        else:
            self.q_ship.setText(f"<b>{money(ship)}</b> ({'hỏa tốc' if urgent else 'giao thường'}, {km:g} km)")

    def _load_delivery(self) -> None:
        self._syncing = True
        try:
            km = W.order_delivery_km(self.db, self.order_id)
            urgent = bool(self.o.get("urgent_delivery"))
            self.q_km.setValue(km)
            self.q_urgent.setCurrentIndex(1 if urgent else 0)
        finally:
            self._syncing = False
        self._show_ship(W.shipping_cost(self.db, km, urgent), km, urgent)

    def run_estimate(self) -> None:
        oid = self.order_id
        self.run_task("Đang ước tính (chạy CAM thật, xếp lịch máy)... có thể mất vài giây",
                      lambda d: W.estimate_order(d, oid), self._estimate_done)

    def _estimate_done(self, est: dict) -> None:
        self.estimate = est
        if not self.o.get("unit_price"):
            self.q_price.setValue(float(est["suggested_unit_price"]))
        self._price_changed()
        if not self.o.get("promised_date"):
            self.q_prom.set_value(str(est["delivery_date"]))
        self.reload(emit=True)
        self.tabs.setCurrentIndex(TAB_QUOTE)

    def _refresh_quote(self) -> None:
        e = self.estimate
        self._update_total()
        if not e:
            self.q_date.setText("—")
            self.q_meet.setText("Chưa ước tính. Bấm nút <b>Ước tính thời gian &amp; ngày giao</b>.")
            self.q_meet.setStyleSheet("color:#6b7280;")
            for lb in self.qk.values():
                lb.setText("—")
            self.t_cost.set_rows([])
            self.t_qdetail.set_rows([])
            self.q_warn.clear()
            return
        dd = e["delivery_date"]
        self.q_date.setText(fmt_dt(dd))
        req = e.get("requested_date")
        if e.get("meets_requested") is True:
            self.q_meet.setText(f"✓ ĐẠT — khách yêu cầu {fmt_dt(req, False)}")
            self.q_meet.setStyleSheet("color:#15803d;font-weight:700;font-size:14px;")
        elif e.get("meets_requested") is False:
            self.q_meet.setText(f"✗ KHÔNG ĐẠT — khách yêu cầu {fmt_dt(req, False)}. Cần thương lượng ngày giao "
                                f"hoặc ưu tiên đơn ở trang Sản xuất.")
            self.q_meet.setStyleSheet("color:#b91c1c;font-weight:700;font-size:14px;")
        else:
            self.q_meet.setText("Khách không yêu cầu ngày giao cụ thể.")
            self.q_meet.setStyleSheet("color:#4b5563;")
        self.qk["mach"].setText(f"{e['machining_minutes'] / 60:.1f} giờ")
        self.qk["asm"].setText(f"{e['assembly_minutes'] / 60:.1f} giờ")
        self.qk["mat"].setText(fmt_dt(e["materials_ready"]) + ("" if e["purchase_lead_days"] else " (có sẵn)"))
        self.qk["queue"].setText(f"{e['backlog_minutes'] / 60:.1f} giờ")
        self.qk["queue"].setToolTip(f"Tổng việc gia công đang chờ trên các máy. Đơn này phải chờ "
                                    f"{e['queue_minutes_before'] / 60:.1f} giờ làm việc mới tới lượt.")
        self.qk["days"].setText(f"{e['work_days']} ngày")
        self.qk["price"].setText(money(e["suggested_unit_price"]))
        tot = float(e["total_cost"] or 0) or 1.0
        margin = float(self.db.get_setting("default_margin", "0.35"))
        km = float(e.get("delivery_km") or 0)
        rows = [("Vật liệu & vật tư mua", e["material_cost"]), ("Gia công CNC", e["machining_cost"]),
                ("Lắp ráp", e["assembly_cost"]), ("Thiết kế / kiểm tra bản vẽ", e["design_cost"]),
                (f"Giao hàng ({'hỏa tốc' if e.get('urgent_delivery') else 'thường'}, {km:g} km)",
                 e.get("shipping_cost") or 0)]
        crow = [{"item": n, "value": v, "pct": f"{100 * v / tot:.0f}%"} for n, v in rows]
        crow.append({"item": "TỔNG GIÁ VỐN", "value": e["total_cost"], "pct": "100%"})
        crow.append({"item": f"Giá đề xuất cả đơn (lãi mặc định {margin * 100:.0f}%, {e['sets']} bộ)",
                     "value": e["suggested_unit_price"] * e["sets"], "pct": ""})
        self.t_cost.set_rows(crow)
        self.t_cost.model_.row_background = lambda r: "#eef2ff" if r["item"].startswith(("TỔNG", "Giá đề xuất")) else None
        self.t_qdetail.set_rows(e["details"])
        self.q_warn.clear()
        for wmsg in e.get("warnings") or ["Không có lưu ý."]:
            self.q_warn.addItem(wmsg)

    def export_quote(self) -> None:
        if not self.estimate:
            return
        try:
            price = self.q_price.value() or float(self.estimate["suggested_unit_price"])
            O.update_order(self.db, self.order_id, unit_price=price)
            path = busy(lambda: W.make_quotation_pdf(self.db, self.order_id, self.estimate, unit_price=price))
        except Exception as e:  # noqa: BLE001
            error_box(self, "Không xuất được báo giá", e)
            return
        self.last_quote_pdf = path
        self.q_result.setText(f"✓ Đã lưu báo giá: {path}")
        from ..documents.pdf import open_file
        open_file(path)
        self.reload(emit=True)

    def confirm_clicked(self) -> None:
        from .common import confirm
        price = self.q_price.value()
        if price <= 0:
            error_box(self, "Thiếu đơn giá", "Hãy nhập đơn giá chốt (hoặc bấm 'Dùng giá đề xuất').")
            return
        if confirm(self, "Khách đã đặt hàng",
                   f"Xác nhận khách đã đặt {self.o['quantity']} bộ với đơn giá {money(price)}/bộ"
                   f"{', hứa giao ' + fmt_dt(self.q_prom.value()) if self.q_prom.value() else ''}?\n\n"
                   "Đơn sẽ chuyển sang 'Chờ duyệt bản vẽ' — hãy gửi bản vẽ sơ bộ cho khách duyệt."):
            self.do_confirm(price, self.q_prom.value())

    def do_confirm(self, price: float, promised: Optional[str]) -> None:
        oid = self.order_id
        self.run_task("Đang chốt đơn hàng...", lambda d: W.confirm_order(d, oid, price, promised),
                      lambda _: (self.reload(emit=True), self.tabs.setCurrentIndex(TAB_RELEASE)))

    # ------------------------------------------------------------------ tab Duyệt & sản xuất
    def _build_release(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        self.r_hint = hint("")
        v.addWidget(self.r_hint)
        bar = QHBoxLayout()
        bar.addWidget(QLabel("Ý kiến duyệt:"))
        self.r_comment = QLineEdit()
        self.r_comment.setPlaceholderText("VD: khách đồng ý qua email ngày ...")
        bar.addWidget(self.r_comment, 1)
        self.b_approve = _btn("✔  DUYỆT BẢN VẼ → Phát lệnh sản xuất", "success")
        self.b_approve.clicked.connect(self.approve_clicked)
        self.b_revise = _btn("✎  Yêu cầu sửa bản vẽ")
        self.b_revise.clicked.connect(self.request_revision)
        bar.addWidget(self.b_approve)
        bar.addWidget(self.b_revise)
        v.addLayout(bar)
        bar2 = QHBoxLayout()
        self.b_dxf = _btn("Thư mục DXF")
        self.b_dxf.clicked.connect(lambda: _open(O.order_dir(self.db, self.order_id) / "dxf", self))
        self.b_nc = _btn("Thư mục chương trình CNC")
        self.b_nc.clicked.connect(lambda: _open(O.order_dir(self.db, self.order_id) / "cnc", self))
        self.b_rpdf = _btn("Mở bản vẽ PDF")
        self.b_rpdf.clicked.connect(lambda: _open(self.ld[0].get("drawing_pdf") if self.ld else None, self))
        for b in (self.b_rpdf, self.b_dxf, self.b_nc):
            bar2.addWidget(b)
        self.r_progress = QProgressBar()
        self.r_progress.setRange(0, 100)
        self.r_progress.setFormat("Tiến độ sản xuất %p%")
        bar2.addWidget(self.r_progress, 1)
        v.addLayout(bar2)
        split = QSplitter(Qt.Horizontal)
        self.r_view = ImageViewer(empty_text="Chưa có bản vẽ")
        split.addWidget(self.r_view)
        rt = QWidget()
        rv = QVBoxLayout(rt)
        rv.setContentsMargins(0, 0, 0, 0)
        self.r_result = QLabel("")
        self.r_result.setWordWrap(True)
        self.r_result.setTextFormat(Qt.RichText)
        self.r_result.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.r_result.setObjectName("hint")
        self.r_result.hide()
        rv.addWidget(self.r_result)
        sub = QTabWidget()
        self.t_progs = make_table([("part_no", "Chi tiết"), ("name", "Tên"), ("mat", "Vật liệu"), ("qty", "SL"),
                                  ("prog", "Chương trình"), ("side_name", "Mặt"),
                                  ("minutes", "Thời gian/chiếc", fmt_minutes), ("tools", "Dao")])
        self.t_jobs = make_table([("seq", "TT"), ("title", "Công việc"), ("machine", "Máy"),
                                 ("est_minutes", "Thời gian", fmt_minutes), ("planned_start", "Bắt đầu dự kiến", fmt_dt),
                                 ("planned_end", "Kết thúc dự kiến", fmt_dt), ("status_name", "Trạng thái")])
        self.t_jobs.model_.row_background = lambda r: {"done": "#dcfce7", "running": "#dbeafe",
                                                       "blocked": "#fef3c7"}.get(r.get("status"))
        self.t_mats = make_table([("code", "Mã"), ("name", "Tên vật tư"), ("qty_needed", "Cần", lambda x: f"{float(x):g}"),
                                 ("qty_allocated", "Đã có", lambda x: f"{float(x):g}"),
                                 ("missing", "Thiếu", lambda x: f"{float(x):g}" if x else ""),
                                 ("unit", "ĐVT"), ("expected", "Dự kiến về", fmt_dt), ("po", "Đã đặt PO")])
        self.t_mats.model_.row_background = lambda r: "#fef3c7" if r.get("missing") else None
        self.r_mat_lb = QLabel("")
        mw = QWidget()
        mv = QVBoxLayout(mw)
        mv.setContentsMargins(0, 4, 0, 0)
        mv.addWidget(self.r_mat_lb)
        mv.addWidget(self.t_mats)
        sub.addTab(self.t_progs, "Chi tiết && chương trình CNC")
        sub.addTab(self.t_jobs, "Tiến độ công việc")
        sub.addTab(mw, "Tình trạng vật tư")
        rv.addWidget(sub, 1)
        split.addWidget(rt)
        split.setSizes([540, 800])
        v.addWidget(split, 1)
        return w

    def approve_clicked(self) -> None:
        from .common import confirm
        if confirm(self, "Duyệt bản vẽ",
                   "Khách đã đồng ý bản vẽ sơ bộ mới nhất?\n\nPhần mềm sẽ: bóc tách chi tiết, xuất DXF và chương trình "
                   "CNC, lập nhu cầu vật tư, tạo đơn mua hàng còn thiếu và xếp lịch máy. Đơn chuyển sang 'Đang gia công'."):
            self.do_approve(self.r_comment.text().strip())

    def do_approve(self, comment: str = "") -> None:
        oid = self.order_id
        self.run_task("Đang phát lệnh sản xuất (DXF, chương trình CNC, vật tư, lịch máy)...",
                      lambda d: W.approve_and_release(d, oid, comment), self._approve_done)

    def _approve_done(self, res: dict) -> None:
        self.release_result = res
        self.reload(emit=True)
        self.tabs.setCurrentIndex(TAB_RELEASE)

    def request_revision(self) -> None:
        O._log(self.db, self.order_id, "Khách yêu cầu sửa bản vẽ" +
               (f": {self.r_comment.text().strip()}" if self.r_comment.text().strip() else ""))
        self.reload(emit=True)
        self.tabs.setCurrentIndex(TAB_DESIGN)
        self.p_json.setFocus()

    def _refresh_release(self) -> None:
        from ..planning.scheduler import JOB_STATUSES, order_progress
        from ..purchasing.service import order_material_status, order_materials
        st = self.o.get("status")
        self.r_view.set_image(self.ld[0].get("drawing_png") if self.ld else None)
        if st == "design_review":
            self.r_hint.setText("<b>Bước 5:</b> gửi bản vẽ sơ bộ (nút <i>Mở bản vẽ PDF</i>) cho khách. Khi khách đồng ý, "
                                "bấm <b>DUYỆT BẢN VẼ → Phát lệnh sản xuất</b>. Nếu khách muốn sửa, bấm "
                                "<b>Yêu cầu sửa bản vẽ</b> và tạo phiên bản mới ở tab 3.")
        elif st == "quoting":
            self.r_hint.setText("Đơn đang báo giá. Hãy chốt đơn ở tab <b>4. Báo giá &amp; tiến độ</b> "
                                "(nút KHÁCH ĐÃ ĐẶT HÀNG) trước khi duyệt bản vẽ.")
        elif st in ("machining", "assembly"):
            self.r_hint.setText("Đơn đang sản xuất. Thợ bắt đầu / kết thúc từng công việc ở trang <b>Sản xuất</b>; "
                                "tiến độ dưới đây tự cập nhật.")
        else:
            self.r_hint.setText("Thông tin sản xuất của đơn hàng.")
        res = self.release_result
        if not res:
            n_parts = self.db.q1("SELECT COUNT(*) n FROM jig_parts WHERE order_id=?", (self.order_id,))["n"]
            if n_parts:
                n_prog = self.db.q1("SELECT COUNT(*) n FROM cam_programs cp JOIN jig_parts p ON p.id=cp.jig_part_id "
                                    "WHERE p.order_id=?", (self.order_id,))["n"]
                odir = O.order_dir(self.db, self.order_id)
                self.r_result.setText(f"<b>✓ Đã phát lệnh sản xuất:</b> {n_parts} chi tiết, {n_prog} chương trình CNC."
                                      f"<br>DXF: {odir / 'dxf'}<br>CNC: {odir / 'cnc'}")
                self.r_result.show()
            else:
                self.r_result.hide()
        if res:
            self.r_result.setText(
                f"<b>✓ Đã phát lệnh sản xuất:</b> {res['parts']} chi tiết, {res['programs']} chương trình CNC, "
                f"{len(res['po_ids'])} đơn mua hàng mới.<br>DXF: {res['dxf_dir']}<br>CNC: {res['nc_dir']}"
                + ("<br><b>Cảnh báo:</b><br>• " + "<br>• ".join(res["warnings"][:8]) if res["warnings"] else ""))
            self.r_result.show()
        rows = []
        for r in self.db.q("""SELECT p.part_no, p.name, p.material, p.thickness, p.qty, p.make, cp.program_no, cp.side,
                                     cp.cut_minutes, cp.setup_minutes, cp.tools
                              FROM jig_parts p LEFT JOIN cam_programs cp ON cp.jig_part_id=p.id
                              WHERE p.order_id=? ORDER BY p.part_no, cp.side DESC""", (self.order_id,)):
            rows.append({"part_no": r["part_no"], "name": r["name"],
                         "mat": f"{r['material'] or ''} {r['thickness'] or 0:g}mm" if r["make"] == "cnc"
                         else MAKE_NAMES.get(r["make"], r["make"]),
                         "qty": r["qty"], "prog": f"O{r['program_no']}" if r["program_no"] else "",
                         "side_name": {"top": "Trên", "bottom": "Dưới"}.get(r["side"] or "", ""),
                         "minutes": (r["cut_minutes"] or 0) if r["program_no"] else None,
                         "tools": "; ".join((r["tools"] or "").splitlines())})
        self.t_progs.set_rows(rows)
        jobs = []
        for r in self.db.q("""SELECT j.*, m.name AS machine FROM production_jobs j LEFT JOIN machines m
                              ON m.id=j.machine_id WHERE j.order_id=? ORDER BY j.planned_start IS NULL,
                              j.planned_start, j.seq""", (self.order_id,)):
            d = dict(r)
            d["status_name"] = JOB_STATUSES.get(d["status"], d["status"])
            jobs.append(d)
        self.t_jobs.set_rows(jobs)
        prog = order_progress(self.db, self.order_id) if jobs else None
        self.r_progress.setValue(int(prog["percent"]) if prog else 0)
        self.r_progress.setVisible(bool(jobs))
        mats = order_materials(self.db, self.order_id)
        if mats:
            ms = order_material_status(self.db, self.order_id)
            miss = {m["item_id"]: m for m in ms["missing"]}
            for m in mats:
                mm = miss.get(m["item_id"])
                m["expected"] = mm["expected_date"] if mm else None
                m["po"] = ("Có" if mm["has_po"] else "Chưa") if mm else ""
            self.r_mat_lb.setText("✓ Vật tư đã đủ." if ms["ready"] else
                                  f"⚠ Còn thiếu {len(ms['missing'])} mã vật tư — dự kiến về đủ "
                                  f"{fmt_dt(ms['expected_date'])}. Theo dõi ở trang Mua hàng & Kho.")
            self.r_mat_lb.setStyleSheet("color:%s;font-weight:600;" % ("#15803d" if ms["ready"] else "#b45309"))
        else:
            self.r_mat_lb.setText("Chưa lập nhu cầu vật tư (sẽ tự lập khi duyệt bản vẽ).")
            self.r_mat_lb.setStyleSheet("color:#6b7280;")
        self.t_mats.set_rows(mats)

    # ------------------------------------------------------------------ tab Giao hàng
    def _build_delivery(self) -> QWidget:
        w = QWidget()
        h = QHBoxLayout(w)
        gd = QGroupBox("Giao hàng")
        dv = QVBoxLayout(gd)
        self.dl_hint = hint("")
        dv.addWidget(self.dl_hint)
        bh = QHBoxLayout()
        self.b_deliver = _btn("Giao hàng && in phiếu...", "primary")
        self.b_deliver.clicked.connect(self.deliver_clicked)
        self.b_open_dn = _btn("Mở phiếu đã chọn")
        self.b_open_dn.clicked.connect(self._open_delivery_pdf)
        bh.addWidget(self.b_deliver)
        bh.addWidget(self.b_open_dn)
        bh.addStretch(1)
        dv.addLayout(bh)
        self.t_deliv = make_table([("code", "Số phiếu"), ("delivered_at", "Ngày giao", fmt_dt), ("qty", "SL"),
                                  ("receiver", "Người nhận"), ("note", "Ghi chú")])
        self.t_deliv.doubleClicked.connect(lambda _: self._open_delivery_pdf())
        dv.addWidget(self.t_deliv, 1)
        h.addWidget(gd, 1)
        gp = QGroupBox("Thanh toán && công nợ")
        pv = QVBoxLayout(gp)
        kh = QHBoxLayout()
        self.pk: dict[str, QLabel] = {}
        for k, t in (("amount", "Giá trị đơn"), ("paid", "Đã thanh toán"), ("remaining", "Còn phải thu")):
            fr, val = kpi(t)
            self.pk[k] = val
            kh.addWidget(fr)
        pv.addLayout(kh)
        pf = QFormLayout()
        self.pay_amount = _money_spin()
        self.pay_date = QDateEdit(QDate.currentDate())
        self.pay_date.setCalendarPopup(True)
        self.pay_date.setDisplayFormat("dd/MM/yyyy")
        self.pay_note = QLineEdit()
        self.pay_note.setPlaceholderText("VD: chuyển khoản đợt 1")
        pf.addRow("Số tiền", self.pay_amount)
        pf.addRow("Ngày", self.pay_date)
        pf.addRow("Ghi chú", self.pay_note)
        self.b_pay = _btn("Ghi nhận thanh toán", "primary")
        self.b_pay.clicked.connect(self.record_payment)
        pf.addRow(self.b_pay)
        pv.addLayout(pf)
        self.t_pay = make_table([("paid_at", "Ngày", lambda v: fmt_dt(v, False)), ("amount", "Số tiền", money),
                                ("note", "Ghi chú")])
        pv.addWidget(self.t_pay, 1)
        h.addWidget(gp, 1)
        return w

    def deliver_clicked(self) -> None:
        remaining = int(self.o["quantity"]) - int(self.o.get("delivered_qty") or 0)
        dlg = DeliverDialog(remaining, self)
        if dlg.exec() == QDialog.Accepted:
            self.do_deliver(dlg.qty.value(), dlg.receiver.text().strip(), dlg.note.text().strip())

    def do_deliver(self, qty: int, receiver: str = "", note: str = "") -> Optional[Path]:
        try:
            _, pdf = busy(lambda: W.deliver(self.db, self.order_id, qty, receiver=receiver, note=note))
        except Exception as e:  # noqa: BLE001
            error_box(self, "Không giao hàng được", e)
            return None
        from ..documents.pdf import open_file
        open_file(pdf)
        self.reload(emit=True)
        return pdf

    def _open_delivery_pdf(self) -> None:
        r = self.t_deliv.selected_row()
        if r:
            _open(r.get("pdf_path"), self)

    def record_payment(self) -> None:
        amt = self.pay_amount.value()
        if amt <= 0:
            error_box(self, "Thiếu số tiền", "Hãy nhập số tiền khách đã thanh toán.")
            return
        try:
            O.record_payment(self.db, self.order_id, amt, self.pay_date.date().toString("yyyy-MM-dd"),
                             self.pay_note.text().strip())
        except Exception as e:  # noqa: BLE001
            error_box(self, "Không ghi nhận được", e)
            return
        self.pay_amount.setValue(0)
        self.pay_note.clear()
        self.reload(emit=True)

    def _refresh_delivery(self) -> None:
        st = self.o.get("status")
        done, q = int(self.o.get("delivered_qty") or 0), int(self.o.get("quantity") or 0)
        if st == "waiting_delivery":
            self.dl_hint.setText(f"Đã giao <b>{done}/{q}</b> bộ. Hàng đã sẵn sàng — bấm <b>Giao hàng &amp; in phiếu</b>.")
        elif st == "delivered":
            self.dl_hint.setText(f"✓ Đã giao đủ {done}/{q} bộ.")
        else:
            self.dl_hint.setText(f"Đã giao {done}/{q} bộ. Nút giao hàng bật khi đơn ở trạng thái "
                                 "<b>Chờ giao hàng</b> (đã lắp ráp và kiểm tra xong).")
        self.t_deliv.set_rows(O.deliveries(self.db, self.order_id))
        bal = O.order_balance(self.db, self.order_id)
        for k, lb in self.pk.items():
            lb.setText(money(bal[k]))
        self.pk["remaining"].setStyleSheet("font-size:17px;font-weight:700;color:%s;"
                                           % ("#b91c1c" if bal["remaining"] > 0 else "#15803d"))
        self.t_pay.set_rows([dict(r) for r in self.db.q("SELECT * FROM payments WHERE order_id=? ORDER BY paid_at",
                                                        (self.order_id,))])

    # ------------------------------------------------------------------ nạp lại & trạng thái nút
    def reload(self, emit: bool = False) -> None:
        try:
            self.o = O.get_order(self.db, self.order_id)
        except KeyError as e:
            error_box(self, "Không tìm thấy đơn hàng", e)
            return
        self.board = W.load_board(self.db, self.order_id)
        self.ld = O.latest_design(self.db, self.order_id)
        o = self.o
        self.setWindowTitle(f"Đơn hàng {o['code']} — {o['customer_name']}")
        self.title_lb.setText(f"{o['code']}  ·  {o['customer_name']}")
        self.sub_lb.setText(f"{o['jig_type_name']} × {o['quantity']} bộ"
                            + (f"  ·  Bảng mạch: {o['board_name']}" if o.get("board_name") else "")
                            + (f"  ·  Hạn giao: {fmt_dt(o['due_date'])}" if o.get("due_date") else ""))
        self.steps.set_status(o["status"])
        # tab thông tin
        self.i_code.setText(o["code"])
        cust = o["customer_name"] or ""
        extra = " · ".join(x for x in (o.get("customer_contact"), o.get("customer_phone")) if x)
        self.i_customer.setText(cust + (f"  ({extra})" if extra else ""))
        self.i_status.setText(o["status_name"])
        self.i_jig.setCurrentIndex(max(0, self.i_jig.findData(o["jig_type"])))
        self.i_qty.setValue(int(o["quantity"]))
        self.i_board.setText(o.get("board_name") or "")
        self.i_price.setValue(float(o.get("unit_price") or 0))
        self.i_req.set_value(o.get("requested_date"))
        self.i_prom.set_value(o.get("promised_date"))
        self.i_notes.setPlainText(o.get("notes") or "")
        self.t_hist.set_rows(list(reversed(O.order_history(self.db, self.order_id))))
        files = O.order_files(self.db, self.order_id)
        for f in files:
            f["kind_name"] = FILE_KINDS.get(f["kind"], f["kind"])
        self.t_files.set_rows(files)
        if o.get("unit_price"):
            self.q_price.setValue(float(o["unit_price"]))
        self._load_delivery()
        if o.get("promised_date"):
            self.q_prom.set_value(o["promised_date"])
        for fn in (self._refresh_board, self._refresh_design, self._refresh_quote, self._refresh_release,
                   self._refresh_delivery):
            try:
                fn()
            except Exception as e:  # noqa: BLE001  — một tab lỗi không làm hỏng cả cửa sổ
                error_box(self, "Lỗi hiển thị", e)
        self._update_next()
        self.update_states()
        if emit:
            self.changed.emit(self.order_id)

    def _update_next(self) -> None:
        o, st = self.o, self.o.get("status")
        need = len(getattr(self, "_need_refs", ()))
        if st == "cancelled":
            txt, tab = "Đơn hàng đã hủy.", TAB_INFO
        elif not self.board:
            txt, tab = "Nạp file Gerber / Pick&amp;Place / BOM của khách để phân tích bảng mạch.", TAB_BOARD
        elif need and st in EDITABLE_BOARD:
            txt, tab = f"Xác nhận kích thước {need} linh kiện chưa rõ (thư viện sẽ tự học).", TAB_BOARD
        elif st == "quoting" and not self.ld:
            txt, tab = "Tạo thiết kế sơ bộ (bản vẽ nội bộ để báo giá).", TAB_DESIGN
        elif st == "quoting" and not self.estimate:
            txt, tab = "Ước tính thời gian, giá và ngày giao; xuất báo giá PDF gửi khách.", TAB_QUOTE
        elif st == "quoting":
            txt, tab = "Gửi báo giá cho khách. Khi khách đồng ý: bấm <b>KHÁCH ĐÃ ĐẶT HÀNG</b>.", TAB_QUOTE
        elif st == "design_review":
            txt, tab = "Gửi bản vẽ sơ bộ cho khách duyệt; khách đồng ý → <b>DUYỆT BẢN VẼ → Phát lệnh sản xuất</b>.", \
                TAB_RELEASE
        elif st in ("machining", "assembly"):
            txt, tab = f"Đang sản xuất ({o['status_name'].lower()}). Theo dõi tiến độ ở tab 5 hoặc trang Sản xuất.", \
                TAB_RELEASE
        elif st == "waiting_delivery":
            txt, tab = "Hàng đã xong — giao hàng và in phiếu giao.", TAB_DELIVERY
        else:
            bal = O.order_balance(self.db, self.order_id)
            txt = "Đơn đã giao xong." + (f" Còn phải thu {money(bal['remaining'])}." if bal["remaining"] > 0 else "")
            tab = TAB_DELIVERY
        self.next_lb.setText(f"<b>Bước tiếp theo:</b> {txt}")
        self._next_tab = tab
        self.next_btn.setVisible(st != "cancelled")

    def update_states(self) -> None:
        st = self.o.get("status")
        b = self._busy
        ed = st in EDITABLE_BOARD
        has_board, has_design = self.board is not None, self.ld is not None
        live = st not in ("cancelled", "delivered")
        self.b_import.setEnabled(not b and ed)
        self.b_photo.setEnabled(not b and st != "cancelled")
        self.b_dims.setEnabled(not b and ed and has_board)
        self.b_align.setEnabled(not b and st != "cancelled" and has_board)
        self.b_design.setEnabled(not b and ed and has_board)
        self.b_defaults.setEnabled(not b and ed)
        self.b_estimate.setEnabled(not b and live and has_design)
        self.b_quote_pdf.setEnabled(not b and st != "cancelled" and self.estimate is not None)
        self.b_use_sugg.setEnabled(self.estimate is not None)
        self.b_confirm.setEnabled(not b and st == "quoting" and has_board)
        self.b_approve.setEnabled(not b and st == "design_review" and has_design)
        self.b_revise.setEnabled(not b and st == "design_review")
        odir = O.order_dir(self.db, self.order_id)
        self.b_dxf.setEnabled(any((odir / "dxf").glob("*")) if (odir / "dxf").is_dir() else False)
        self.b_nc.setEnabled(any((odir / "cnc").glob("*")) if (odir / "cnc").is_dir() else False)
        self.b_rpdf.setEnabled(bool(self.ld and self.ld[0].get("drawing_pdf")))
        self.b_deliver.setEnabled(not b and st == "waiting_delivery")
        self.b_pay.setEnabled(not b and st != "cancelled")
        self.b_save_info.setEnabled(not b and st != "cancelled")
        self.i_jig.setEnabled(st == "quoting")
        if not has_board:
            self.q_hint.setText("Cần nạp file bảng mạch và tạo thiết kế sơ bộ trước.")
        elif not has_design:
            self.q_hint.setText("Cần tạo thiết kế sơ bộ (tab 3) trước khi ước tính.")
        else:
            self.q_hint.setText("Phần mềm chạy CAM thật trên thiết kế mới nhất và xếp vào hàng đợi máy hiện tại "
                                "để tính ngày có thể giao.")
        self.tabs.setTabEnabled(TAB_RELEASE, True)

    def _set_busy(self, on: bool, label: str) -> None:
        self._busy = on
        self.busy_bar.setVisible(on)
        if on:
            self.next_lb.setText(f"<b>⏳ {label}</b>")
            self.next_btn.hide()
        if self.o:
            if not on:
                self._update_next()
            self.update_states()

    def closeEvent(self, e):  # noqa: N802
        if self.is_busy():
            error_box(self, "Đang xử lý", "Phần mềm đang xử lý, vui lòng chờ xong rồi đóng cửa sổ.")
            e.ignore()
            return
        super().closeEvent(e)
