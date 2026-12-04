"""Trang Đơn hàng: tìm kiếm, lọc trạng thái, tạo / mở / hủy đơn."""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget

from .. import orders as O
from ..db import Database
from ..models import ORDER_STATUSES
from .common import STATUS_COLORS, DataTable, confirm, error_box, fmt_dt, money
from .order_widgets import hint, make_table
from .style import set_kind

OPEN_KEY = "__open__"


class OrdersPage(QWidget):
    """Danh sách đơn hàng. Tín hiệu order_open(order_id), new_order_requested()."""

    order_open = Signal(int)
    new_order_requested = Signal()

    def __init__(self, db: Database, parent=None):
        super().__init__(parent)
        self.db = db
        v = QVBoxLayout(self)
        v.setContentsMargins(16, 12, 16, 12)
        top = QHBoxLayout()
        t = QLabel("Đơn hàng")
        t.setObjectName("pageTitle")
        top.addWidget(t)
        top.addStretch(1)
        self.b_new = set_kind(QPushButton("＋  Đơn hàng mới"), "primary")
        self.b_new.clicked.connect(self.new_order_requested.emit)
        top.addWidget(self.b_new)
        v.addLayout(top)
        v.addWidget(hint("Quy trình: <b>Đơn mới</b> → nạp file bảng mạch → thiết kế sơ bộ → báo giá → khách đặt "
                         "→ duyệt bản vẽ & phát lệnh sản xuất → giao hàng. Nhấp đúp một đơn để làm tiếp bước kế tiếp."))
        bar = QHBoxLayout()
        bar.addWidget(QLabel("Tìm:"))
        self.search = QLineEdit()
        self.search.setPlaceholderText("Mã đơn, tên khách, tên bảng mạch, ghi chú...")
        self.search.setClearButtonEnabled(True)
        bar.addWidget(self.search, 2)
        bar.addWidget(QLabel("Trạng thái:"))
        self.status = QComboBox()
        self.status.addItem("Tất cả", None)
        self.status.addItem("Đang thực hiện (chưa giao)", OPEN_KEY)
        for k, n in ORDER_STATUSES.items():
            self.status.addItem(n, k)
        bar.addWidget(self.status, 1)
        self.b_open = QPushButton("Mở")
        self.b_open.clicked.connect(self._open_selected)
        self.b_cancel = set_kind(QPushButton("Hủy đơn"), "danger")
        self.b_cancel.clicked.connect(self.cancel_selected)
        bar.addWidget(self.b_open)
        bar.addWidget(self.b_cancel)
        v.addLayout(bar)
        self.table = make_table([
            ("code", "Mã đơn"), ("created_at", "Ngày tạo", lambda x: fmt_dt(x, False)),
            ("customer_name", "Khách hàng"), ("jig_type_name", "Loại jig"), ("board_name", "Bảng mạch"),
            ("quantity", "SL"), ("status_name", "Trạng thái"),
            ("requested_date", "Khách yêu cầu", lambda x: fmt_dt(x, False)),
            ("promised_date", "Hứa giao", lambda x: fmt_dt(x, False)),
            ("amount", "Giá trị", money), ("delivered_qty", "Đã giao"),
        ])
        self.table.model_.row_color = lambda r: "#b91c1c" if r.get("overdue") else STATUS_COLORS.get(r["status"])
        self.table.model_.row_background = lambda r: "#fee2e2" if r.get("overdue") else None
        self.table.doubleClicked.connect(self._open_selected)
        self.table.selectionModel().selectionChanged.connect(lambda *_: self._update_buttons())
        v.addWidget(self.table, 1)
        self.count_lb = QLabel()
        self.count_lb.setStyleSheet("color:#6b7280;")
        v.addWidget(self.count_lb)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(250)
        self._timer.timeout.connect(self.refresh)
        self.search.textChanged.connect(lambda _: self._timer.start())
        self.status.currentIndexChanged.connect(lambda _: self.refresh())
        self._update_buttons()

    def set_status_filter(self, status) -> None:
        i = self.status.findData(status)
        self.status.setCurrentIndex(max(0, i))
        self.refresh()

    def refresh(self) -> None:
        st = self.status.currentData()
        if st == OPEN_KEY:
            st = list(O.OPEN_STATUSES)
        try:
            rows = O.list_orders(self.db, status=st, search=self.search.text().strip())
        except Exception as e:  # noqa: BLE001
            error_box(self, "Lỗi tải đơn hàng", e)
            return
        self.table.set_rows(rows)
        late = sum(1 for r in rows if r["overdue"])
        self.count_lb.setText(f"{len(rows)} đơn hàng" + (f" — {late} đơn trễ hạn (tô đỏ)" if late else ""))
        self._update_buttons()

    def _update_buttons(self) -> None:
        r = self.table.selected_row()
        self.b_open.setEnabled(r is not None)
        self.b_cancel.setEnabled(bool(r and r["status"] not in ("delivered", "cancelled")))

    def _open_selected(self, *_):
        r = self.table.selected_row()
        if r:
            self.order_open.emit(int(r["id"]))

    def cancel_selected(self) -> None:
        r = self.table.selected_row()
        if not r:
            return
        if not confirm(self, "Hủy đơn hàng", f"Hủy đơn {r['code']} của {r['customer_name']}?\n"
                                             "Đơn sẽ chuyển sang 'Đã hủy' (vẫn giữ lịch sử)."):
            return
        self.do_cancel(int(r["id"]))

    def do_cancel(self, order_id: int) -> None:
        try:
            O.set_status(self.db, order_id, "cancelled", "người dùng hủy")
            # trả lại vật tư đã giữ cho đơn và xếp lại lịch máy (lịch bỏ qua đơn đã hủy)
            from ..planning.scheduler import reschedule
            from ..purchasing.service import _release_order
            _release_order(self.db, order_id)
            reschedule(self.db)
        except Exception as e:  # noqa: BLE001
            error_box(self, "Không hủy được đơn", e)
            return
        self.refresh()
