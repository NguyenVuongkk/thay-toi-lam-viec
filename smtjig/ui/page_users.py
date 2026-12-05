"""Cài đặt → Người dùng & dữ liệu dùng chung; hộp đăng nhập; xuất/nhập Excel; dữ liệu mẫu."""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
                               QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton, QVBoxLayout,
                               QWidget)

from .. import auth as A, localconfig, shared_data as SD
from ..db import Database
from .common import DataTable, busy, confirm, error_box, fmt_dt, info_box


# ------------------------------------------------------------------ đăng nhập
class LoginDialog(QDialog):
    def __init__(self, db: Database, parent=None):
        super().__init__(parent)
        self.db = db
        self.setWindowTitle("Đăng nhập — SMT Jig Manager")
        self.setMinimumWidth(380)
        v = QVBoxLayout(self)
        t = QLabel("<h3>SMT Jig Manager</h3>")
        v.addWidget(t)
        f = QFormLayout()
        self.ed_user = QLineEdit(localconfig.get("last_user", ""))
        self.ed_pass = QLineEdit()
        self.ed_pass.setEchoMode(QLineEdit.Password)
        f.addRow("Tên đăng nhập:", self.ed_user)
        f.addRow("Mật khẩu:", self.ed_pass)
        v.addLayout(f)
        self.lb_err = QLabel()
        self.lb_err.setStyleSheet("color:#b91c1c;")
        v.addWidget(self.lb_err)
        d = QLabel(f"Dữ liệu: {db.data_dir}")
        d.setStyleSheet("color:#6b7280;font-size:11px;")
        d.setWordWrap(True)
        v.addWidget(d)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Đăng nhập")
        bb.button(QDialogButtonBox.Cancel).setText("Thoát")
        bb.accepted.connect(self.try_login)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)
        (self.ed_pass if self.ed_user.text() else self.ed_user).setFocus()

    def try_login(self) -> None:
        try:
            A.login(self.db, self.ed_user.text(), self.ed_pass.text())
        except A.PermissionDenied as e:
            self.lb_err.setText(str(e))
            self.ed_pass.selectAll()
            self.ed_pass.setFocus()
            return
        localconfig.set_("last_user", self.ed_user.text().strip())
        self.accept()


def ask_login(db: Database, parent=None) -> bool:
    """Có tài khoản → bắt đăng nhập. Chế độ 1 người → True ngay."""
    if not A.has_users(db):
        return True
    return LoginDialog(db, parent).exec() == QDialog.Accepted


