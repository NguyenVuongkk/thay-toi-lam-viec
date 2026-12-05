"""Cửa sổ chính SMT Jig Manager: thanh điều hướng trái + các trang."""
from __future__ import annotations

import importlib
import sys
import traceback
from typing import Optional

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (QApplication, QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QListWidget,
                               QListWidgetItem, QMainWindow, QMessageBox, QStackedWidget, QTextBrowser,
                               QVBoxLayout, QWidget)

from ..db import Database, get_db
from .common import error_box
from .style import apply_style

APP_NAME = "SMT Jig Manager"

# (khóa, biểu tượng, tên, module, lớp)
# trang -> quyền xem (auth.PERMISSIONS)
PAGES = [
    ("dashboard", "🏠", "Bảng điều khiển", "page_dashboard", "DashboardPage"),
    ("orders", "📋", "Đơn hàng", "page_orders", "OrdersPage"),
    ("production", "🏭", "Sản xuất", "page_production", "ProductionPage"),
    ("purchasing", "📦", "Mua hàng & Kho", "page_purchasing", "PurchasingPage"),
    ("library", "🔧", "Thư viện linh kiện", "page_library", "LibraryPage"),
    ("reports", "📊", "Thống kê", "page_reports", "ReportsPage"),
    ("settings", "⚙", "Cài đặt", "page_settings", "SettingsPage"),
]

GUIDE_HTML = """
<h2>Quy trình làm một đơn hàng jig</h2>
<ol style="line-height:150%">
<li><b>Tạo đơn hàng</b> — trang <i>Đơn hàng</i> → <b>Đơn hàng mới</b>: chọn khách, loại jig, số lượng, ngày khách
    yêu cầu.</li>
<li><b>Nạp file bảng mạch</b> — ngay sau khi tạo đơn, chọn file của khách. <b>Bắt buộc:</b> Gerber (lớp viền + lớp
    kem/đồng) và file khoan. <b>Rất nên có:</b> Pick&amp;Place + BOM. Phần mềm tự phân tích kích thước, lỗ, linh kiện.</li>
<li><b>Xác nhận kích thước linh kiện</b> — tab <i>Bảng mạch</i>: các dòng tô vàng là linh kiện chưa rõ kích thước.
    Nhập L/W/H theo package; <b>thư viện tự học</b>, lần sau không hỏi lại.</li>
<li><b>Thiết kế sơ bộ</b> — tab <i>Thiết kế sơ bộ</i>: chỉnh tham số nếu cần, bấm <b>Tạo thiết kế sơ bộ</b>, xem
    bản vẽ PNG/PDF và danh sách chi tiết, vật tư.</li>
<li><b>Ước tính &amp; báo giá</b> — tab <i>Báo giá &amp; tiến độ</i>: bấm <b>Ước tính</b> để có giờ gia công, chi phí,
    giá đề xuất và <b>ngày có thể giao</b>; chốt đơn giá, bấm <b>Xuất báo giá PDF</b> gửi khách.</li>
<li><b>Khách đặt hàng</b> — bấm <b>KHÁCH ĐÃ ĐẶT HÀNG</b>: đơn chuyển sang <i>Chờ duyệt bản vẽ</i>; gửi bản vẽ sơ bộ cho
    khách.</li>
<li><b>Duyệt bản vẽ &amp; phát lệnh</b> — tab <i>Duyệt &amp; sản xuất</i>: khi khách đồng ý, bấm <b>DUYỆT BẢN VẼ</b>.
    Phần mềm xuất DXF, chương trình CNC Fanuc, lập vật tư, tạo đơn mua hàng và xếp lịch máy. Nếu khách muốn sửa:
    <b>Yêu cầu sửa bản vẽ</b> và tạo phiên bản mới.</li>
<li><b>Mua hàng &amp; nhận vật tư</b> — trang <i>Mua hàng &amp; Kho</i>: gửi PO cho nhà cung cấp, nhập kho khi hàng về.</li>
<li><b>Gia công &amp; lắp ráp</b> — trang <i>Sản xuất</i>: in phiếu công việc, thợ bấm Bắt đầu / Xong từng việc. Đơn tự
    chuyển <i>Đang lắp ráp</i> → <i>Chờ giao hàng</i>.</li>
<li><b>Giao hàng &amp; thu tiền</b> — tab <i>Giao hàng &amp; thanh toán</i>: bấm <b>Giao hàng &amp; in phiếu</b>, ghi nhận
    các lần khách thanh toán và theo dõi công nợ.</li>
</ol>
<p>Mẹo: thanh màu xanh <b>“Bước tiếp theo”</b> ở đầu cửa sổ đơn hàng luôn cho biết việc cần làm kế tiếp — bấm
<b>Đi tới bước này →</b>.</p>
"""


