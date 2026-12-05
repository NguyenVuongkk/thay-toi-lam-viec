"""Tab Cài đặt → Dữ liệu & sao lưu: người thao tác, sao lưu/khôi phục, nhật ký thao tác, kiểm tra CSDL."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDateEdit, QFileDialog, QFormLayout, QGroupBox,
                               QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton, QSpinBox, QSplitter,
                               QTextEdit, QVBoxLayout, QWidget)

from .. import datasafety as ds
from ..db import AUDIT_LABELS, TABLE_LABELS, Database
from .common import DataTable, busy, confirm, error_box, info_box

ACTION_LABELS = {"insert": "Tạo mới", "update": "Sửa", "delete": "Xóa", "backup": "Sao lưu",
                 "restore": "Khôi phục", "check": "Kiểm tra CSDL"}


def pretty_changes(text: str) -> str:
    """Đổi 'unit_price: 100 -> 120' thành 'Đơn giá: 100 → 120'."""
    out = []
    for line in (text or "").splitlines():
        key, sep, rest = line.partition(": ")
        out.append(f"{AUDIT_LABELS.get(key, key)}{sep}{rest.replace(' -> ', ' → ')}" if sep else line)
    return "\n".join(out)


class DataSafetyTab(QWidget):
    def __init__(self, db: Database, parent=None):
        super().__init__(parent)
        self.db = db
        root = QVBoxLayout(self)

        top = QHBoxLayout()
        # ---- người thao tác + tự sao lưu
        box = QGroupBox("Người thao tác && tự động sao lưu")
        f = QFormLayout(box)
        self.ed_user = QLineEdit()
        self.ed_user.setPlaceholderText(f"Trống = tên đăng nhập Windows ({ds_os_user()})")
        f.addRow("Người đang dùng máy:", self.ed_user)
        self.chk_auto = QCheckBox("Tự sao lưu mỗi ngày (khi mở phần mềm và mỗi giờ kiểm tra lại)")
        f.addRow(self.chk_auto)
        self.sp_keep = QSpinBox()
        self.sp_keep.setRange(1, 365)
        self.sp_keep.setSuffix(" bản")
        f.addRow("Giữ lại bản tự động:", self.sp_keep)
        dh = QHBoxLayout()
        self.ed_dir = QLineEdit()
        self.ed_dir.setPlaceholderText(str(db.data_dir / "backups") + "  (nên chọn ổ khác / USB / thư mục đồng bộ)")
        b = QPushButton("Chọn...")
        b.clicked.connect(self._pick_dir)
        dh.addWidget(self.ed_dir, 1)
        dh.addWidget(b)
        f.addRow("Thư mục sao lưu:", dh)
        self.lb_last = QLabel()
        f.addRow("Lần tự sao lưu gần nhất:", self.lb_last)
        b = QPushButton("Lưu cài đặt")
        b.clicked.connect(self.save_settings)
        f.addRow(b)
        top.addWidget(box, 1)

        # ---- thao tác
        box2 = QGroupBox("Sao lưu / khôi phục / kiểm tra")
        v2 = QVBoxLayout(box2)
        for text, slot in (("💾  Sao lưu ngay", self.backup_now), ("💾  Sao lưu ra file...", self.backup_to),
                           ("♻  Khôi phục từ file sao lưu...", self.restore_from),
                           ("🩺  Kiểm tra && sửa CSDL", self.check_db)):
            bt = QPushButton(text)
            bt.clicked.connect(slot)
            v2.addWidget(bt)
        v2.addStretch(1)
        top.addWidget(box2)
        root.addLayout(top)

        sp = QSplitter(Qt.Vertical)
        # ---- danh sách bản sao lưu
        w1 = QWidget()
        v1 = QVBoxLayout(w1)
        v1.setContentsMargins(0, 0, 0, 0)
        v1.addWidget(QLabel("<b>Các bản sao lưu</b> (bấm đúp để khôi phục)"))
        self.tbl_bk = DataTable([("time", "Thời điểm"), ("name", "Tên file"),
                                 ("auto", "Loại", lambda v: "Tự động" if v else "Thủ công"),
                                 ("size_mb", "Dung lượng (MB)")])
        self.tbl_bk.doubleClicked.connect(lambda *_: self._restore_selected())
        v1.addWidget(self.tbl_bk)
        sp.addWidget(w1)

        # ---- nhật ký
        w2 = QWidget()
        v3 = QVBoxLayout(w2)
        v3.setContentsMargins(0, 0, 0, 0)
        fl = QHBoxLayout()
        fl.addWidget(QLabel("<b>Nhật ký thao tác</b>  Loại:"))
        self.cb_tbl = QComboBox()
        self.cb_tbl.addItem("Tất cả", None)
        for k, lb in TABLE_LABELS.items():
            self.cb_tbl.addItem(lb, k)
        fl.addWidget(self.cb_tbl)
        fl.addWidget(QLabel("Từ:"))
        self.d_from = QDateEdit(QDate.currentDate().addDays(-30))
        self.d_to = QDateEdit(QDate.currentDate())
        for d in (self.d_from, self.d_to):
            d.setCalendarPopup(True)
            d.setDisplayFormat("dd/MM/yyyy")
        fl.addWidget(self.d_from)
        fl.addWidget(QLabel("Đến:"))
        fl.addWidget(self.d_to)
        self.ed_find = QLineEdit()
        self.ed_find.setPlaceholderText("Tìm mã đơn, người, nội dung...")
        fl.addWidget(self.ed_find, 1)
        b = QPushButton("Lọc")
        b.clicked.connect(self.refresh_audit)
        self.ed_find.returnPressed.connect(self.refresh_audit)
        fl.addWidget(b)
        v3.addLayout(fl)
        h3 = QSplitter(Qt.Horizontal)
        self.tbl_log = DataTable([("at", "Thời điểm"), ("user", "Người"),
                                  ("tbl", "Mục", lambda v: TABLE_LABELS.get(v, v)),
                                  ("action", "Thao tác", lambda v: ACTION_LABELS.get(v, v)),
                                  ("ref", "Mã / tên"),
                                  ("changes", "Thay đổi", lambda v: pretty_changes(v).replace("\n", "; ")[:160])])
        self.tbl_log.clicked.connect(self._show_detail)
        h3.addWidget(self.tbl_log)
        self.detail = QTextEdit()
        self.detail.setReadOnly(True)
        h3.addWidget(self.detail)
        h3.setSizes([800, 300])
        v3.addWidget(h3, 1)
        sp.addWidget(w2)
        sp.setSizes([180, 420])
        root.addWidget(sp, 1)

    # ------------------------------------------------------------------ cài đặt
    def _pick_dir(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Chọn thư mục sao lưu", self.ed_dir.text() or str(self.db.data_dir))
        if d:
            self.ed_dir.setText(d)

    def save_settings(self) -> bool:
        d = self.ed_dir.text().strip()
        if d:
            try:
                Path(d).mkdir(parents=True, exist_ok=True)
            except OSError as e:
                error_box(self, "Thư mục sao lưu không dùng được", e)
                return False
        self.db.set_setting("operator_name", self.ed_user.text().strip())
        self.db.set_setting("backup_auto", "1" if self.chk_auto.isChecked() else "0")
        self.db.set_setting("backup_keep", self.sp_keep.value())
        self.db.set_setting("backup_dir", d)
        self.refresh()
        info_box(self, "Đã lưu", "Đã lưu cài đặt sao lưu và người thao tác.")
        return True

    # ------------------------------------------------------------------ thao tác
    def backup_now(self) -> None:
        try:
            p = busy(lambda: ds.create_backup(self.db))
        except Exception as e:  # noqa: BLE001
            error_box(self, "Sao lưu thất bại", e)
            return
        self.refresh()
        info_box(self, "Đã sao lưu", f"Đã sao lưu vào:\n{p}")

    def backup_to(self) -> None:
        from datetime import datetime
        fn, _ = QFileDialog.getSaveFileName(self, "Lưu file sao lưu",
                                            f"SMTJig_saoluu_{datetime.now():%Y%m%d_%H%M}.zip", "File sao lưu (*.zip)")
        if not fn:
            return
        try:
            p = busy(lambda: ds.create_backup(self.db, Path(fn)))
        except Exception as e:  # noqa: BLE001
            error_box(self, "Sao lưu thất bại", e)
            return
        self.refresh()
        info_box(self, "Đã sao lưu", f"Đã sao lưu vào:\n{p}")

    def restore_from(self) -> None:
        fn, _ = QFileDialog.getOpenFileName(self, "Chọn file sao lưu", str(ds.backup_dir(
            self.db.data_dir, self.db.get_setting("backup_dir", ""))), "File sao lưu (*.zip)")
        if fn:
            self.restore(Path(fn))

    def _restore_selected(self) -> None:
        r = self.tbl_bk.selected_row()
        if r:
            self.restore(Path(r["path"]))

    def restore(self, path: Path, ask: bool = True) -> bool:
        ok, msg = ds.check_backup_file(path)
        if not ok:
            QMessageBox.warning(self, "File sao lưu không hợp lệ", msg)
            return False
        win = self.window()
        if ask and not confirm(self, "Khôi phục dữ liệu",
                               f"Khôi phục từ <b>{path.name}</b>?<br>{msg}<br><br>Toàn bộ dữ liệu hiện tại sẽ bị "
                               "thay thế. Phần mềm sẽ <b>tự sao lưu dữ liệu hiện tại</b> trước khi khôi phục."):
            return False
        for dlg in list(getattr(win, "order_windows", {}).values()):
            dlg.close()
        try:
            safety = busy(lambda: ds.restore_backup(self.db, path))
        except Exception as e:  # noqa: BLE001
            error_box(self, "Khôi phục thất bại", e)
            return False
        self.refresh()
        if ask:
            info_box(self, "Đã khôi phục", f"Đã khôi phục dữ liệu.\nBản dữ liệu trước khi khôi phục được giữ ở:\n{safety}")
        return True

    def check_db(self) -> None:
        def run():
            ok, msg = ds.integrity_ok(self.db.path)
            fk = ds.fix_foreign_keys(self.db.conn)
            return ok, msg, fk
        try:
            ok, msg, fk = busy(run)
        except Exception as e:  # noqa: BLE001
            error_box(self, "Lỗi kiểm tra", e)
            return
        lines = ["Cấu trúc CSDL: " + ("bình thường" if ok else "LỖI — " + msg)]
        lines.append(f"Liên kết dữ liệu: đã sửa {len(fk)} mục" if fk else "Liên kết dữ liệu: bình thường")
        lines += ["  • " + m for m in fk[:20]]
        if not ok:
            lines.append("\nHãy khởi động lại phần mềm để tự sửa, hoặc khôi phục từ bản sao lưu gần nhất.")
        self.db.log_action("system", "check", None, "", "\n".join(lines))
        self.refresh()
        (info_box if ok else lambda p, t, x: QMessageBox.warning(p, t, x))(self, "Kết quả kiểm tra", "\n".join(lines))

    # ------------------------------------------------------------------ hiển thị
    def _show_detail(self, *_):
        r = self.tbl_log.selected_row()
        if r:
            self.detail.setPlainText(
                f"{r['at']} — {r['user']}\n{TABLE_LABELS.get(r['tbl'], r['tbl'])} · "
                f"{ACTION_LABELS.get(r['action'], r['action'])} · {r['ref'] or ''}\n\n{pretty_changes(r['changes'])}")

    def refresh_audit(self) -> None:
        self.tbl_log.set_rows(self.db.audit(tbl=self.cb_tbl.currentData(), text=self.ed_find.text().strip(),
                                            date_from=self.d_from.date().toString("yyyy-MM-dd"),
                                            date_to=self.d_to.date().toString("yyyy-MM-dd")))

    def refresh(self) -> None:
        self.ed_user.setText(self.db.get_setting("operator_name", ""))
        self.chk_auto.setChecked(self.db.get_setting("backup_auto", "1") == "1")
        self.sp_keep.setValue(int(float(self.db.get_setting("backup_keep", "30") or 30)))
        self.ed_dir.setText(self.db.get_setting("backup_dir", ""))
        self.lb_last.setText(self.db.get_setting("last_auto_backup", "") or "chưa có")
        self.tbl_bk.set_rows(ds.list_backups(self.db))
        self.refresh_audit()


def order_audit_rows(db: Database, order_id: int) -> list[dict]:
    """Nhật ký của 1 đơn: sửa đơn/báo giá + thanh toán, giao hàng, chi phí gắn với đơn."""
    rows = db.audit("orders", order_id)
    code = (db.q1("SELECT code FROM orders WHERE id=?", (order_id,)) or {"code": None})["code"]
    if code:
        rows += [r for r in db.audit(text=code) if r["tbl"] != "orders"]
    rows.sort(key=lambda r: r["id"], reverse=True)
    return rows


def order_audit_dialog(parent, db: Database, order_id: int):
    from PySide6.QtWidgets import QDialog, QDialogButtonBox
    dlg = QDialog(parent)
    dlg.setWindowTitle("Nhật ký sửa đổi đơn hàng")
    dlg.resize(900, 520)
    v = QVBoxLayout(dlg)
    sp = QSplitter(Qt.Horizontal)
    t = DataTable([("at", "Thời điểm"), ("user", "Người"), ("tbl", "Mục", lambda x: TABLE_LABELS.get(x, x)),
                   ("action", "Thao tác", lambda x: ACTION_LABELS.get(x, x)),
                   ("changes", "Thay đổi", lambda x: pretty_changes(x).replace("\n", "; ")[:120])])
    t.set_rows(order_audit_rows(db, order_id))
    det = QTextEdit()
    det.setReadOnly(True)
    t.clicked.connect(lambda *_: det.setPlainText(pretty_changes((t.selected_row() or {}).get("changes", ""))))
    sp.addWidget(t)
    sp.addWidget(det)
    sp.setSizes([620, 280])
    v.addWidget(sp)
    bb = QDialogButtonBox(QDialogButtonBox.Close)
    bb.button(QDialogButtonBox.Close).setText("Đóng")
    bb.rejected.connect(dlg.reject)
    v.addWidget(bb)
    dlg.table = t
    return dlg


def ds_os_user() -> str:
    from ..db import os_user
    return os_user()