# ------------------------------------------------------------------ hộp sửa người dùng
class UserDialog(QDialog):
    def __init__(self, data: Optional[dict] = None, first: bool = False, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Sửa người dùng" if data else "Thêm người dùng")
        f = QFormLayout(self)
        self.ed_user = QLineEdit((data or {}).get("username", ""))
        self.ed_user.setEnabled(data is None)
        self.ed_name = QLineEdit((data or {}).get("full_name", "") or "")
        self.cb_role = QComboBox()
        for k, lb in A.ROLES.items():
            self.cb_role.addItem(lb, k)
        self.cb_role.setCurrentIndex(max(0, self.cb_role.findData((data or {}).get("role", "sales"))))
        if first:
            self.cb_role.setCurrentIndex(self.cb_role.findData("admin"))
            self.cb_role.setEnabled(False)
        f.addRow("Tên đăng nhập:", self.ed_user)
        f.addRow("Họ tên (ghi nhật ký):", self.ed_name)
        f.addRow("Vai trò:", self.cb_role)
        self.ed_pass = QLineEdit()
        self.ed_pass.setEchoMode(QLineEdit.Password)
        self.chk_active = QCheckBox("Đang làm việc (bỏ tick = khóa tài khoản)")
        self.chk_active.setChecked(bool((data or {}).get("active", 1)))
        if data is None:
            f.addRow("Mật khẩu:", self.ed_pass)
        else:
            f.addRow(self.chk_active)
        if first:
            f.addRow(QLabel("<i>Người dùng đầu tiên là Quản trị. Từ lần mở sau phần mềm sẽ hỏi đăng nhập.</i>"))
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        f.addRow(bb)


def _ask_password(parent, title: str) -> Optional[str]:
    dlg = QDialog(parent)
    dlg.setWindowTitle(title)
    f = QFormLayout(dlg)
    a, b = QLineEdit(), QLineEdit()
    for e in (a, b):
        e.setEchoMode(QLineEdit.Password)
    f.addRow("Mật khẩu mới:", a)
    f.addRow("Nhập lại:", b)
    bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    bb.accepted.connect(dlg.accept)
    bb.rejected.connect(dlg.reject)
    f.addRow(bb)
    if dlg.exec() != QDialog.Accepted:
        return None
    if a.text() != b.text():
        QMessageBox.warning(parent, title, "Hai lần nhập mật khẩu không giống nhau.")
        return None
    return a.text()


def change_my_password(db: Database, parent=None) -> None:
    if not db.current_user:
        info_box(parent, "Đổi mật khẩu", "Đang ở chế độ 1 người (chưa có tài khoản).")
        return
    pw = _ask_password(parent, "Đổi mật khẩu của tôi")
    if pw is not None:
        try:
            A.set_password(db, db.current_user["id"], pw)
            info_box(parent, "Đổi mật khẩu", "Đã đổi mật khẩu.")
        except Exception as e:  # noqa: BLE001
            error_box(parent, "Đổi mật khẩu", e)


# ------------------------------------------------------------------ tab cài đặt
class UsersTab(QWidget):
    def __init__(self, db: Database, parent=None):
        super().__init__(parent)
        self.db = db
        root = QVBoxLayout(self)
        self.lb_me = QLabel()
        root.addWidget(self.lb_me)

        # ---- tài khoản
        box = QGroupBox("Tài khoản người dùng && phân quyền")
        v = QVBoxLayout(box)
        v.addWidget(QLabel("Chưa có tài khoản nào = dùng 1 người, không cần đăng nhập. Tạo tài khoản đầu tiên "
                           "(Quản trị) để bật đăng nhập và phân quyền."))
        self.tbl = DataTable([("username", "Tên đăng nhập"), ("full_name", "Họ tên"),
                              ("role", "Vai trò", lambda r: A.ROLES.get(r, r)),
                              ("active", "Trạng thái", lambda a: "Đang dùng" if a else "Đã khóa"),
                              ("last_login", "Đăng nhập gần nhất", fmt_dt)])
        self.tbl.doubleClicked.connect(lambda *_: self.edit_user())
        v.addWidget(self.tbl, 1)
        bar = QHBoxLayout()
        self.admin_btns = []
        for text, slot in (("Thêm người dùng", self.add_user), ("Sửa", self.edit_user),
                           ("Đặt lại mật khẩu", self.reset_password), ("Xóa", self.delete_user)):
            b = QPushButton(text)
            b.clicked.connect(slot)
            bar.addWidget(b)
            self.admin_btns.append(b)
        b = QPushButton("Đổi mật khẩu của tôi")
        b.clicked.connect(lambda: change_my_password(self.db, self))
        bar.addWidget(b)
        bar.addStretch(1)
        v.addLayout(bar)
        roles = "<table cellpadding=3><tr><th align=left>Vai trò</th><th align=left>Được làm</th></tr>"
        for r, lb in A.ROLES.items():
            perms = "tất cả" if r == "admin" else ", ".join(
                A.PERMISSIONS[p][0].lower() + A.PERMISSIONS[p][1:] for p in A.PERMISSIONS if p in A.ROLE_PERMS[r] and not p.startswith("page."))
            roles += f"<tr><td><b>{lb}</b></td><td>{perms}</td></tr>"
        lb_roles = QLabel(roles + "</table>")
        lb_roles.setWordWrap(True)
        lb_roles.setStyleSheet("color:#374151;font-size:11px;")
        v.addWidget(lb_roles)
        root.addWidget(box, 2)

        # ---- thư mục dữ liệu dùng chung
        box2 = QGroupBox("Thư mục dữ liệu (dùng chung qua mạng)")
        v2 = QVBoxLayout(box2)
        self.lb_dir = QLabel()
        self.lb_dir.setWordWrap(True)
        self.lb_dir.setTextInteractionFlags(Qt.TextSelectableByMouse)
        v2.addWidget(self.lb_dir)
        h = QHBoxLayout()
        self.b_move = QPushButton("Chuyển dữ liệu sang thư mục mạng...")
        self.b_move.setToolTip("Máy đầu tiên: copy CSDL + file sang thư mục chia sẻ (thư mục phải trống)")
        self.b_move.clicked.connect(self.move_data)
        b2 = QPushButton("Dùng dữ liệu có sẵn ở thư mục mạng...")
        b2.setToolTip("Các máy còn lại: trỏ tới thư mục chung đã có dữ liệu")
        b2.clicked.connect(self.use_existing)
        b3 = QPushButton("Quay về dữ liệu trên máy này")
        b3.clicked.connect(self.use_local)
        for b in (self.b_move, b2, b3):
            h.addWidget(b)
        h.addStretch(1)
        v2.addLayout(h)
        v2.addWidget(QLabel("<b>Máy đang mở phần mềm</b> (hoạt động trong 5 phút gần nhất)"))
        self.tbl_s = DataTable([("user", "Người dùng"), ("host", "Tên máy"),
                                ("started_at", "Mở lúc", fmt_dt), ("last_seen", "Hoạt động gần nhất", fmt_dt)])
        self.tbl_s.setMaximumHeight(140)
        v2.addWidget(self.tbl_s)
        root.addWidget(box2, 1)
        self.refresh()

    # ------------------------------------------------------------
    def refresh(self) -> None:
        u = self.db.current_user
        if u:
            self.lb_me.setText(f"Đang đăng nhập: <b>{u.get('full_name') or u['username']}</b> "
                               f"({A.ROLES.get(u['role'], u['role'])})")
        else:
            self.lb_me.setText("Chế độ <b>1 người</b> (chưa có tài khoản) — đủ mọi quyền.")
        is_admin = A.can(self.db, "admin")
        for b in self.admin_btns:
            b.setEnabled(is_admin)
        self.b_move.setEnabled(is_admin)
        self.tbl.set_rows(A.list_users(self.db))
        net = localconfig.is_network_path(self.db.data_dir)
        self.lb_dir.setText(
            f"Đang dùng: <b>{self.db.data_dir}</b> "
            + ("<span style='color:#15803d'>(thư mục mạng — dùng chung)</span>" if net else "(trên máy này)")
            + "<br><span style='color:#6b7280'>Nhiều máy dùng chung: chia sẻ 1 thư mục trên máy chủ (quyền đọc + "
              "ghi), máy đầu tiên bấm «Chuyển dữ liệu...», các máy còn lại bấm «Dùng dữ liệu có sẵn...». "
              "Nên chọn đường dẫn mạng dạng \\\\MAYCHU\\SMTJig. Thay đổi có hiệu lực khi mở lại phần mềm.</span>")
        try:
            self.tbl_s.set_rows(A.active_sessions(self.db))
        except Exception:  # noqa: BLE001
            pass

    def _selected(self) -> Optional[dict]:
        r = self.tbl.selected_row()
        if not r:
            info_box(self, "Người dùng", "Chọn một người dùng trong bảng trước.")
        return r

    def add_user(self) -> None:
        first = not A.has_users(self.db)
        dlg = UserDialog(first=first, parent=self)
        if dlg.exec() != QDialog.Accepted:
            return
        try:
            A.create_user(self.db, dlg.ed_user.text(), dlg.ed_pass.text(), dlg.cb_role.currentData(),
                          dlg.ed_name.text())
            if first:      # người đầu tiên: đăng nhập luôn bằng tài khoản vừa tạo
                A.login(self.db, dlg.ed_user.text(), dlg.ed_pass.text())
                localconfig.set_("last_user", dlg.ed_user.text().strip())
                info_box(self, "Đã bật đăng nhập",
                         "Đã tạo tài khoản Quản trị. Từ lần mở sau phần mềm sẽ hỏi tên đăng nhập và mật khẩu.")
        except Exception as e:  # noqa: BLE001
            error_box(self, "Thêm người dùng", e)
        self.refresh()

    def edit_user(self) -> None:
        r = self._selected()
        if not r or not A.can(self.db, "admin"):
            return
        dlg = UserDialog(r, parent=self)
        if dlg.exec() != QDialog.Accepted:
            return
        try:
            A.update_user(self.db, r["id"], full_name=dlg.ed_name.text(), role=dlg.cb_role.currentData(),
                          active=dlg.chk_active.isChecked())
        except Exception as e:  # noqa: BLE001
            error_box(self, "Sửa người dùng", e)
        self.refresh()

    def reset_password(self) -> None:
        r = self._selected()
        if not r:
            return
        pw = _ask_password(self, f"Đặt lại mật khẩu cho {r['username']}")
        if pw is not None:
            try:
                A.set_password(self.db, r["id"], pw)
                info_box(self, "Mật khẩu", "Đã đặt lại mật khẩu.")
            except Exception as e:  # noqa: BLE001
                error_box(self, "Mật khẩu", e)

    def delete_user(self) -> None:
        r = self._selected()
        if not r or not confirm(self, "Xóa người dùng", f"Xóa tài khoản «{r['username']}»?\n"
                                "(Nhật ký cũ vẫn giữ tên người này. Nên dùng «Sửa → bỏ tick Đang làm việc».)"):
            return
        try:
            A.delete_user(self.db, r["id"])
        except Exception as e:  # noqa: BLE001
            error_box(self, "Xóa người dùng", e)
        self.refresh()

    # ------------------------------------------------------------ thư mục dữ liệu
    def _pick(self, title: str) -> Optional[str]:
        d = QFileDialog.getExistingDirectory(self, title, "")
        return d or None

    def _restart_note(self, dest: Path) -> None:
        info_box(self, "Thư mục dữ liệu", f"Máy này sẽ dùng dữ liệu tại:\n{dest}\n\n"
                 "Hãy ĐÓNG rồi MỞ LẠI phần mềm để áp dụng.")

    def move_data(self) -> None:
        d = self._pick("Chọn thư mục mạng TRỐNG để chuyển dữ liệu sang")
        if not d:
            return
        if SD.folder_state(d) == "has_data":
            error_box(self, "Chuyển dữ liệu", "Thư mục đã có dữ liệu. Dùng nút «Dùng dữ liệu có sẵn...» "
                      "hoặc chọn thư mục trống.")
            return
        if not confirm(self, "Chuyển dữ liệu", f"Copy toàn bộ dữ liệu sang:\n{d}\n\n"
                       "Dữ liệu cũ trên máy này vẫn giữ nguyên (làm bản dự phòng). Tiếp tục?"):
            return
        try:
            dest = busy(lambda: SD.move_data_to(self.db, d))
        except Exception as e:  # noqa: BLE001
            error_box(self, "Chuyển dữ liệu", e)
            return
        self._restart_note(dest)

    def use_existing(self) -> None:
        d = self._pick("Chọn thư mục mạng đang chứa dữ liệu (smtjig.db)")
        if not d:
            return
        try:
            dest = SD.use_existing(d)
        except Exception as e:  # noqa: BLE001
            error_box(self, "Dùng dữ liệu có sẵn", e)
            return
        self._restart_note(dest)

    def use_local(self) -> None:
        if confirm(self, "Dữ liệu trên máy này", "Máy này quay về dùng dữ liệu riêng (không dùng chung nữa)?"):
            self._restart_note(SD.use_local())


# ------------------------------------------------------------------ Excel & dữ liệu mẫu (gọi từ menu)
def export_excel_dialog(db: Database, parent=None) -> Optional[Path]:
    from datetime import datetime
    from ..excel_io import export_excel
    fn, _ = QFileDialog.getSaveFileName(parent, "Xuất Excel: khách hàng, đơn hàng, vật tư",
                                        f"SMTJig_du_lieu_{datetime.now():%Y%m%d}.xlsx", "Excel (*.xlsx)")
    if not fn:
        return None
    try:
        p = export_excel(db, fn)
    except Exception as e:  # noqa: BLE001
        error_box(parent, "Xuất Excel", e)
        return None
    info_box(parent, "Xuất Excel", f"Đã xuất:\n{p}")
    return p


def import_excel_dialog(db: Database, parent=None) -> Optional[dict]:
    from ..excel_io import import_excel, summary
    fn, _ = QFileDialog.getOpenFileName(parent, "Nhập Excel: khách hàng, đơn hàng, vật tư", "", "Excel (*.xlsx)")
    if not fn:
        return None
    try:
        res = busy(lambda: import_excel(db, fn))
    except Exception as e:  # noqa: BLE001
        error_box(parent, "Nhập Excel", e)
        return None
    (QMessageBox.warning if res.get("errors") else QMessageBox.information)(parent, "Kết quả nhập Excel",
                                                                             summary(res))
    return res


def excel_template_dialog(parent=None) -> None:
    from ..demo import write_excel_template
    fn, _ = QFileDialog.getSaveFileName(parent, "Lưu file Excel mẫu", "SMTJig_mau_nhap.xlsx", "Excel (*.xlsx)")
    if fn:
        try:
            info_box(parent, "File mẫu", f"Đã tạo file mẫu (có sẵn ví dụ mỗi loại jig một đơn):\n"
                     f"{write_excel_template(fn)}")
        except Exception as e:  # noqa: BLE001
            error_box(parent, "File mẫu", e)


def load_demo_dialog(db: Database, parent=None) -> bool:
    from ..demo import DEMO_CUSTOMER, demo_orders, load_demo
    if demo_orders(db):
        info_box(parent, "Dữ liệu mẫu", f"Đã có đơn mẫu của «{DEMO_CUSTOMER}». Xóa đi rồi nạp lại nếu cần.")
        return False
    if not confirm(parent, "Nạp dữ liệu mẫu",
                   f"Tạo 6 đơn mẫu (mỗi loại jig 1 đơn) cho khách «{DEMO_CUSTOMER}», nạp sẵn Gerber mẫu và "
                   "thiết kế sơ bộ để tập dùng?\nMất khoảng 30 giây – 1 phút. Xóa được bằng «Xóa dữ liệu mẫu»."):
        return False
    try:
        ids = busy(lambda: load_demo(db))
    except Exception as e:  # noqa: BLE001
        error_box(parent, "Nạp dữ liệu mẫu", e)
        return False
    info_box(parent, "Dữ liệu mẫu", f"Đã tạo {len(ids)} đơn mẫu. Mở trang Đơn hàng, tìm «MẪU» để xem.\n"
             "Đọc thêm: Trợ giúp → Hướng dẫn theo loại jig.")
    return True


def remove_demo_dialog(db: Database, parent=None) -> None:
    from ..demo import remove_demo
    if confirm(parent, "Xóa dữ liệu mẫu", "Xóa tất cả đơn mẫu và khách «KHÁCH MẪU»?"):
        try:
            n = remove_demo(db)
            info_box(parent, "Dữ liệu mẫu", f"Đã xóa {n} đơn mẫu.")
        except Exception as e:  # noqa: BLE001
            error_box(parent, "Xóa dữ liệu mẫu", e)
