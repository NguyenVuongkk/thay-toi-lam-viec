"""Trang Thư viện linh kiện: tra cứu, thêm/sửa/xóa kích thước package, nhập/xuất CSV."""
from __future__ import annotations

import csv
from pathlib import Path
from typing import Any, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog,
                               QFormLayout, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton, QVBoxLayout,
                               QWidget)

from ..db import Database
from ..library.components import ComponentLibrary, estimate_dims, normalize_package
from .common import busy, confirm, error_box, fmt_dt, info_box
from .page_production import BLUE, ColorTable, make_button

SOURCE_NAMES = {"builtin": "Có sẵn", "manual": "Nhập tay", "learned": "Tự học", "estimated": "Ước lượng",
                "tentative": "Tạm (chưa chắc)"}
SOURCE_FG = {"manual": "#1d4ed8", "learned": "#15803d", "estimated": "#b45309", "tentative": "#b45309"}
CSV_FIELDS = ["package_key", "description", "length", "width", "height", "is_tht", "source", "times_seen",
              "aliases", "part_numbers"]


def _mm(v: Any) -> str:
    try:
        return f"{float(v):g}"
    except (TypeError, ValueError):
        return ""


def _to_float(v: Any) -> Optional[float]:
    try:
        return float(str(v).replace(",", ".").strip())
    except (TypeError, ValueError):
        return None


