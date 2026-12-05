"""Trang Cài đặt: thông tin công ty, lịch làm việc & chi phí, bản vẽ & kiểm tra thiết kế, máy CNC, dao cụ,
vật liệu.

Ngoài ra module này cung cấp `RecordDialog` — hộp thoại nhập/sửa một bản ghi dựng từ danh sách
trường (dùng lại ở trang Mua hàng cho vật tư và nhà cung cấp).
"""
from __future__ import annotations

import re
from datetime import date
from typing import Any, Callable, Optional, Sequence

from PySide6.QtCore import QDate, QLocale, Qt
from PySide6.QtWidgets import (QAbstractSpinBox, QCheckBox, QComboBox, QDateEdit, QDialog, QDialogButtonBox,
                               QDoubleSpinBox, QFormLayout, QFrame, QGridLayout, QGroupBox, QHBoxLayout, QLabel,
                               QLineEdit, QListWidget, QMessageBox, QPushButton, QScrollArea, QSpinBox,
                               QTabWidget, QVBoxLayout, QWidget)

from ..db import Database
from .common import confirm, error_box, info_box, money

# --------------------------------------------------------------------------- hộp thoại bản ghi chung
# Field: (key, nhãn, kiểu, tùy chọn)
#   kiểu: "text" | "int" | "float" | "money" | "bool" | "choice" | "multiline"
#   tùy chọn: dict(min, max, decimals, step, suffix, choices=[(giá trị, nhãn)], required, editable)
Field = tuple
VN_LOCALE = QLocale(QLocale.Vietnamese, QLocale.Vietnam)


def _num_widget(kind: str, opt: dict) -> QAbstractSpinBox:
    if kind == "int":
        w = QSpinBox()
        w.setRange(int(opt.get("min", 0)), int(opt.get("max", 1_000_000_000)))
        w.setSingleStep(int(opt.get("step", 1)))
    else:
        w = QDoubleSpinBox()
        w.setDecimals(int(opt.get("decimals", 0 if kind == "money" else 3)))
        w.setRange(float(opt.get("min", 0)), float(opt.get("max", 1e12)))
        w.setSingleStep(float(opt.get("step", 1000 if kind == "money" else 1)))
        if kind == "money":
            w.setGroupSeparatorShown(True)
    if opt.get("suffix"):
        w.setSuffix(opt["suffix"])
    w.setLocale(VN_LOCALE)
    w.setMaximumWidth(260)
    w.setMinimumWidth(160)
    w.setAlignment(Qt.AlignRight)
    return w