class PlaceholderPage(QWidget):
    """Trang giữ chỗ khi module trang chưa có hoặc lỗi khi nạp."""

    def __init__(self, title: str, detail: str = "", parent=None):
        super().__init__(parent)
        v = QVBoxLayout(self)
        v.setContentsMargins(16, 12, 16, 12)
        t = QLabel(title)
        t.setObjectName("pageTitle")
        v.addWidget(t)
        lb = QLabel("🚧  Đang phát triển — chức năng này sẽ có trong phiên bản tới.")
        lb.setStyleSheet("font-size:15px;color:#6b7280;margin-top:20px;")
        v.addWidget(lb)
        if detail:
            d = QLabel(detail)
            d.setStyleSheet("color:#9ca3af;font-size:11px;")
            d.setWordWrap(True)
            d.setTextInteractionFlags(Qt.TextSelectableByMouse)
            v.addWidget(d)
        v.addStretch(1)

    def refresh(self) -> None:
        pass


class MainWindow(QMainWindow):
    def __init__(self, db: Database, parent=None):
        super().__init__(parent)
        self.db = db
        self.order_windows: dict[int, QDialog] = {}
        self.setWindowTitle(APP_NAME)
        self.resize(1400, 900)

        central = QWidget()
        h = QHBoxLayout(central)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(0)
        side = QWidget()
        side.setFixedWidth(230)
        side.setStyleSheet("background:#1f2937;")
        sv = QVBoxLayout(side)
        sv.setContentsMargins(0, 0, 0, 0)
        sv.setSpacing(0)
        t = QLabel("SMT Jig Manager")
        t.setObjectName("navTitle")
        s = QLabel("Quản lý sản xuất jig SMT")
        s.setObjectName("navSub")
        sv.addWidget(t)
        sv.addWidget(s)
        self.nav = QListWidget()
        self.nav.setObjectName("nav")
        sv.addWidget(self.nav, 1)
        h.addWidget(side)
        self.stack = QStackedWidget()
        h.addWidget(self.stack, 1)
        self.setCentralWidget(central)

        from .. import auth
        self.pages: dict[str, QWidget] = {}
        for key, icon, name, mod, cls in PAGES:
            allowed = auth.can(db, f"page.{key}")
            page = self._make_page(name, mod, cls) if allowed else PlaceholderPage(name, "Tài khoản không có quyền.")
            self.pages[key] = page
            self.stack.addWidget(page)
            it = QListWidgetItem(f"{icon}   {name}")
            it.setData(Qt.UserRole, key)
            self.nav.addItem(it)
            it.setHidden(not allowed)
        self.nav.currentRowChanged.connect(self._on_nav)

        dash = self.pages["dashboard"]
        if hasattr(dash, "status_clicked"):
            dash.status_clicked.connect(self.show_orders)
        if hasattr(dash, "order_open"):
            dash.order_open.connect(self.open_order)
        orders = self.pages["orders"]
        if hasattr(orders, "order_open"):
            orders.order_open.connect(self.open_order)
        if hasattr(orders, "new_order_requested"):
            orders.new_order_requested.connect(self.new_order)

        self._build_menu()
        self._replaced = False
        self.user_lb = QLabel()
        self.statusBar().addPermanentWidget(self.user_lb)
        self._update_user_label()
        self.statusBar().showMessage(f"Dữ liệu: {db.path}")
        self.nav.setCurrentRow(next((i for i in range(self.nav.count()) if not self.nav.item(i).isHidden()), 0))
        # máy đang dùng (dùng chung qua mạng): báo "còn sống" mỗi phút
        self.hb_timer = QTimer(self)
        self.hb_timer.timeout.connect(self._heartbeat)
        self.hb_timer.start(60 * 1000)
        # tự sao lưu hằng ngày: kiểm tra mỗi giờ (phần mềm để mở qua đêm vẫn sao lưu ngày mới)
        self.backup_timer = QTimer(self)
        self.backup_timer.timeout.connect(self.auto_backup)
        self.backup_timer.start(60 * 60 * 1000)

    def _update_user_label(self) -> None:
        from .. import auth, localconfig
        u = self.db.current_user
        who = f"👤 {u.get('full_name') or u['username']} ({auth.ROLES.get(u['role'], u['role'])})" if u \
            else "👤 Chế độ 1 người"
        net = "  ·  🌐 Dữ liệu dùng chung" if localconfig.is_network_path(self.db.data_dir) else ""
        self.user_lb.setText(who + net)

    def _heartbeat(self) -> None:
        from .. import auth
        try:
            auth.heartbeat(self.db)
        except Exception:  # noqa: BLE001
            pass

    def switch_user(self) -> None:
        """Đăng xuất rồi đăng nhập tài khoản khác (dựng lại cửa sổ theo quyền mới)."""
        from .. import auth
        from .page_users import ask_login
        if not auth.has_users(self.db):
            QMessageBox.information(self, "Đổi người dùng", "Chưa có tài khoản nào. Tạo ở Cài đặt → "
                                    "Người dùng && dữ liệu dùng chung.")
            return
        if any(hasattr(d, "is_busy") and d.is_busy() for d in self.order_windows.values()):
            QMessageBox.warning(self, "Đang xử lý", "Một đơn hàng đang xử lý nền, vui lòng chờ xong.")
            return
        for d in list(self.order_windows.values()):
            d.close()
        auth.logout(self.db)
        self.hide()
        if not ask_login(self.db, None):
            self.close()
            QApplication.instance().quit()
            return
        auth.start_session(self.db)
        w = MainWindow(self.db)
        _WINDOWS.append(w)
        w.show()
        self._replaced = True
        self.close()

    def auto_backup(self) -> None:
        from ..datasafety import run_auto_backup
        try:
            p = run_auto_backup(self.db)
            if p:
                self.statusBar().showMessage(f"Đã tự sao lưu: {p}", 15000)
        except Exception as e:  # noqa: BLE001
            self.statusBar().showMessage(f"Tự sao lưu lỗi: {e}", 30000)

    # ------------------------------------------------------------------ trang
    def _make_page(self, name: str, mod: str, cls: str) -> QWidget:
        try:
            m = importlib.import_module(f"{__package__}.{mod}")
            return getattr(m, cls)(self.db, self)
        except ModuleNotFoundError as e:
            if e.name and e.name.endswith(mod):
                return PlaceholderPage(name)
            return PlaceholderPage(name, f"Lỗi nạp trang: {e}")
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            return PlaceholderPage(name, f"Lỗi khởi tạo trang: {e}")

    def _on_nav(self, row: int) -> None:
        if row < 0:
            return
        key = self.nav.item(row).data(Qt.UserRole)
        page = self.pages[key]
        self.stack.setCurrentWidget(page)
        self.refresh_page(page)

    def refresh_page(self, page: Optional[QWidget] = None) -> None:
        page = page or self.stack.currentWidget()
        if hasattr(page, "refresh"):
            try:
                page.refresh()
            except Exception as e:  # noqa: BLE001
                error_box(self, "Lỗi tải trang", e)

    def show_page(self, key: str) -> QWidget:
        keys = [p[0] for p in PAGES]
        self.nav.setCurrentRow(keys.index(key))
        return self.pages[key]

    def show_orders(self, status: Optional[str] = None) -> None:
        """Chuyển sang trang Đơn hàng, lọc theo trạng thái (dùng cho thẻ ở Bảng điều khiển)."""
        page = self.show_page("orders")
        if hasattr(page, "set_status_filter"):
            page.set_status_filter(status)

    # ------------------------------------------------------------------ đơn hàng
    def open_order(self, order_id: int, tab: Optional[int] = None, import_paths=None, thickness=None):
        """Mở (hoặc đưa lên trước) cửa sổ chi tiết đơn hàng. Trang khác gọi: self.window().open_order(id)."""
        from .order_dialogs import OrderDialog
        dlg = self.order_windows.get(int(order_id))
        try:
            if dlg is None or not dlg.isVisible():
                dlg = OrderDialog(self.db, int(order_id), self, tab=tab, import_paths=import_paths,
                                  thickness=thickness)
                dlg.setAttribute(Qt.WA_DeleteOnClose)
                dlg.changed.connect(lambda _id: self.refresh_page())
                dlg.destroyed.connect(lambda *_, i=int(order_id): self.order_windows.pop(i, None))
                self.order_windows[int(order_id)] = dlg
            elif tab is not None:
                dlg.tabs.setCurrentIndex(tab)
            dlg.show()
            dlg.raise_()
            dlg.activateWindow()
        except Exception as e:  # noqa: BLE001
            error_box(self, "Không mở được đơn hàng", e)
            return None
        return dlg

    def new_order(self) -> Optional[int]:
        from .order_dialogs import start_new_order
        oid = start_new_order(self, self.db, self.open_order)
        self.refresh_page()
        return oid

    # ------------------------------------------------------------------ menu
    def _build_menu(self) -> None:
        mb = self.menuBar()
        mf = mb.addMenu("&Tệp")
        a = QAction("Đơn hàng mới...", self)
        a.setShortcut("Ctrl+N")
        a.triggered.connect(self.new_order)
        mf.addAction(a)
        a = QAction("Làm mới trang", self)
        a.setShortcut("F5")
        a.triggered.connect(lambda: self.refresh_page())
        mf.addAction(a)
        mf.addSeparator()
        a = QAction("Sao lưu dữ liệu ngay", self)
        a.setShortcut("Ctrl+B")
        a.triggered.connect(lambda: self._data_tab().backup_now())
        mf.addAction(a)
        a = QAction("Khôi phục dữ liệu...", self)
        a.triggered.connect(lambda: self._data_tab().restore_from())
        mf.addAction(a)
        a = QAction("Nhật ký thao tác && sao lưu...", self)
        a.triggered.connect(self._data_tab)
        mf.addAction(a)
        from .. import auth
        from . import page_users as PU
        if not auth.can(self.db, "admin"):
            for act in mf.actions()[-2:]:
                act.setVisible(False)
        mf.addSeparator()
        a = QAction("Xuất Excel (khách hàng, đơn hàng, vật tư)...", self)
        a.triggered.connect(lambda: PU.export_excel_dialog(self.db, self))
        mf.addAction(a)
        a = QAction("Nhập từ Excel...", self)
        a.triggered.connect(lambda: (PU.import_excel_dialog(self.db, self), self.refresh_page()))
        a.setVisible(auth.can(self.db, "excel.import"))
        mf.addAction(a)
        a = QAction("Tạo file Excel mẫu để nhập...", self)
        a.triggered.connect(lambda: PU.excel_template_dialog(self))
        mf.addAction(a)
        mf.addSeparator()
        a = QAction("Đổi người dùng / Đăng xuất...", self)
        a.setShortcut("Ctrl+L")
        a.triggered.connect(self.switch_user)
        mf.addAction(a)
        a = QAction("Đổi mật khẩu của tôi...", self)
        a.triggered.connect(lambda: PU.change_my_password(self.db, self))
        mf.addAction(a)
        mf.addSeparator()
        a = QAction("Thoát", self)
        a.triggered.connect(self.close)
        mf.addAction(a)
        mh = mb.addMenu("Trợ &giúp")
        a = QAction("Hướng dẫn sử dụng", self)
        a.setShortcut("F1")
        a.triggered.connect(self.show_guide)
        mh.addAction(a)
        a = QAction("Hướng dẫn theo loại jig && vai trò", self)
        a.triggered.connect(lambda: self.guide_dialog(1).exec())
        mh.addAction(a)
        mh.addSeparator()
        a = QAction("Nạp dữ liệu mẫu (mỗi loại jig 1 đơn)...", self)
        a.triggered.connect(lambda: (PU.load_demo_dialog(self.db, self), self.refresh_page()))
        a.setVisible(auth.can(self.db, "order.create") and auth.can(self.db, "order.design"))
        mh.addAction(a)
        a = QAction("Xóa dữ liệu mẫu", self)
        a.triggered.connect(lambda: (PU.remove_demo_dialog(self.db, self), self.refresh_page()))
        a.setVisible(auth.can(self.db, "admin"))
        mh.addAction(a)
        mh.addSeparator()
        a = QAction("Mở thư mục dữ liệu", self)
        a.triggered.connect(self.open_data_dir)
        mh.addAction(a)
        a = QAction("Kiểm tra bản cập nhật...", self)
        a.triggered.connect(self.show_update)
        mh.addAction(a)
        mh.addSeparator()
        a = QAction("Giới thiệu", self)
        a.triggered.connect(self.show_about)
        mh.addAction(a)

    def _data_tab(self):
        page = self.show_page("settings")
        page.tabs.setCurrentWidget(page.data_tab)
        return page.data_tab

    def guide_dialog(self, tab: int = 0) -> QDialog:
        from PySide6.QtWidgets import QTabWidget
        dlg = QDialog(self)
        dlg.setWindowTitle("Hướng dẫn sử dụng")
        dlg.resize(860, 700)
        v = QVBoxLayout(dlg)
        tabs = QTabWidget()
        tb = QTextBrowser()
        tb.setHtml(GUIDE_HTML)
        tabs.addTab(tb, "Quy trình 10 bước")
        tb2 = QTextBrowser()
        tb2.setMarkdown(quick_guide_text())
        tabs.addTab(tb2, "Theo loại jig, vai trò, mạng, Excel")
        tabs.setCurrentIndex(tab)
        v.addWidget(tabs)
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.button(QDialogButtonBox.Close).setText("Đóng")
        bb.rejected.connect(dlg.reject)
        v.addWidget(bb)
        return dlg

    def show_guide(self) -> None:
        self.guide_dialog().exec()

    def open_data_dir(self) -> None:
        from ..documents.pdf import open_file
        if not open_file(self.db.data_dir):
            QMessageBox.information(self, "Thư mục dữ liệu", f"Dữ liệu được lưu tại:\n{self.db.data_dir}")

    def show_update(self) -> None:
        from .update_dialog import UpdateDialog
        UpdateDialog(self.db, self).exec()

    def show_about(self) -> None:
        from .. import __version__ as ver  # type: ignore[attr-defined]
        QMessageBox.about(self, "Giới thiệu",
                          f"<h3>{APP_NAME}</h3><p>Phiên bản {ver}</p>"
                          "<p>Phần mềm quản lý sản xuất cho xưởng thiết kế và gia công jig SMT: pallet hàn sóng, "
                          "carrier reflow, jig đỡ in kem, đồ gá router, jig lắp ráp.</p>"
                          "<p>Phân tích Gerber → thiết kế sơ bộ → báo giá → CAM/CNC Fanuc → mua hàng → "
                          "lập lịch → giao hàng.</p>"
                          f"<p style='color:gray'>Dữ liệu: {self.db.data_dir}</p>")

    def closeEvent(self, e):  # noqa: N802
        for dlg in list(self.order_windows.values()):
            if hasattr(dlg, "is_busy") and dlg.is_busy():
                QMessageBox.warning(self, "Đang xử lý", "Một đơn hàng đang xử lý nền, vui lòng chờ xong rồi thoát.")
                e.ignore()
                return
        if not self._replaced:
            from .. import auth
            try:
                auth.end_session(self.db)
            except Exception:  # noqa: BLE001
                pass
        super().closeEvent(e)