class ComponentDialog(QDialog):
    """Thêm / sửa một package trong thư viện."""

    def __init__(self, data: Optional[dict] = None, parent=None):
        super().__init__(parent)
        self.editing = data is not None
        self.setWindowTitle("Sửa linh kiện" if self.editing else "Thêm linh kiện vào thư viện")
        self.setMinimumWidth(480)
        data = data or {}
        lay = QVBoxLayout(self)
        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignRight)
        self.ed_pkg = QLineEdit(data.get("package_key", ""))
        self.ed_pkg.setPlaceholderText("Ví dụ: SOIC-8, 0603, QFN-32_5x5mm, TO-220")
        self.ed_pkg.setReadOnly(self.editing)
        self.ed_pkg.textChanged.connect(self._update_key)
        self.lb_key = QLabel()
        self.lb_key.setStyleSheet("color:#555;")
        self.ed_desc = QLineEdit(data.get("description", ""))
        self.sp: dict[str, QDoubleSpinBox] = {}
        for k in ("length", "width", "height"):
            s = QDoubleSpinBox()
            s.setRange(0, 500)
            s.setDecimals(2)
            s.setSingleStep(0.1)
            s.setSuffix(" mm")
            s.setValue(float(data.get(k) or 0))
            s.setAlignment(Qt.AlignRight)
            self.sp[k] = s
        self.chk_tht = QCheckBox("Linh kiện xuyên lỗ (THT / cắm)")
        self.chk_tht.setChecked(bool(data.get("is_tht")))
        self.ed_pn = QLineEdit()
        self.ed_pn.setPlaceholderText("(không bắt buộc) mã MPN trong BOM, ví dụ STM32F103C8T6")
        btn_est = QPushButton("Ước lượng từ tên")
        btn_est.clicked.connect(self.estimate)
        self.lb_est = QLabel()
        self.lb_est.setWordWrap(True)
        row = QHBoxLayout()
        row.addWidget(self.ed_pkg, 1)
        row.addWidget(btn_est)
        form.addRow("Tên package *:", row)
        form.addRow("", self.lb_key)
        form.addRow("Mô tả:", self.ed_desc)
        form.addRow("Dài L:", self.sp["length"])
        form.addRow("Rộng W:", self.sp["width"])
        form.addRow("Cao H:", self.sp["height"])
        form.addRow("", self.chk_tht)
        form.addRow("Mã linh kiện (MPN):", self.ed_pn)
        lay.addLayout(form)
        lay.addWidget(self.lb_est)
        note = QLabel("Kích thước thân linh kiện (không tính chân hàn); chiều cao H tính từ mặt PCB — "
                      "dùng để khoét hốc tránh linh kiện trên jig.")
        note.setWordWrap(True)
        note.setStyleSheet("color:#555;")
        lay.addWidget(note)
        bb = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Save).setText("Lưu")
        bb.button(QDialogButtonBox.Cancel).setText("Hủy")
        bb.accepted.connect(self._accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self._update_key()

    def _update_key(self) -> None:
        name = self.ed_pkg.text().strip()
        key = normalize_package(name) if name else ""
        self.lb_key.setText(f"Lưu với khóa chuẩn hóa: {key}" if key and key != name else "")

    def estimate(self) -> bool:
        name = self.ed_pkg.text().strip()
        est = estimate_dims(name) if name else None
        if not est:
            self.lb_est.setText("<span style='color:#c62828'>Không ước lượng được từ tên này — "
                                "hãy nhập kích thước theo datasheet.</span>")
            return False
        L, W, H, tht, conf = est
        self.sp["length"].setValue(L)
        self.sp["width"].setValue(W)
        self.sp["height"].setValue(H)
        self.chk_tht.setChecked(bool(tht))
        self.lb_est.setText(f"Đã ước lượng (độ tin cậy {conf * 100:.0f}%). Kiểm tra lại với datasheet, "
                            "nhất là chiều cao.")
        return True

    def values(self) -> dict:
        return {"package": self.ed_pkg.text().strip(), "description": self.ed_desc.text().strip(),
                "length": self.sp["length"].value(), "width": self.sp["width"].value(),
                "height": self.sp["height"].value(), "is_tht": self.chk_tht.isChecked(),
                "part_number": self.ed_pn.text().strip() or None}

    def _accept(self) -> None:
        v = self.values()
        if not v["package"]:
            QMessageBox.warning(self, "Thiếu thông tin", "Chưa nhập tên package.")
            return
        if min(v["length"], v["width"], v["height"]) <= 0:
            QMessageBox.warning(self, "Dữ liệu chưa hợp lệ", "Kích thước L, W, H phải lớn hơn 0.")
            return
        self.accept()


class LibraryPage(QWidget):
    def __init__(self, db: Database, parent=None):
        super().__init__(parent)
        self.db = db
        self.lib = ComponentLibrary(db)
        self.rows: list[dict] = []
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 12)
        title = QLabel("Thư viện linh kiện")
        title.setStyleSheet("font-size:20px; font-weight:700;")
        lay.addWidget(title)
        expl = QLabel("Phần mềm tự học: mỗi lần anh xác nhận kích thước linh kiện ở một đơn hàng, dữ liệu được "
                      "lưu tại đây và tự áp dụng cho đơn sau.")
        expl.setWordWrap(True)
        expl.setStyleSheet("background:#eff6ff; color:#1e3a8a; padding:8px; border-radius:4px;")
        lay.addWidget(expl)

        bar = QHBoxLayout()
        self.ed_search = QLineEdit()
        self.ed_search.setPlaceholderText("Tìm theo tên package, mô tả, tên gốc, mã MPN...")
        self.ed_search.setClearButtonEnabled(True)
        self.ed_search.setMinimumWidth(300)
        self.ed_search.textChanged.connect(lambda *_: self.apply_filter())
        bar.addWidget(self.ed_search, 1)
        self.cb_source = QComboBox()
        self.cb_source.addItem("Mọi nguồn", None)
        for k, v in SOURCE_NAMES.items():
            self.cb_source.addItem(v, k)
        self.cb_source.currentIndexChanged.connect(lambda *_: self.apply_filter())
        bar.addWidget(self.cb_source)
        bar.addSpacing(12)
        bar.addWidget(make_button("Thêm", self.add_component, style=BLUE))
        bar.addWidget(make_button("Sửa", self.edit_component))
        bar.addWidget(make_button("Xóa", self.delete_component))
        bar.addSpacing(12)
        bar.addWidget(make_button("Nhập CSV...", self.import_csv))
        bar.addWidget(make_button("Xuất CSV...", self.export_csv))
        bar.addWidget(make_button("Nạp thư viện mẫu", self.seed, "Nạp sẵn các package phổ biến "
                                                                "(không ghi đè dữ liệu anh đã nhập)"))
        lay.addLayout(bar)

        self.table = ColorTable([
            ("package_key", "Package"), ("description", "Mô tả"), ("length", "L (mm)", _mm),
            ("width", "W (mm)", _mm), ("height", "H (mm)", _mm), ("is_tht", "THT", lambda v: "Có" if v else ""),
            ("source", "Nguồn", lambda v: SOURCE_NAMES.get(v, v or "")), ("times_seen", "Số lần gặp"),
            ("updated_at", "Cập nhật", fmt_dt), ("alias_text", "Tên gốc / MPN"),
        ])
        self.table.set_style(fg=lambda r: SOURCE_FG.get(r.get("source")))
        self.table.doubleClicked.connect(lambda *_: self.edit_component())
        lay.addWidget(self.table, 1)
        self.lb_count = QLabel()
        lay.addWidget(self.lb_count)
        self.refresh()

    # ------------------------------------------------------------------ dữ liệu
    def refresh(self) -> None:
        self.rows = []
        for r in self.lib.list_all():
            r["alias_text"] = ", ".join((r.get("aliases") or []) + (r.get("part_numbers") or []))
            self.rows.append(r)
        self.apply_filter()

    def apply_filter(self) -> None:
        txt = self.ed_search.text().strip().upper()
        src = self.cb_source.currentData()
        key = normalize_package(txt) if txt else ""
        out = []
        for r in self.rows:
            if src and r["source"] != src:
                continue
            if txt:
                hay = f"{r['package_key']} {r['description']} {r['alias_text']}".upper()
                if txt not in hay and not (key and key in r["package_key"].upper()):
                    continue
            out.append(r)
        self.table.set_rows(out)
        by = {}
        for r in self.rows:
            by[r["source"]] = by.get(r["source"], 0) + 1
        parts = ", ".join(f"{SOURCE_NAMES.get(k, k)}: {v}" for k, v in sorted(by.items()))
        self.lb_count.setText(f"Hiển thị {len(out)} / {len(self.rows)} package" + (f" ({parts})" if parts else ""))

    # ------------------------------------------------------------------ thao tác
    def save_component(self, v: dict) -> str:
        key = self.lib.learn(v["package"], v["length"], v["width"], v["height"], bool(v["is_tht"]),
                             v.get("part_number"), source="manual", description=v.get("description", ""))
        self.refresh()
        self.table.select_where(lambda r: r["package_key"] == key)
        return key

    def add_component(self) -> Optional[str]:
        dlg = ComponentDialog(None, self)
        if dlg.exec() != QDialog.Accepted:
            return None
        v = dlg.values()
        key = normalize_package(v["package"])
        if any(r["package_key"] == key for r in self.rows) and not confirm(
                self, "Đã có trong thư viện", f"Package «{key}» đã có. Ghi đè kích thước?"):
            return None
        return self.save_component(v)

    def edit_component(self) -> Optional[str]:
        row = self.table.selected_row()
        if not row:
            info_box(self, "Chưa chọn", "Hãy chọn một linh kiện trong bảng.")
            return None
        dlg = ComponentDialog(row, self)
        if dlg.exec() != QDialog.Accepted:
            return None
        return self.save_component(dlg.values())

    def delete_component(self) -> bool:
        row = self.table.selected_row()
        if not row:
            info_box(self, "Chưa chọn", "Hãy chọn một linh kiện trong bảng.")
            return False
        if not confirm(self, "Xóa linh kiện", f"Xóa «{row['package_key']}» khỏi thư viện?\n"
                                               "Các đơn sau sẽ phải xác nhận lại kích thước package này."):
            return False
        self.lib.delete(row["package_key"])
        self.refresh()
        return True

    def seed(self) -> int:
        n = busy(self.lib.seed_builtin)
        self.refresh()
        info_box(self, "Thư viện mẫu", f"Đã nạp/cập nhật {n} package có sẵn.")
        return n

    # ------------------------------------------------------------------ CSV
    def export_csv(self, path: Optional[str] = None) -> Optional[Path]:
        if not path:
            path, _ = QFileDialog.getSaveFileName(self, "Xuất thư viện linh kiện", "thu_vien_linh_kien.csv",
                                                  "CSV (*.csv)")
        if not path:
            return None
        p = Path(path)
        try:
            with p.open("w", newline="", encoding="utf-8-sig") as f:
                w = csv.DictWriter(f, fieldnames=CSV_FIELDS)
                w.writeheader()
                for r in self.lib.list_all():
                    w.writerow({"package_key": r["package_key"], "description": r["description"],
                                "length": _mm(r["length"]), "width": _mm(r["width"]), "height": _mm(r["height"]),
                                "is_tht": 1 if r["is_tht"] else 0, "source": r["source"],
                                "times_seen": r["times_seen"], "aliases": "|".join(r.get("aliases") or []),
                                "part_numbers": "|".join(r.get("part_numbers") or [])})
        except OSError as e:
            error_box(self, "Không xuất được CSV", e)
            return None
        info_box(self, "Đã xuất CSV", f"Đã lưu {len(self.rows)} package vào:\n{p}")
        return p

    def import_csv(self, path: Optional[str] = None) -> int:
        if not path:
            path, _ = QFileDialog.getOpenFileName(self, "Nhập thư viện linh kiện", "", "CSV (*.csv);;Mọi file (*)")
        if not path:
            return 0
        n, bad = 0, []
        try:
            with open(path, newline="", encoding="utf-8-sig") as f:
                sample = f.read(4096)
                f.seek(0)
                try:
                    dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
                except csv.Error:
                    dialect = csv.excel
                for i, r in enumerate(csv.DictReader(f, dialect=dialect), 2):
                    r = {(k or "").strip().lower(): (v or "").strip() for k, v in r.items()}
                    pkg = r.get("package_key") or r.get("package")
                    L, W, H = (_to_float(r.get("length")), _to_float(r.get("width")), _to_float(r.get("height")))
                    if not pkg or not L or not W or not H:
                        bad.append(str(i))
                        continue
                    src = r.get("source") or "manual"
                    if src not in SOURCE_NAMES or src == "estimated":
                        src = "manual"
                    tht = r.get("is_tht", "").lower() in ("1", "true", "x", "yes", "có", "co")
                    key = self.lib.learn(pkg, L, W, H, tht, None, source=src, description=r.get("description", ""))
                    for a in filter(None, (r.get("aliases") or "").split("|")):
                        self.lib.add_alias(a, key)
                    for pn in filter(None, (r.get("part_numbers") or "").split("|")):
                        self.db.x("INSERT INTO component_partno(part_number,package_key,height) VALUES(?,?,?) "
                                  "ON CONFLICT(part_number) DO UPDATE SET package_key=excluded.package_key",
                                  (pn.strip().upper(), key, H))
                    n += 1
        except (OSError, UnicodeDecodeError, csv.Error) as e:
            error_box(self, "Không đọc được CSV", e)
            return n
        self.refresh()
        msg = f"Đã nhập {n} package."
        if bad:
            msg += f"\nBỏ qua {len(bad)} dòng thiếu tên/kích thước (dòng {', '.join(bad[:15])}{'...' if len(bad) > 15 else ''})."
        info_box(self, "Nhập CSV", msg)
        return n