class RecordDialog(QDialog):
    """Hộp thoại nhập liệu cho một bản ghi. `values()` trả dict key -> giá trị đã chuẩn hóa."""

    def __init__(self, title: str, fields: Sequence[Field], data: Optional[dict] = None, parent=None,
                 validator: Optional[Callable[[dict], Optional[str]]] = None, note: str = ""):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(460)
        self.fields = list(fields)
        self.validator = validator
        self.widgets: dict[str, QWidget] = {}
        lay = QVBoxLayout(self)
        if note:
            lb = QLabel(note)
            lb.setWordWrap(True)
            lb.setStyleSheet("color:#555;")
            lay.addWidget(lb)
        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignRight)
        lay.addLayout(form)
        data = data or {}
        for f in self.fields:
            key, label, kind = f[0], f[1], f[2]
            opt = f[3] if len(f) > 3 else {}
            v = data.get(key, opt.get("default"))
            if kind in ("int", "float", "money"):
                w = _num_widget(kind, opt)
                try:
                    w.setValue(int(v) if kind == "int" else float(v))  # type: ignore[union-attr]
                except (TypeError, ValueError):
                    pass
            elif kind == "bool":
                w = QCheckBox()
                w.setChecked(bool(int(v)) if v not in (None, "") else bool(opt.get("default", False)))
            elif kind == "choice":
                w = QComboBox()
                w.setEditable(bool(opt.get("editable", False)))
                for val, lab in opt.get("choices", []):
                    w.addItem(lab, val)
                i = w.findData(v)
                if i >= 0:
                    w.setCurrentIndex(i)
                elif v not in (None, "") and w.isEditable():
                    w.setEditText(str(v))
            else:
                w = QLineEdit("" if v is None else str(v))
                w.setMinimumWidth(280)
            self.widgets[key] = w
            form.addRow(label + (" *" if opt.get("required") else "") + ":", w)
        bb = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Save).setText("Lưu")
        bb.button(QDialogButtonBox.Cancel).setText("Hủy")
        bb.accepted.connect(self._accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def set_value(self, key: str, value: Any) -> None:
        w = self.widgets[key]
        if isinstance(w, (QSpinBox, QDoubleSpinBox)):
            w.setValue(value)
        elif isinstance(w, QCheckBox):
            w.setChecked(bool(value))
        elif isinstance(w, QComboBox):
            i = w.findData(value)
            if i >= 0:
                w.setCurrentIndex(i)
            elif w.isEditable():
                w.setEditText(str(value))
        else:
            w.setText(str(value))  # type: ignore[union-attr]

    def values(self) -> dict:
        out: dict[str, Any] = {}
        for f in self.fields:
            key, kind = f[0], f[2]
            w = self.widgets[key]
            if kind == "int":
                out[key] = int(w.value())  # type: ignore[union-attr]
            elif kind in ("float", "money"):
                out[key] = float(w.value())  # type: ignore[union-attr]
                opt = f[3] if len(f) > 3 else {}
                if opt.get("zero_none") and out[key] == 0:
                    out[key] = None
            elif kind == "bool":
                out[key] = 1 if w.isChecked() else 0  # type: ignore[union-attr]
            elif kind == "choice":
                d = w.currentData()  # type: ignore[union-attr]
                txt = w.currentText()  # type: ignore[union-attr]
                if w.isEditable() and (d is None or w.itemText(w.currentIndex()) != txt):  # type: ignore
                    d = txt.strip()
                out[key] = d
            else:
                out[key] = w.text().strip()  # type: ignore[union-attr]
        return out

    def check(self) -> Optional[str]:
        vals = self.values()
        for f in self.fields:
            opt = f[3] if len(f) > 3 else {}
            if opt.get("required") and vals.get(f[0]) in (None, ""):
                return f"Chưa nhập «{f[1]}»"
        return self.validator(vals) if self.validator else None

    def _accept(self) -> None:
        err = self.check()
        if err:
            QMessageBox.warning(self, "Dữ liệu chưa hợp lệ", err)
            return
        self.accept()


def ask_record(parent, title: str, fields: Sequence[Field], data: Optional[dict] = None,
               validator=None, note: str = "") -> Optional[dict]:
    """Mở RecordDialog, trả dict giá trị nếu người dùng bấm Lưu (None nếu hủy)."""
    dlg = RecordDialog(title, fields, data, parent, validator, note)
    if dlg.exec() == QDialog.Accepted:
        return dlg.values()
    return None


def _btn(text: str, slot, primary: bool = False) -> QPushButton:
    b = QPushButton(text)
    b.clicked.connect(slot)
    b.setMinimumHeight(32)
    if primary:
        b.setStyleSheet("QPushButton{font-weight:600;}")
    return b


def _num_text(v: Any) -> str:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return "" if v is None else str(v)
    return f"{f:g}"


# --------------------------------------------------------------------------- bảng danh mục (máy/dao/vật liệu)
class CrudTab(QWidget):
    """Bảng 1 bảng DB + Thêm/Sửa/Xóa qua RecordDialog."""

    def __init__(self, db: Database, table: str, columns: Sequence[tuple], fields: Sequence[Field],
                 order_by: str, title: str, note: str = "", parent=None,
                 can_delete: Optional[Callable[[dict], Optional[str]]] = None,
                 validator: Optional[Callable[[dict, Optional[dict]], Optional[str]]] = None,
                 mark_verified: bool = False, extra: Sequence[tuple[str, Callable]] = ()):
        super().__init__(parent)
        self.db, self.table, self.fields, self.order_by, self.title = db, table, fields, order_by, title
        self.can_delete, self.validator = can_delete, validator
        self.mark_verified = mark_verified   # sửa/thêm = người dùng đã nhập số thật
        lay = QVBoxLayout(self)
        if note:
            lb = QLabel(note)
            lb.setWordWrap(True)
            lb.setStyleSheet("color:#7c2d12; background:#fff7ed; padding:6px; border-radius:4px;")
            lay.addWidget(lb)
        bar = QHBoxLayout()
        bar.addWidget(_btn("Thêm mới", self.add, True))
        bar.addWidget(_btn("Sửa", self.edit))
        bar.addWidget(_btn("Xóa", self.delete))
        for text, slot in extra:
            bar.addWidget(_btn(text, slot))
        bar.addStretch(1)
        hint = QLabel("Nhấp đúp vào dòng để sửa. Dữ liệu được lưu ngay khi bấm «Lưu» trong hộp thoại.")
        hint.setStyleSheet("color:#666;")
        bar.addWidget(hint)
        lay.addLayout(bar)
        from .page_production import ColorTable
        self.table_view = ColorTable(columns)
        self.table_view.doubleClicked.connect(lambda *_: self.edit())
        lay.addWidget(self.table_view, 1)

    def refresh(self) -> None:
        self.table_view.set_rows(dict(r) for r in self.db.q(f"SELECT * FROM {self.table} ORDER BY {self.order_by}"))

    def _validate(self, old: Optional[dict]):
        if not self.validator:
            return None
        return lambda vals: self.validator(vals, old)

    def add(self, values: Optional[dict] = None) -> Optional[int]:
        vals = values if isinstance(values, dict) else ask_record(
            self, f"Thêm {self.title}", self.fields, None, self._validate(None))
        if not vals:
            return None
        if self.mark_verified:
            vals = {**vals, "verified": 1}
        try:
            rid = self.db.insert(self.table, **vals)
        except Exception as e:  # noqa: BLE001
            error_box(self, "Không lưu được", e)
            return None
        self.refresh()
        return rid

    def edit(self, values: Optional[dict] = None) -> bool:
        row = self.table_view.selected_row()
        if not row:
            info_box(self, self.title, f"Chọn một dòng {self.title} để sửa.")
            return False
        vals = values if isinstance(values, dict) else ask_record(
            self, f"Sửa {self.title}", self.fields, row, self._validate(row))
        if not vals:
            return False
        if self.mark_verified:
            vals = {**vals, "verified": 1}
        try:
            self.db.update(self.table, row["id"], **vals)
        except Exception as e:  # noqa: BLE001
            error_box(self, "Không lưu được", e)
            return False
        self.refresh()
        return True

    def delete(self) -> bool:
        row = self.table_view.selected_row()
        if not row:
            info_box(self, self.title, f"Chọn một dòng {self.title} để xóa.")
            return False
        if self.can_delete:
            why = self.can_delete(row)
            if why:
                QMessageBox.warning(self, "Không thể xóa", why)
                return False
        name = row.get("name") or row.get("id")
        if not confirm(self, "Xác nhận xóa", f"Xóa {self.title} «{name}»?"):
            return False
        try:
            self.db.x(f"DELETE FROM {self.table} WHERE id=?", (row["id"],))
        except Exception as e:  # noqa: BLE001
            error_box(self, "Không xóa được", e)
            return False
        self.refresh()
        return True


MACHINE_KINDS = [("cnc_mill", "Phay CNC"), ("lathe", "Tiện"), ("assembly", "Lắp ráp"), ("manual", "Máy thường")]
CONTROLLERS = [("Fanuc", "Fanuc"), ("Mitsubishi", "Mitsubishi"), ("", "(không)")]
TOOL_KINDS = [("endmill", "Dao phay ngón"), ("drill", "Mũi khoan"), ("spot", "Mũi khoan tâm"),
              ("chamfer", "Dao vát mép"), ("reamer", "Mũi doa"), ("facemill", "Dao phay mặt")]
MAT_CATS = [("plate", "Tấm"), ("bar", "Thanh / cây")]
_KIND_NAME = dict(MACHINE_KINDS)
_TOOL_NAME = dict(TOOL_KINDS)
_MATCAT_NAME = dict(MAT_CATS)


def _yes(v: Any) -> str:
    return "Có" if v else "Không"


def _verified(v: Any) -> str:
    return "Số thật" if v else "⚠ GIẢ ĐỊNH"


# --------------------------------------------------------------------------- trang
WEEKDAYS = ["T2", "T3", "T4", "T5", "T6", "T7", "CN"]
COMPANY_FIELDS = [("company_name", "Tên công ty"), ("company_address", "Địa chỉ"),
                  ("company_phone", "Điện thoại"), ("company_tax_code", "Mã số thuế"),
                  ("company_email", "Email"), ("company_bank", "Tài khoản ngân hàng"),
                  ("drawing_tech_notes", "Yêu cầu kỹ thuật trên bản vẽ (rỗng = mặc định)")]
PREFIX_RE = re.compile(r"^[A-Za-z0-9_]{1,8}$")


class SettingsPage(QWidget):
    def __init__(self, db: Database, parent=None):
        super().__init__(parent)
        self.db = db
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 12)
        title = QLabel("Cài đặt")
        title.setStyleSheet("font-size:20px; font-weight:700;")
        lay.addWidget(title)
        self.tabs = QTabWidget()
        lay.addWidget(self.tabs, 1)
        self.tabs.addTab(self._build_company(), "Công ty")
        self.tabs.addTab(self._build_calendar(), "Lịch làm việc && chi phí")
        self.tabs.addTab(self._build_drawing(), "Bản vẽ && kiểm tra thiết kế")

        self.machines_tab = CrudTab(
            db, "machines",
            [("name", "Tên máy"), ("kind", "Loại", lambda v: _KIND_NAME.get(v, v or "")),
             ("controller", "Bộ điều khiển"), ("travel_x", "Hành trình X", _num_text),
             ("travel_y", "Hành trình Y", _num_text), ("travel_z", "Hành trình Z", _num_text),
             ("max_rpm", "Trục chính max (v/ph)", _num_text), ("tool_slots", "Số ổ dao"),
             ("g54_x", "G54 X", _num_text), ("g54_y", "G54 Y", _num_text), ("g54_z", "G54 Z", _num_text),
             ("hourly_cost", "Chi phí/giờ", money), ("verified", "Số liệu", _verified),
             ("active", "Đang hoạt động", _yes), ("notes", "Ghi chú")],
            [("name", "Tên máy", "text", {"required": True}),
             ("kind", "Loại", "choice", {"choices": MACHINE_KINDS}),
             ("controller", "Bộ điều khiển", "choice", {"choices": CONTROLLERS, "editable": True}),
             ("travel_x", "Hành trình X", "float", {"max": 5000, "decimals": 0, "suffix": " mm"}),
             ("travel_y", "Hành trình Y", "float", {"max": 5000, "decimals": 0, "suffix": " mm"}),
             ("travel_z", "Hành trình Z", "float", {"max": 2000, "decimals": 0, "suffix": " mm"}),
             ("max_rpm", "Tốc độ trục chính max", "float", {"max": 100000, "decimals": 0, "step": 500,
                                                            "suffix": " v/ph"}),
             ("tool_slots", "Số ổ dao", "int", {"max": 200}),
             ("g54_x", "Tọa độ máy gốc G54 X", "float", {"min": -5000, "max": 5000, "decimals": 3,
                                                        "suffix": " mm", "zero_none": True}),
             ("g54_y", "Tọa độ máy gốc G54 Y", "float", {"min": -5000, "max": 5000, "decimals": 3,
                                                        "suffix": " mm", "zero_none": True}),
             ("g54_z", "Tọa độ máy gốc G54 Z", "float", {"min": -5000, "max": 5000, "decimals": 3,
                                                        "suffix": " mm", "zero_none": True}),
             ("hourly_cost", "Chi phí máy / giờ", "money", {"suffix": " đ", "default": 150000}),
             ("active", "Đang hoạt động", "bool", {"default": True}),
             ("notes", "Ghi chú", "text")],
            "id", "máy",
            note="Máy loại «Phay CNC» được dùng để xếp lịch gia công; máy loại «Lắp ráp» dùng cho tổ lắp ráp/QC. "
                 "Máy ngừng hoạt động sẽ không được xếp việc. Tọa độ máy G54 (đọc ở OFFSET > WORK, thường là số âm) "
                 "dùng để kiểm tra chương trình có vượt hành trình không; để 0 nếu chưa đo.",
            can_delete=self._machine_can_delete, validator=self._machine_validate, mark_verified=True)
        self.tabs.addTab(self.machines_tab, "Máy CNC")

        self.tools_tab = CrudTab(
            db, "tools",
            [("t_no", "Số T"), ("name", "Tên dao"), ("kind", "Loại", lambda v: _TOOL_NAME.get(v, v or "")),
             ("diameter", "Đường kính (mm)", _num_text), ("flutes", "Số me"),
             ("flute_length", "Chiều dài lưỡi (mm)", _num_text), ("stickout", "Nhô (mm)", _num_text),
             ("holder_d", "Đầu kẹp D", _num_text), ("h_no", "H", lambda v: v or "=T"),
             ("d_no", "D", lambda v: v or "=T"), ("h_offset", "Bù H máy", _num_text),
             ("d_offset", "Bù D máy", _num_text), ("synced_at", "Đồng bộ lúc", lambda v: (v or "")[:16]),
             ("tool_material", "Vật liệu dao"), ("active", "Hoạt động", _yes)],
            [("t_no", "Số T (ổ dao)", "int", {"min": 1, "max": 999, "default": 1}),
             ("name", "Tên dao", "text", {"required": True}),
             ("kind", "Loại", "choice", {"choices": TOOL_KINDS}),
             ("diameter", "Đường kính", "float", {"min": 0.1, "max": 100, "decimals": 2, "step": 0.5,
                                                  "suffix": " mm", "default": 6}),
             ("flutes", "Số me", "int", {"min": 1, "max": 12, "default": 2}),
             ("flute_length", "Chiều dài lưỡi", "float", {"min": 0.5, "max": 300, "decimals": 1,
                                                          "suffix": " mm", "default": 20}),
             ("stickout", "Chiều dài nhô khỏi đầu kẹp", "float", {"max": 300, "decimals": 1,
                                                                  "suffix": " mm", "default": 30}),
             ("holder_d", "Đường kính đầu kẹp / đai ốc", "float", {"max": 200, "decimals": 1,
                                                                   "suffix": " mm", "default": 32}),
             ("h_no", "Số bù H (0 = theo T)", "int", {"max": 999}),
             ("d_no", "Số bù D (0 = theo T)", "int", {"max": 999}),
             ("h_offset", "Giá trị bù H trên máy", "float", {"min": -1000, "max": 1000, "decimals": 4,
                                                             "suffix": " mm"}),
             ("d_offset", "Giá trị bù D trên máy", "float", {"min": -100, "max": 100, "decimals": 4,
                                                             "suffix": " mm"}),
             ("tool_material", "Vật liệu dao", "choice",
              {"choices": [("carbide", "Carbide (hợp kim)"), ("hss", "HSS (thép gió)")], "editable": True}),
             ("active", "Hoạt động", "bool", {"default": True})],
            "t_no, id", "dao",
            note="Số T phải khớp với ổ dao trên máy. Chương trình CNC gọi dao theo số T (T.. M06) và G43 H... "
                 "Chiều dài nhô + đầu kẹp dùng kiểm tra va chạm. Đồng bộ bù dao: trên máy PUNCH bảng OFFSET ra "
                 "thẻ nhớ rồi «Nhập bù dao từ máy»; hoặc «Xuất chương trình bù dao» để nạp lên máy.",
            validator=self._tool_validate,
            extra=[("Nhập bù dao từ máy...", self.import_offsets),
                   ("Xuất chương trình bù dao (G10)...", self.export_offsets)])
        self.tabs.addTab(self.tools_tab, "Dao cụ")

        self.materials_tab = CrudTab(
            db, "materials",
            [("name", "Tên vật liệu"), ("category", "Nhóm", lambda v: _MATCAT_NAME.get(v, v or "")),
             ("vc", "vc (m/phút)", _num_text), ("fz", "fz (mm/răng)", _num_text),
             ("ap_factor", "ap (×D)", _num_text), ("price_per_dm3", "Giá phôi / dm³", money),
             ("density", "Khối lượng riêng (g/cm³)", _num_text), ("max_temp", "Nhiệt độ max (°C)", _num_text),
             ("verified", "Số liệu", _verified), ("notes", "Ghi chú")],
            [("name", "Tên vật liệu", "text", {"required": True}),
             ("category", "Nhóm", "choice", {"choices": MAT_CATS}),
             ("vc", "Tốc độ cắt vc", "float", {"min": 1, "max": 2000, "decimals": 0, "suffix": " m/phút",
                                                "default": 200}),
             ("fz", "Lượng chạy dao fz (dao D6)", "float", {"min": 0.001, "max": 1, "decimals": 3, "step": 0.005,
                                                             "suffix": " mm/răng", "default": 0.03}),
             ("ap_factor", "Hệ số chiều sâu cắt ap", "float", {"min": 0.05, "max": 3, "decimals": 2, "step": 0.05,
                                                                "suffix": " × D", "default": 0.5}),
             ("price_per_dm3", "Giá phôi", "money", {"suffix": " đ/dm³"}),
             ("density", "Khối lượng riêng", "float", {"min": 0.1, "max": 25, "decimals": 2, "step": 0.1,
                                                       "suffix": " g/cm³", "default": 1.9}),
             ("max_temp", "Nhiệt độ làm việc tối đa", "float", {"max": 2000, "decimals": 0, "suffix": " °C",
                                                                         "zero_none": True}),
             ("notes", "Ghi chú", "text")],
            "name", "vật liệu",
            note="Thông số cắt dùng cho dao carbide; phần mềm tự quy đổi theo đường kính dao. "
                 "Giá phôi dùng để tính giá vốn khi báo giá. Dòng «⚠ GIẢ ĐỊNH» là số mẫu lúc cài đặt — "
                 "sửa thành số thật (hoặc nhập từ Excel) để báo giá chính xác.",
            validator=self._material_validate, mark_verified=True,
            extra=[("Xuất bảng giá Excel...", self.export_prices),
                           ("Nhập bảng giá từ Excel/CSV...", self.import_prices)])
        self.tabs.addTab(self.materials_tab, "Vật liệu")
        from .page_datasafety import DataSafetyTab
        self.data_tab = DataSafetyTab(db, self)
        self.tabs.addTab(self.data_tab, "Dữ liệu && sao lưu")
        self.tabs.addTab(self._build_post(), "Post Fanuc && an toàn CAM")
        self.tabs.addTab(self._build_factors(), "Giờ thực tế && hệ số")
        from .page_users import UsersTab
        self.users_tab = UsersTab(db, self)
        self.tabs.addTab(self.users_tab, "Người dùng && dữ liệu dùng chung")
        self._apply_permissions()
        self.refresh()

    def _apply_permissions(self) -> None:
        """Thiết kế / CNC: chỉ thấy các tab kỹ thuật (máy, dao, vật liệu, bản vẽ, post)."""
        from ..auth import can
        hide = []
        if not can(self.db, "settings.company"):
            hide += ["Công ty", "Lịch làm việc && chi phí", "Giờ thực tế && hệ số"]
        if not can(self.db, "admin"):
            hide += ["Dữ liệu && sao lưu"]
        for i in reversed(range(self.tabs.count())):
            if self.tabs.tabText(i) in hide:
                self.tabs.removeTab(i)

    # ------------------------------------------------------------------ tab Công ty
    def _build_company(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        box = QGroupBox("Thông tin in trên báo giá, đơn mua hàng, phiếu giao hàng")
        form = QFormLayout(box)
        form.setLabelAlignment(Qt.AlignRight)
        self.company_edits: dict[str, QLineEdit] = {}
        for key, label in COMPANY_FIELDS:
            e = QLineEdit()
            e.setMinimumWidth(420)
            self.company_edits[key] = e
            form.addRow(label + ":", e)
        lay.addWidget(box)
        bar = QHBoxLayout()
        bar.addStretch(1)
        bar.addWidget(_btn("Lưu thông tin công ty", self.save_company, True))
        lay.addLayout(bar)
        lay.addStretch(1)
        return w

    def save_company(self) -> bool:
        name = self.company_edits["company_name"].text().strip()
        if not name:
            QMessageBox.warning(self, "Thiếu thông tin", "Chưa nhập tên công ty.")
            return False
        email = self.company_edits["company_email"].text().strip()
        if email and not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email):
            QMessageBox.warning(self, "Dữ liệu chưa hợp lệ", "Email không đúng định dạng.")
            return False
        for key, e in self.company_edits.items():
            self.db.set_setting(key, e.text().strip())
        info_box(self, "Đã lưu", "Đã lưu thông tin công ty.")
        return True

    # ------------------------------------------------------------------ tab Bản vẽ & DFM
    DFM_SPINS = [  # key, nhãn, min, max, số lẻ, bước, đơn vị
        ("dfm_min_wall", "Thành tối thiểu giữa 2 hốc", 0.1, 20, 2, 0.1, " mm"),
        ("dfm_min_floor", "Đáy hốc còn lại tối thiểu", 0.1, 20, 2, 0.1, " mm"),
        ("dfm_min_edge", "Hốc né / lỗ cách mép ngoài tối thiểu", 0.0, 50, 2, 0.5, " mm"),
        ("dfm_pin_clear_min", "Khe hở chốt – lỗ PCB nhỏ nhất", 0.0, 1, 3, 0.01, " mm"),
        ("dfm_pin_clear_max", "Khe hở chốt – lỗ PCB lớn nhất", 0.0, 1, 3, 0.01, " mm"),
        ("dfm_pin_engage_factor", "Chiều dài ép chốt ≥ hệ số × Ø", 0.5, 5, 2, 0.1, " ×Ø"),
        ("dfm_pin_edge_factor", "Vách lỗ chốt/bạc tới mép ≥ hệ số × Ø", 0.0, 5, 2, 0.1, " ×Ø"),
    ]
    PAPERS = [("A4", "A4 ngang (mặc định)"), ("A3", "A3 ngang")]

    def _build_drawing(self) -> QWidget:
        outer = QWidget()
        olay = QVBoxLayout(outer)
        olay.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        w = QWidget()
        lay = QVBoxLayout(w)
        box = QGroupBox("Khung bản vẽ & khung tên (theo mẫu công ty)")
        form = QFormLayout(box)
        form.setLabelAlignment(Qt.AlignRight)
        self.dr_designer = QLineEdit()
        self.dr_designer.setMinimumWidth(300)
        form.addRow("Người thiết kế (ô Design):", self.dr_designer)
        self.dr_paper = QComboBox()
        for k, label in self.PAPERS:
            self.dr_paper.addItem(label, k)
        form.addRow("Khổ giấy DXF:", self.dr_paper)
        hb = QHBoxLayout()
        self.dr_tpl = QLineEdit()
        self.dr_tpl.setPlaceholderText("Để trống = mẫu KANGTAIDA có sẵn")
        hb.addWidget(self.dr_tpl, 1)
        hb.addWidget(_btn("Chọn file…", self._pick_template))
        form.addRow("File mẫu khung tên (bản vẽ PDF):", hb)
        self.dr_surface = QLineEdit()
        self.dr_surface.setPlaceholderText("VD: Nhôm=Anode đen;POM=Không;Durostone=Không")
        form.addRow("Xử lý bề mặt theo vật liệu:", self.dr_surface)
        form.addRow("", QLabel("<i>Ô tự điền: vật liệu, xử lý bề mặt, số lượng, ngày, mã bản vẽ (= mã chi tiết), "
                               "mã hạng mục (= mã đơn). Phần cố định lấy nguyên từ file mẫu.</i>"))
        lay.addWidget(box)

        box2 = QGroupBox("Kiểm tra quy tắc thiết kế (DFM)")
        f2 = QFormLayout(box2)
        f2.setLabelAlignment(Qt.AlignRight)
        self.dfm_enabled = QCheckBox("Tự kiểm tra khi tạo thiết kế sơ bộ")
        f2.addRow("", self.dfm_enabled)
        self.dfm_spins: dict[str, QDoubleSpinBox] = {}
        for key, label, lo, hi, dec, step, suf in self.DFM_SPINS:
            sp = self._dspin(lo, hi, dec, step, suf)
            self.dfm_spins[key] = sp
            f2.addRow(label + ":", sp)
        self.dfm_tol = QLineEdit()
        self.dfm_tol.setMaximumWidth(80)
        f2.addRow("Cấp dung sai lỗ chốt bắt buộc:", self.dfm_tol)
        f2.addRow("", QLabel("<i>Dưới 50% ngưỡng → LỖI, còn lại → CẢNH BÁO. Kết quả xem ở tab "
                             "“Kiểm tra thiết kế” của đơn hàng và in trên bản vẽ sơ bộ.</i>"))
        lay.addWidget(box2)
        bar = QHBoxLayout()
        bar.addStretch(1)
        bar.addWidget(_btn("Lưu cài đặt bản vẽ", self.save_drawing, True))
        lay.addLayout(bar)
        lay.addStretch(1)
        scroll.setWidget(w)
        olay.addWidget(scroll)
        self._load_drawing()
        return outer

    def _pick_template(self) -> None:
        from PySide6.QtWidgets import QFileDialog
        path, _ = QFileDialog.getOpenFileName(self, "Chọn file mẫu khung bản vẽ", "", "DXF (*.dxf)")
        if path:
            self.dr_tpl.setText(path)

    def _load_drawing(self) -> None:
        g = self.db.get_setting
        self.dr_designer.setText(g("drawing_designer", ""))
        i = self.dr_paper.findData((g("drawing_paper", "A4") or "A4").upper())
        self.dr_paper.setCurrentIndex(max(0, i))
        self.dr_tpl.setText(g("drawing_template_path", ""))
        self.dr_surface.setText(g("surface_treatment_map", ""))
        self.dfm_enabled.setChecked(g("dfm_enabled", "1") not in ("0", "false"))
        for key, *_ in self.DFM_SPINS:
            self.dfm_spins[key].setValue(self._f(key, 0.0))
        self.dfm_tol.setText(g("dfm_pin_tolerance", "H7"))

    def save_drawing(self) -> bool:
        from pathlib import Path
        tpl = self.dr_tpl.text().strip()
        if tpl:
            try:
                from ..design.titleblock import load_template
                load_template(Path(tpl))
            except Exception as e:  # noqa: BLE001
                QMessageBox.warning(self, "File mẫu không dùng được", f"Không đọc được khung tên từ file:\n{e}")
                return False
        lo, hi = self.dfm_spins["dfm_pin_clear_min"].value(), self.dfm_spins["dfm_pin_clear_max"].value()
        if lo > hi:
            QMessageBox.warning(self, "Dữ liệu chưa hợp lệ", "Khe hở chốt nhỏ nhất lớn hơn khe hở lớn nhất.")
            return False
        s = self.db.set_setting
        s("drawing_designer", self.dr_designer.text().strip())
        s("drawing_paper", self.dr_paper.currentData())
        s("drawing_template_path", tpl)
        s("surface_treatment_map", self.dr_surface.text().strip())
        s("dfm_enabled", "1" if self.dfm_enabled.isChecked() else "0")
        for key, *_ in self.DFM_SPINS:
            s(key, f"{self.dfm_spins[key].value():g}")
        s("dfm_pin_tolerance", self.dfm_tol.text().strip().upper())
        info_box(self, "Đã lưu", "Đã lưu cài đặt bản vẽ và kiểm tra thiết kế.")
        return True

    # ------------------------------------------------------------------ tab Lịch làm việc
    def _dspin(self, lo: float, hi: float, dec: int = 1, step: float = 1, suffix: str = "") -> QDoubleSpinBox:
        w = _num_widget("float", {"min": lo, "max": hi, "decimals": dec, "step": step, "suffix": suffix})
        return w  # type: ignore[return-value]

    def _ispin(self, lo: int, hi: int, suffix: str = "") -> QSpinBox:
        return _num_widget("int", {"min": lo, "max": hi, "suffix": suffix})  # type: ignore[return-value]

    def _build_calendar(self) -> QWidget:
        outer = QWidget()
        olay = QVBoxLayout(outer)
        olay.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        w = QWidget()
        scroll.setWidget(w)
        olay.addWidget(scroll, 1)
        grid = QGridLayout(w)

        # --- Lịch làm việc
        g1 = QGroupBox("Lịch làm việc của xưởng")
        f1 = QFormLayout(g1)
        f1.setLabelAlignment(Qt.AlignRight)
        f1.setFieldGrowthPolicy(QFormLayout.FieldsStayAtSizeHint)
        self.sp_hours = self._dspin(0.5, 24, 1, 0.5, " giờ")
        self.sp_shifts = self._ispin(1, 3, " ca")
        self.sp_start = self._dspin(0, 23, 1, 0.5, " giờ")
        self.sp_start.setToolTip("Ví dụ 7.5 = 7 giờ 30")
        f1.addRow("Giờ làm việc / ca:", self.sp_hours)
        f1.addRow("Số ca / ngày:", self.sp_shifts)
        f1.addRow("Giờ bắt đầu làm việc:", self.sp_start)
        days = QHBoxLayout()
        self.cb_days: list[QCheckBox] = []
        for i, d in enumerate(WEEKDAYS):
            cb = QCheckBox(d)
            self.cb_days.append(cb)
            days.addWidget(cb)
        days.addStretch(1)
        f1.addRow("Ngày làm việc:", days)
        hol = QVBoxLayout()
        self.lst_holidays = QListWidget()
        self.lst_holidays.setMaximumHeight(130)
        self.lst_holidays.setMinimumWidth(320)
        hol.addWidget(self.lst_holidays)
        hrow = QHBoxLayout()
        self.de_holiday = QDateEdit(QDate.currentDate())
        self.de_holiday.setCalendarPopup(True)
        self.de_holiday.setDisplayFormat("dd/MM/yyyy")
        hrow.addWidget(self.de_holiday)
        hrow.addWidget(_btn("Thêm ngày nghỉ", self.add_holiday))
        hrow.addWidget(_btn("Xóa ngày đã chọn", self.remove_holiday))
        hrow.addStretch(1)
        hol.addLayout(hrow)
        f1.addRow("Ngày nghỉ lễ:", hol)
        grid.addWidget(g1, 0, 0)

        # --- Sản xuất & chi phí
        g2 = QGroupBox("Sản xuất, chi phí && báo giá")
        f2 = QFormLayout(g2)
        f2.setLabelAlignment(Qt.AlignRight)
        f2.setFieldGrowthPolicy(QFormLayout.FieldsStayAtSizeHint)
        self.sp_qc = self._ispin(0, 30, " ngày")
        self.sp_workers = self._ispin(1, 50, " người")
        self.sp_labor = _num_widget("money", {"suffix": " đ/giờ", "max": 10_000_000})
        self.sp_margin = self._dspin(0, 500, 1, 1, " %")
        self.sp_vat = self._dspin(0, 100, 1, 1, " %")
        self.sp_plate = self._ispin(0, 90, " ngày")
        self.cb_pins = QComboBox()
        self.cb_pins.addItem("Mua sẵn", "purchase")
        self.cb_pins.addItem("Tự tiện (máy tiện)", "lathe")
        f2.addRow("Ngày dự phòng kiểm tra (QC):", self.sp_qc)
        f2.addRow("Số thợ lắp ráp:", self.sp_workers)
        f2.addRow("Chi phí nhân công:", self.sp_labor)
        f2.addRow("Lợi nhuận mục tiêu:", self.sp_margin)
        f2.addRow("Thuế VAT:", self.sp_vat)
        f2.addRow("Thời gian chờ phôi mặc định:", self.sp_plate)
        f2.addRow("Chốt định vị:", self.cb_pins)
        # phí giao hàng = giá mở cửa cho N km đầu + đơn giá × km vượt
        self.ship_w: dict[str, QAbstractSpinBox] = {}
        for key, title in (("ship_normal", "Giao thường (không gấp):"), ("ship_express", "Giao hỏa tốc (gấp):")):
            row = QHBoxLayout()
            b = _num_widget("money", {"suffix": " đ", "max": 100_000_000})
            bk = self._dspin(0, 1000, 1, 1, " km đầu")
            pk = _num_widget("money", {"suffix": " đ/km", "max": 10_000_000})
            for wdg, txt in ((b, None), (QLabel("cho"), None), (bk, None), (QLabel(", thêm"), None), (pk, None)):
                row.addWidget(wdg)
            row.addStretch(1)
            f2.addRow(title, row)
            self.ship_w[f"{key}_base"], self.ship_w[f"{key}_base_km"], self.ship_w[f"{key}_per_km"] = b, bk, pk
        f2.addRow("", QLabel("<i style='color:#6b7280'>Mặc định theo giá xe máy giao hàng tham khảo "
                             "(Ahamove cuối 2025) — sửa theo đơn vị bạn dùng.</i>"))
        grid.addWidget(g2, 0, 1)

        # --- Mã chứng từ
        g3 = QGroupBox("Mã chứng từ && chương trình CNC")
        f3 = QFormLayout(g3)
        f3.setLabelAlignment(Qt.AlignRight)
        f3.setFieldGrowthPolicy(QFormLayout.FieldsStayAtSizeHint)
        self.ed_order_prefix = QLineEdit()
        self.ed_po_prefix = QLineEdit()
        self.ed_dlv_prefix = QLineEdit()
        for e in (self.ed_order_prefix, self.ed_po_prefix, self.ed_dlv_prefix):
            e.setMaximumWidth(120)
        self.sp_ostart = self._ispin(1, 9999)
        self.lb_code_example = QLabel()
        self.lb_code_example.setStyleSheet("color:#555;")
        f3.addRow("Tiền tố mã đơn hàng:", self.ed_order_prefix)
        f3.addRow("Tiền tố mã đơn mua hàng (PO):", self.ed_po_prefix)
        f3.addRow("Tiền tố mã phiếu giao hàng:", self.ed_dlv_prefix)
        f3.addRow("Số chương trình O bắt đầu:", self.sp_ostart)
        f3.addRow("", self.lb_code_example)
        self.ed_order_prefix.textChanged.connect(self._update_example)
        self.sp_ostart.valueChanged.connect(self._update_example)
        grid.addWidget(g3, 1, 0)

        g4 = QGroupBox("Ghi chú")
        l4 = QVBoxLayout(g4)
        nt = QLabel("• Lịch làm việc dùng để xếp lịch máy và dự báo ngày giao.\n"
                    "• Sau khi đổi lịch, vào trang Sản xuất bấm «Lập lịch lại».\n"
                    "• Lợi nhuận mục tiêu và VAT dùng khi báo giá.\n"
                    "• Thời gian chờ phôi: số ngày làm việc từ lúc đặt đến khi phôi tấm về.")
        nt.setWordWrap(True)
        l4.addWidget(nt)
        l4.addStretch(1)
        grid.addWidget(g4, 1, 1)
        grid.setRowStretch(2, 1)

        bar = QHBoxLayout()
        bar.addStretch(1)
        bar.addWidget(_btn("Lưu lịch làm việc && chi phí", self.save_calendar, True))
        olay.addLayout(bar)
        return outer

    def _update_example(self) -> None:
        p = self.ed_order_prefix.text().strip() or "DH"
        self.lb_code_example.setText(f"Ví dụ mã đơn: {p}-{date.today():%y%m}-001 • chương trình O{self.sp_ostart.value():04d}")

    def add_holiday(self) -> None:
        d = self.de_holiday.date().toString("yyyy-MM-dd")
        existing = [self.lst_holidays.item(i).data(Qt.UserRole) for i in range(self.lst_holidays.count())]
        if d not in existing:
            self._set_holidays(existing + [d])

    def remove_holiday(self) -> None:
        for it in self.lst_holidays.selectedItems():
            self.lst_holidays.takeItem(self.lst_holidays.row(it))

    def _set_holidays(self, days: list[str]) -> None:
        from PySide6.QtWidgets import QListWidgetItem
        self.lst_holidays.clear()
        for d in sorted(set(days)):
            try:
                txt = date.fromisoformat(d).strftime("%d/%m/%Y")
            except ValueError:
                continue
            it = QListWidgetItem(txt)
            it.setData(Qt.UserRole, d)
            self.lst_holidays.addItem(it)

    def holidays(self) -> list[str]:
        return [self.lst_holidays.item(i).data(Qt.UserRole) for i in range(self.lst_holidays.count())]

    def _f(self, key: str, default: float) -> float:
        try:
            return float(str(self.db.get_setting(key, str(default))).replace(",", "."))
        except (TypeError, ValueError):
            return default

    def _load_calendar(self) -> None:
        g = self._f
        self.sp_hours.setValue(g("work_hours_per_day", 8))
        self.sp_shifts.setValue(int(g("shifts_per_day", 1)))
        self.sp_start.setValue(g("work_start_hour", 8))
        wd = {int(t) for t in re.findall(r"\d", self.db.get_setting("work_days", "0,1,2,3,4,5"))}
        for i, cb in enumerate(self.cb_days):
            cb.setChecked(i in wd)
        self._set_holidays([t.strip()[:10] for t in re.split(r"[,;\s]+", self.db.get_setting("holidays", ""))
                            if t.strip()])
        self.sp_qc.setValue(int(g("qc_buffer_days", 1)))
        for k, wdg in self.ship_w.items():
            wdg.setValue(g(k, 0))
        self.sp_workers.setValue(int(g("assembly_workers", 1)))
        self.sp_labor.setValue(g("labor_cost_per_hour", 60000))
        self.sp_margin.setValue(g("default_margin", 0.35) * 100)
        self.sp_vat.setValue(g("vat_rate", 0.08) * 100)
        self.sp_plate.setValue(int(g("plate_lead_days", 3)))
        i = self.cb_pins.findData(self.db.get_setting("pins_make", "purchase"))
        self.cb_pins.setCurrentIndex(max(0, i))
        self.ed_order_prefix.setText(self.db.get_setting("order_code_prefix", "DH"))
        self.ed_po_prefix.setText(self.db.get_setting("po_code_prefix", "PO"))
        self.ed_dlv_prefix.setText(self.db.get_setting("delivery_code_prefix", "GH"))
        self.sp_ostart.setValue(int(g("fanuc_program_start", 1000)))
        self._update_example()

    def save_calendar(self) -> bool:
        days = [str(i) for i, cb in enumerate(self.cb_days) if cb.isChecked()]
        if not days:
            QMessageBox.warning(self, "Dữ liệu chưa hợp lệ", "Phải chọn ít nhất một ngày làm việc trong tuần.")
            return False
        end = self.sp_start.value() + self.sp_hours.value() * self.sp_shifts.value()
        if end > 24 and QMessageBox.question(
                self, "Vượt quá nửa đêm",
                f"Giờ bắt đầu + (giờ/ca × số ca) = {end:g} giờ, vượt quá 24:00.\n"
                "Phần mềm chỉ tính giờ làm việc đến 24:00 mỗi ngày "
                "(muốn chạy 24/24 hãy đặt giờ bắt đầu = 0).\n\nVẫn lưu?") != QMessageBox.Yes:
            return False
        prefixes = {"order_code_prefix": self.ed_order_prefix.text().strip(),
                    "po_code_prefix": self.ed_po_prefix.text().strip(),
                    "delivery_code_prefix": self.ed_dlv_prefix.text().strip()}
        for k, v in prefixes.items():
            if not PREFIX_RE.match(v):
                QMessageBox.warning(self, "Dữ liệu chưa hợp lệ",
                                    "Tiền tố mã chỉ gồm chữ không dấu/số, tối đa 8 ký tự (ví dụ DH, PO, GH).")
                return False
        if len(set(prefixes.values())) < 3:
            QMessageBox.warning(self, "Dữ liệu chưa hợp lệ", "Ba tiền tố mã phải khác nhau.")
            return False
        vals = {
            "work_hours_per_day": f"{self.sp_hours.value():g}",
            "shifts_per_day": str(self.sp_shifts.value()),
            "work_start_hour": f"{self.sp_start.value():g}",
            "work_days": ",".join(days),
            "holidays": ",".join(self.holidays()),
            "qc_buffer_days": str(self.sp_qc.value()),
            "assembly_workers": str(self.sp_workers.value()),
            "labor_cost_per_hour": f"{self.sp_labor.value():.0f}",
            "default_margin": f"{self.sp_margin.value() / 100:g}",
            **{k: f"{wdg.value():g}" for k, wdg in self.ship_w.items()},
            "vat_rate": f"{self.sp_vat.value() / 100:g}",
            "plate_lead_days": str(self.sp_plate.value()),
            "pins_make": self.cb_pins.currentData(),
            "fanuc_program_start": str(self.sp_ostart.value()),
            **prefixes,
        }
        vals["labor_cost_verified"] = "1"
        for k, v in vals.items():
            self.db.set_setting(k, v)
        info_box(self, "Đã lưu", "Đã lưu lịch làm việc và chi phí.\n"
                                 "Vào trang Sản xuất bấm «Lập lịch lại» để áp dụng lịch mới.")
        return True

    # ------------------------------------------------------------------ tab Post Fanuc & an toàn CAM
    POST_FIELDS = [
        # key, nhãn, kiểu, tùy chọn
        ("post_line_numbers", "Đánh số dòng N", "bool", {}),
        ("post_n_step", "Bước số dòng N", "int", {"min": 1, "max": 100}),
        ("post_decimal", "Kiểu số thập phân", "choice", {"choices": [("point", "Z50.  (dấu chấm cuối)"),
                                                                     ("full", "Z50.0 (thêm số 0)")]}),
        ("post_home", "Về gốc khi thay dao / kết thúc", "choice",
         {"choices": [("G28", "G91 G28 Z0."), ("G53", "G53 G00 Z0. (cần máy hỗ trợ G53)")]}),
        ("post_m01", "Dừng tùy chọn M01 giữa các dao", "bool", {}),
        ("post_preselect", "Gọi trước dao kế tiếp (T.. sau M06)", "bool", {}),
        ("post_end_y_home", "Cuối chương trình đưa bàn về Y0 (lấy phôi)", "bool", {}),
        ("post_end_code", "Mã kết thúc", "choice", {"choices": [("M30", "M30"), ("M02", "M02"), ("M99", "M99")]}),
        ("post_safe_line", "Dòng khởi tạo an toàn", "text", {}),
        ("post_version", "Phiên bản post (tăng khi sửa)", "text", {}),
        ("fanuc_offset_memory", "Kiểu bộ nhớ bù dao Fanuc", "choice",
         {"choices": [("C", "C: H/D riêng, hình học + mòn (G10 L10..L13)"), ("A", "A: một bảng (G10 L11)")]}),
        ("cam_clear_z", "Z an toàn chạy nhanh", "float", {"min": 2, "max": 200, "decimals": 1, "suffix": " mm"}),
        ("cam_start_z", "Z sau G43 (bắt đầu)", "float", {"min": 5, "max": 300, "decimals": 1, "suffix": " mm"}),
        ("cam_spoil_max", "Sâu tối đa vào tấm lót dưới phôi", "float", {"min": 0, "max": 20, "decimals": 2,
                                                                          "suffix": " mm"}),
        ("cam_clamp_w", "Kẹp mặc định: bề rộng", "float", {"min": 5, "max": 200, "decimals": 0, "suffix": " mm"}),
        ("cam_clamp_overlap", "Kẹp mặc định: phần đè lên phôi", "float", {"max": 100, "decimals": 1,
                                                                          "suffix": " mm"}),
        ("cam_clamp_h", "Kẹp mặc định: cao hơn mặt phôi", "float", {"max": 200, "decimals": 1, "suffix": " mm"}),
        ("cam_clamp_per_side", "Kẹp mặc định: số kẹp mỗi cạnh dài", "int", {"min": 1, "max": 6}),
        ("cam_holder_d", "Đầu kẹp dao mặc định (dao chưa khai báo)", "float", {"min": 5, "max": 200,
                                                                                "decimals": 0, "suffix": " mm"}),
    ]

    def _build_post(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        note = QLabel("Post-processor sinh G-code cho máy Fanuc. Sau mỗi lần chạy thử trên máy thật (trang Sản xuất "
                      "> «Chạy thử trên máy»), chỉnh các mục dưới đây cho khớp máy và tăng «Phiên bản post» để "
                      "truy vết. Chỉ áp dụng cho chương trình sinh mới.")
        note.setWordWrap(True)
        note.setStyleSheet("color:#7c2d12; background:#fff7ed; padding:6px; border-radius:4px;")
        lay.addWidget(note)
        self.lb_post_status = QLabel()
        self.lb_post_status.setStyleSheet("font-weight:600; color:#1d4ed8;")
        lay.addWidget(self.lb_post_status)
        sa = QScrollArea()
        sa.setWidgetResizable(True)
        inner = QWidget()
        form = QFormLayout(inner)
        self.post_widgets: dict[str, QWidget] = {}
        for key, label, kind, opt in self.POST_FIELDS:
            if kind in ("int", "float"):
                ed = _num_widget(kind, opt)
            elif kind == "bool":
                ed = QCheckBox()
            elif kind == "choice":
                ed = QComboBox()
                for v, t in opt["choices"]:
                    ed.addItem(t, v)
            else:
                ed = QLineEdit()
            self.post_widgets[key] = ed
            form.addRow(label, ed)
        sa.setWidget(inner)
        lay.addWidget(sa, 1)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(_btn("Lưu cài đặt post && an toàn", self.save_post, True))
        lay.addLayout(row)
        return w

    def _load_post(self) -> None:
        from ..cam.trial import post_status
        for key, _label, kind, _opt in self.POST_FIELDS:
            ed = self.post_widgets[key]
            v = self.db.get_setting(key, "")
            if kind == "int":
                ed.setValue(int(float(v or 0)))
            elif kind == "float":
                ed.setValue(float(v or 0))
            elif kind == "bool":
                ed.setChecked(v in ("1", "true", "True"))
            elif kind == "choice":
                i = ed.findData(v)
                ed.setCurrentIndex(max(0, i))
            else:
                ed.setText(v)
        self.lb_post_status.setText(post_status(self.db))

    def save_post(self) -> bool:
        vals = {}
        for key, _label, kind, _opt in self.POST_FIELDS:
            ed = self.post_widgets[key]
            if kind == "int":
                vals[key] = str(ed.value())
            elif kind == "float":
                vals[key] = f"{ed.value():g}"
            elif kind == "bool":
                vals[key] = "1" if ed.isChecked() else "0"
            elif kind == "choice":
                vals[key] = ed.currentData()
            else:
                vals[key] = ed.text().strip()
        if not vals["post_safe_line"]:
            QMessageBox.warning(self, "Thiếu dữ liệu", "Dòng khởi tạo an toàn không được để trống.")
            return False
        if float(vals["cam_start_z"]) <= float(vals["cam_clear_z"]):
            QMessageBox.warning(self, "Sai dữ liệu", "Z bắt đầu phải lớn hơn Z an toàn.")
            return False
        for k, v in vals.items():
            self.db.set_setting(k, v)
        info_box(self, "Đã lưu", "Đã lưu cài đặt post Fanuc và an toàn CAM.\n"
                                 "Chương trình đã sinh trước đây không tự thay đổi - phát lệnh lại để áp dụng.")
        return True

    # ------------------------------------------------------------------ đồng bộ bù dao
    def import_offsets(self, path: Optional[str] = None, confirm_apply: bool = True) -> Optional[list]:
        from PySide6.QtWidgets import QFileDialog
        from ..cam.offsets import apply_offsets, parse_offsets
        if not path:
            path, _ = QFileDialog.getOpenFileName(self, "Chọn file bù dao xuất từ máy Fanuc", "",
                                                  "File NC/TXT (*.nc *.NC *.txt *.TXT *.tap *.*)")
        if not path:
            return None
        try:
            with open(path, encoding="ascii", errors="replace") as fh:
                table = parse_offsets(fh.read(), self.db.get_setting("fanuc_offset_memory", "C"))
        except OSError as e:
            error_box(self, "Không đọc được file", e)
            return None
        if table.empty:
            QMessageBox.warning(self, "Không có dữ liệu", "File không có dòng G10 bù dao nào.")
            return None
        changes, notes = apply_offsets(self.db, table, dry_run=True)
        msg = "\n".join(c.text() for c in changes[:40]) or "Không có giá trị nào thay đổi."
        if notes:
            msg += "\n\nGhi chú:\n" + "\n".join(notes[:20])
        if confirm_apply and not confirm(self, "Cập nhật bù dao từ máy", msg + "\n\nCập nhật thư viện dao?"):
            return None
        changes, _ = apply_offsets(self.db, table)
        self.tools_tab.refresh()
        return changes

    def export_offsets(self, path: Optional[str] = None) -> Optional[str]:
        from PySide6.QtWidgets import QFileDialog
        from ..cam.offsets import export_g10
        from ..cam.tooling import load_tools
        if not path:
            path, _ = QFileDialog.getSaveFileName(self, "Lưu chương trình nạp bù dao", "O9100_BU_DAO.NC",
                                                  "File NC (*.NC)")
        if not path:
            return None
        text = export_g10(load_tools(self.db), self.db.get_setting("fanuc_offset_memory", "C"))
        with open(path, "wb") as fh:
            fh.write(text.replace("\n", "\r\n").encode("ascii"))
        info_box(self, "Đã xuất", f"Đã lưu chương trình bù dao:\n{path}\n\nChạy trên máy rồi kiểm tra lại bảng "
                                  "OFFSET. Dao chưa có giá trị H bị bỏ qua.")
        return path
    # ------------------------------------------------------------------ bảng giá Excel
    def export_prices(self, path: Any = None) -> Optional[str]:
        from PySide6.QtWidgets import QFileDialog
        from ..costdata import export_template
        if not path:
            path, _ = QFileDialog.getSaveFileName(self, "Xuất bảng giá", "bang_gia_phoi_gio_may.xlsx",
                                                  "Excel (*.xlsx)")
        if not path:
            return None
        try:
            export_template(self.db, path)
        except Exception as e:  # noqa: BLE001
            error_box(self, "Không xuất được", e)
            return None
        info_box(self, "Đã xuất", f"Đã lưu {path}\n\nSửa giá phôi, thông số cắt (sheet «Vat lieu») và đơn giá "
                                  "giờ máy (sheet «May») rồi dùng «Nhập bảng giá» để cập nhật.")
        return str(path)

    def import_prices(self, path: Any = None) -> Optional[dict]:
        from PySide6.QtWidgets import QFileDialog
        from ..costdata import import_cost_data
        if not path:
            path, _ = QFileDialog.getOpenFileName(self, "Nhập bảng giá", "", "Excel/CSV (*.xlsx *.csv)")
        if not path:
            return None
        try:
            res = import_cost_data(self.db, path)
        except Exception as e:  # noqa: BLE001
            error_box(self, "Không đọc được file", e)
            return None
        self.refresh()
        msg = (f"Đã cập nhật {res['materials']} vật liệu (thêm mới {res['added']}) và "
               f"{res['machines']} máy.")
        if res["errors"]:
            msg += "\n\nBỏ qua các dòng lỗi:\n" + "\n".join(res["errors"][:15])
        info_box(self, "Nhập bảng giá", msg)
        return res

    # ------------------------------------------------------------------ tab Giờ thực tế & hệ số
    def _build_factors(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        note = QLabel("Mỗi khi báo «Hoàn thành» một việc, phần mềm ghi giờ thực tế (tự đo từ lúc bấm «Bắt đầu», "
                      "hoặc số người dùng nhập). Hệ số = tổng giờ thực tế / tổng giờ dự kiến của các việc gần nhất. "
                      "Hệ số được nhân vào thời gian gia công/lắp ráp khi BÁO GIÁ và khi XẾP LỊCH MÁY.")
        note.setWordWrap(True)
        note.setStyleSheet("color:#1e3a8a; background:#eff6ff; padding:6px; border-radius:4px;")
        lay.addWidget(note)
        box = QGroupBox("Hệ số thời gian")
        form = QFormLayout(box)
        self.sp_f_mach = _num_widget("float", {"min": 0.5, "max": 3, "decimals": 3, "step": 0.05})
        self.sp_f_asm = _num_widget("float", {"min": 0.5, "max": 3, "decimals": 3, "step": 0.05})
        self.chk_auto_cal = QCheckBox("Tự chỉnh hệ số sau mỗi việc hoàn thành")
        self.sp_cal_min = _num_widget("int", {"min": 1, "max": 100})
        self.sp_cal_win = _num_widget("int", {"min": 3, "max": 500})
        self.sp_late_warn = _num_widget("int", {"min": 0, "max": 30, "suffix": " ngày làm việc"})
        form.addRow("Hệ số gia công CNC:", self.sp_f_mach)
        form.addRow("Hệ số lắp ráp:", self.sp_f_asm)
        form.addRow("", self.chk_auto_cal)
        form.addRow("Số việc tối thiểu để tự chỉnh:", self.sp_cal_min)
        form.addRow("Lấy số liệu của N việc gần nhất:", self.sp_cal_win)
        form.addRow("Cảnh báo trễ khi dự phòng còn ≤:", self.sp_late_warn)
        lay.addWidget(box)
        self.lb_accuracy = QLabel()
        self.lb_accuracy.setTextFormat(Qt.RichText)
        lay.addWidget(self.lb_accuracy)
        bar = QHBoxLayout()
        bar.addWidget(_btn("Tính lại hệ số từ số liệu thực tế", self.recalibrate))
        bar.addWidget(_btn("Lưu", self.save_factors, True))
        bar.addStretch(1)
        lay.addLayout(bar)
        lay.addStretch(1)
        return w

    def _load_factors(self) -> None:
        from ..planning.actuals import accuracy
        g = lambda k, d: self._f(k, d)  # noqa: E731
        self.sp_f_mach.setValue(g("time_factor_machining", 1))
        self.sp_f_asm.setValue(g("time_factor_assembly", 1))
        self.chk_auto_cal.setChecked(self.db.get_setting("auto_calibrate", "1") == "1")
        self.sp_cal_min.setValue(int(g("calibrate_min_samples", 3)))
        self.sp_cal_win.setValue(int(g("calibrate_window", 30)))
        self.sp_late_warn.setValue(int(g("late_warn_days", 2)))
        rows = []
        for st in accuracy(self.db).values():
            ratio = f"{st['ratio']:.2f}" if st["ratio"] else "—"
            rows.append(f"<tr><td>{st['name']}</td><td align=right>{st['count']}</td>"
                        f"<td align=right>{st['est_minutes'] / 60:.1f}</td>"
                        f"<td align=right>{st['actual_minutes'] / 60:.1f}</td><td align=right>{ratio}</td>"
                        f"<td align=right><b>{st['factor']:.3f}</b></td></tr>")
        self.lb_accuracy.setText(
            "<table cellpadding=4 border=1 style='border-collapse:collapse'>"
            "<tr><th>Loại việc</th><th>Số việc có giờ thực tế</th><th>Dự kiến (giờ)</th><th>Thực tế (giờ)</th>"
            "<th>Thực tế / dự kiến</th><th>Hệ số đang dùng</th></tr>" + "".join(rows) + "</table>")

    def save_factors(self) -> bool:
        vals = {"time_factor_machining": f"{self.sp_f_mach.value():g}",
                "time_factor_assembly": f"{self.sp_f_asm.value():g}",
                "auto_calibrate": "1" if self.chk_auto_cal.isChecked() else "0",
                "calibrate_min_samples": str(int(self.sp_cal_min.value())),
                "calibrate_window": str(int(self.sp_cal_win.value())),
                "late_warn_days": str(int(self.sp_late_warn.value()))}
        for k, v in vals.items():
            self.db.set_setting(k, v)
        self._load_factors()
        info_box(self, "Đã lưu", "Đã lưu hệ số. Báo giá mới và lần «Lập lịch lại» tiếp theo sẽ dùng hệ số này.")
        return True

    def recalibrate(self) -> dict:
        from ..planning.actuals import calibrate
        ch = calibrate(self.db)
        self._load_factors()
        if ch:
            info_box(self, "Đã chỉnh hệ số", "\n".join(f"{'Gia công' if k == 'machining' else 'Lắp ráp'}: {v:.3f}"
                                                      for k, v in ch.items()))
        else:
            info_box(self, "Hệ số", "Không thay đổi (chưa đủ số việc có giờ thực tế, hoặc hệ số đã đúng).")
        return ch

    # ------------------------------------------------------------------ kiểm tra danh mục
    def _machine_can_delete(self, row: dict) -> Optional[str]:
        n = self.db.q1("SELECT COUNT(*) n FROM production_jobs WHERE machine_id=?", (row["id"],))["n"]
        if n:
            return (f"Máy «{row['name']}» đã có {n} công việc trong lịch sản xuất.\n"
                    "Hãy bỏ chọn «Đang hoạt động» thay vì xóa.")
        return None

    def _machine_validate(self, vals: dict, old: Optional[dict]) -> Optional[str]:
        r = self.db.q1("SELECT id FROM machines WHERE name=?", (vals["name"],))
        if r and (not old or r["id"] != old["id"]):
            return f"Đã có máy tên «{vals['name']}»."
        if vals["kind"] == "cnc_mill" and (vals["travel_x"] <= 0 or vals["travel_y"] <= 0):
            return "Máy phay CNC phải có hành trình X, Y lớn hơn 0."
        return None

    def _tool_validate(self, vals: dict, old: Optional[dict]) -> Optional[str]:
        if vals["active"]:
            r = self.db.q1("SELECT id, name FROM tools WHERE t_no=? AND active=1", (vals["t_no"],))
            if r and (not old or r["id"] != old["id"]):
                return f"Ổ dao T{vals['t_no']} đang được dùng cho «{r['name']}»."
        return None

    def _material_validate(self, vals: dict, old: Optional[dict]) -> Optional[str]:
        r = self.db.q1("SELECT id FROM materials WHERE lower(name)=lower(?)", (vals["name"],))
        if r and (not old or r["id"] != old["id"]):
            return f"Đã có vật liệu «{vals['name']}»."
        return None

    # ------------------------------------------------------------------ chung
    def refresh(self) -> None:
        for key, e in self.company_edits.items():
            e.setText(self.db.get_setting(key, ""))
        self._load_calendar()
        self._load_drawing()
        self.machines_tab.refresh()
        self.tools_tab.refresh()
        self.materials_tab.refresh()
        self.data_tab.refresh()
        self._load_post()
        self._load_factors()
        self.users_tab.refresh()