_WINDOWS: list = []     # giữ tham chiếu cửa sổ mới khi đổi người dùng


def quick_guide_text() -> str:
    """Hướng dẫn nhanh (markdown) đóng gói kèm phần mềm."""
    from pathlib import Path
    p = Path(__file__).resolve().parents[1] / "resources" / "huong_dan_nhanh.md"
    try:
        return p.read_text(encoding="utf-8")
    except OSError:
        return "Không tìm thấy file hướng dẫn huong_dan_nhanh.md"


def main() -> int:
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName("SMTJigManager")
    apply_style(app)
    try:
        db = open_db_checked()
        if not db.q1("SELECT 1 FROM component_lib LIMIT 1"):
            from ..library.components import ComponentLibrary
            ComponentLibrary(db).seed_builtin()
    except Exception as e:  # noqa: BLE001
        error_box(None, "Không mở được cơ sở dữ liệu", e)
        return 1
    from .. import auth
    from .page_users import ask_login
    if not ask_login(db):
        return 0
    try:
        auth.start_session(db)
    except Exception:  # noqa: BLE001
        pass
    w = MainWindow(db)
    w.show()
    rep = getattr(db, "startup_report", None)
    if rep is not None and (rep.repaired or not rep.ok):
        QMessageBox.warning(w, "Đã kiểm tra & sửa cơ sở dữ liệu", rep.text())
    QTimer.singleShot(3000, w.auto_backup)
    if "--no-update-check" not in sys.argv:
        from .update_dialog import start_auto_check
        QTimer.singleShot(8000, lambda: start_auto_check(w))
    return app.exec()


def open_db_checked() -> Database:
    """Kiểm tra + sửa CSDL trước khi mở, ghi kết quả vào nhật ký nếu có sửa."""
    import sqlite3
    from ..datasafety import check_and_repair
    from ..db import default_data_dir
    path = default_data_dir() / "smtjig.db"
    bdir = ""
    try:  # đọc thư mục sao lưu người dùng đã chọn (nếu CSDL còn đọc được)
        c = sqlite3.connect(str(path))
        r = c.execute("SELECT value FROM settings WHERE key='backup_dir'").fetchone()
        c.close()
        bdir = r[0] if r and r[0] else ""
    except sqlite3.Error:
        pass
    rep = check_and_repair(path, bdir)
    db = get_db(path)
    db.startup_report = rep
    try:   # chuyển thư mục dữ liệu (máy khác / thư mục mạng) → sửa đường dẫn file đã lưu
        n = db.auto_relink()
        if n:
            db.log_action("system", "relink", None, str(db.data_dir), f"Sửa {n} đường dẫn file theo thư mục mới")
    except Exception:  # noqa: BLE001
        pass
    if rep.repaired or not rep.ok:
        db.log_action("system", "check", None, "", rep.text())
    return db
