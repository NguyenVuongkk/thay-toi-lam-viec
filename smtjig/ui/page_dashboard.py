"""Bảng điều khiển: số đơn theo trạng thái, đơn đang chạy, cảnh báo, mức tải máy."""
from __future__ import annotations

from datetime import date

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QGridLayout, QGroupBox, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
                               QProgressBar, QPushButton, QSplitter, QVBoxLayout, QWidget)

from .. import orders as O
from ..db import Database
from ..documents.fmt import parse_date
from ..models import ORDER_STATUSES
from .common import STATUS_COLORS, DataTable, error_box, fmt_dt
from .order_widgets import ClickableCard, make_table

CARD_STATUSES = ["quoting", "design_review", "machining", "assembly", "waiting_delivery", "delivered"]


class DashboardPage(QWidget):
    """Trang tổng quan. Tín hiệu: status_clicked(status) để lọc trang Đơn hàng, order_open(order_id)."""

    status_clicked = Signal(str)
    order_open = Signal(int)

    def __init__(self, db: Database, parent=None):
        super().__init__(parent)
        self.db = db
        v = QVBoxLayout(self)
        v.setContentsMargins(16, 12, 16, 12)
        top = QHBoxLayout()
        t = QLabel("Bảng điều khiển")
        t.setObjectName("pageTitle")
        top.addWidget(t)
        top.addStretch(1)
        self.today_lb = QLabel()
        self.today_lb.setStyleSheet("color:#6b7280;")
        top.addWidget(self.today_lb)
        b = QPushButton("⟳ Làm mới")
        b.clicked.connect(self.refresh)
        top.addWidget(b)
        v.addLayout(top)

        cards = QHBoxLayout()
        cards.setSpacing(10)
        self.cards: dict[str, QLabel] = {}
        for st in CARD_STATUSES:
            c = ClickableCard()
            c.setObjectName("card")
            c.setCursor(Qt.PointingHandCursor)
            c.setToolTip(f"Bấm để xem các đơn '{ORDER_STATUSES[st]}'")
            col = STATUS_COLORS.get(st, "#6b7280")
            c.setStyleSheet(f"QFrame#card {{ background:white; border:1px solid #d6dbe3; border-left:5px solid {col};"
                            f" border-radius:8px; }} QFrame#card:hover {{ background:#f8fafc; }}")
            cl = QVBoxLayout(c)
            cl.setContentsMargins(12, 8, 12, 8)
            n = QLabel("0")
            n.setStyleSheet(f"font-size:28px;font-weight:700;color:{col};")
            lb = QLabel(ORDER_STATUSES[st])
            lb.setStyleSheet("color:#374151;font-weight:600;")
            cl.addWidget(n)
            cl.addWidget(lb)
            c.clicked.connect(lambda s=st: self.status_clicked.emit(s))
            self.cards[st] = n
            cards.addWidget(c, 1)
        v.addLayout(cards)

        split = QSplitter(Qt.Horizontal)
        g1 = QGroupBox("Đơn đang chạy  (nhấp đúp để mở)")
        l1 = QVBoxLayout(g1)
        self.t_run = make_table([
            ("code", "Mã đơn"), ("customer_name", "Khách hàng"), ("jig_type_name", "Loại jig"), ("quantity", "SL"),
            ("status_name", "Trạng thái"), ("due_date", "Hạn giao", lambda v: fmt_dt(v, False)),
            ("progress", "Tiến độ", lambda v: "" if v is None else f"{v:.0f}%"),
            ("est_finish", "Xong dự kiến", lambda v: fmt_dt(v, False)), ("late_flag", "Trễ"),
        ], stretch=1)
        self.t_run.model_.row_background = lambda r: "#fee2e2" if r.get("late") else None
        self.t_run.model_.row_color = lambda r: "#991b1b" if r.get("late") else None
        self.t_run.doubleClicked.connect(self._open_selected)
        l1.addWidget(self.t_run)
        split.addWidget(g1)

        right = QWidget()
        rv = QVBoxLayout(right)
        rv.setContentsMargins(0, 0, 0, 0)
        g2 = QGroupBox("Cảnh báo")
        l2 = QVBoxLayout(g2)
        self.alerts = QListWidget()
        self.alerts.setWordWrap(True)
        self.alerts.itemDoubleClicked.connect(self._alert_open)
        l2.addWidget(self.alerts)
        rv.addWidget(g2, 3)
        g3 = QGroupBox("Mức tải máy")
        self.load_grid = QGridLayout(g3)
        self.load_grid.setColumnStretch(1, 1)
        rv.addWidget(g3, 2)
        split.addWidget(right)
        split.setSizes([900, 420])
        v.addWidget(split, 1)

    # ------------------------------------------------------------------
    def _open_selected(self, _idx=None) -> None:
        r = self.t_run.selected_row()
        if r:
            self.order_open.emit(int(r["id"]))

    def _alert_open(self, it: QListWidgetItem) -> None:
        oid = it.data(Qt.UserRole)
        if oid:
            self.order_open.emit(int(oid))

    def refresh(self) -> None:
        try:
            self._refresh()
        except Exception as e:  # noqa: BLE001
            error_box(self, "Lỗi tải bảng điều khiển", e)

    def _refresh(self) -> None:
        from ..planning.scheduler import order_progress
        from ..planning.risk import late_risks
        from ..reports.stats import order_counts_by_status
        today = date.today()
        self.today_lb.setText(f"Hôm nay: {today:%d/%m/%Y}   ")
        counts = order_counts_by_status(self.db)
        for st, lb in self.cards.items():
            lb.setText(str(counts.get(st, 0)))

        rows = O.list_orders(self.db, status=list(O.OPEN_STATUSES))
        try:
            risks = late_risks(self.db)
        except Exception:  # noqa: BLE001
            risks = []
        risk_by_id = {x["id"]: x for x in risks}
        for r in rows:
            pr = order_progress(self.db, r["id"])
            r["progress"] = pr["percent"] if pr["jobs_total"] else None
            r["est_finish"] = pr["est_delivery"] or pr["est_finish"]
            due = parse_date(r["due_date"])
            est = parse_date(r["est_finish"]) if r["est_finish"] else None
            rk = risk_by_id.get(r["id"])
            if rk and rk.get("est_delivery"):
                r["est_finish"] = rk["est_delivery"]
            r["late"] = bool(r["overdue"] or (due and est and est > due) or (rk and rk["level"] != "medium"))
            r["late_flag"] = (rk["level_name"] if rk else
                              ("TRỄ HẠN" if r["overdue"] else ("Có nguy cơ" if r["late"] else "")))
        rows.sort(key=lambda r: (not r["late"], str(r["due_date"] or "9999")))
        self.t_run.set_rows(rows)

        self.alerts.clear()

        def add(text: str, color: str, oid=None):
            it = QListWidgetItem(text)
            it.setForeground(QColor(color))
            if oid:
                it.setData(Qt.UserRole, oid)
                it.setToolTip("Nhấp đúp để mở đơn hàng")
            self.alerts.addItem(it)

        icons = {"late": ("⛔", "#b91c1c"), "high": ("⚠", "#c2410c"), "medium": ("⏳", "#a16207")}
        for rk in risks:
            ic, col = icons[rk["level"]]
            add(f"{ic} Đơn {rk['code']} ({rk['customer_name']}) {rk['level_name']} — hạn {fmt_dt(rk['due_date'])}: "
                + "; ".join(rk["reasons"]), col, rk["id"])
        try:
            from ..purchasing.service import order_material_status
            for r in rows:
                if r["status"] not in ("machining", "assembly"):
                    continue
                ms = order_material_status(self.db, r["id"])
                if ms["planned"] and not ms["ready"]:
                    codes = ", ".join(m["code"] for m in ms["missing"][:3]) + ("…" if len(ms["missing"]) > 3 else "")
                    add(f"📦 Đơn {r['code']}: vật tư chưa về ({codes}) — dự kiến {fmt_dt(ms['expected_date'])}",
                        "#b45309", r["id"])
        except Exception as e:  # noqa: BLE001
            add(f"Không kiểm tra được vật tư: {e}", "#6b7280")
        for po in self.db.q("""SELECT po.code, po.expected_date, s.name AS supplier FROM purchase_orders po
                               LEFT JOIN suppliers s ON s.id=po.supplier_id
                               WHERE po.status IN ('sent','partial') AND po.expected_date IS NOT NULL
                               AND po.expected_date < ? ORDER BY po.expected_date""", (today.isoformat(),)):
            add(f"🧾 PO {po['code']} ({po['supplier'] or 'chưa chọn NCC'}) quá hạn giao từ "
                f"{fmt_dt(po['expected_date'])}", "#7c2d12")
        n_draft = self.db.q1("SELECT COUNT(*) n FROM purchase_orders WHERE status='draft'")["n"]
        if n_draft:
            add(f"📝 Có {n_draft} đơn mua hàng nháp chưa gửi nhà cung cấp (trang Mua hàng & Kho)", "#1e40af")
        n_review = counts.get("design_review", 0)
        if n_review:
            add(f"✎ {n_review} đơn đang chờ khách duyệt bản vẽ", "#b45309")
        try:
            from ..costdata import assumed_items
            n_ass = len(assumed_items(self.db))
            if n_ass:
                add(f"💲 Còn {n_ass} mục giá phôi / giờ máy / nhân công là SỐ GIẢ ĐỊNH — báo giá chưa chính xác "
                    "(Cài đặt › Vật liệu, Máy CNC, Lịch làm việc & chi phí)", "#6d28d9")
        except Exception:  # noqa: BLE001
            pass
        if self.alerts.count() == 0:
            add("✓ Không có cảnh báo.", "#15803d")

        self._refresh_load()

    def _refresh_load(self) -> None:
        from ..reports.stats import machine_utilization
        g = self.load_grid
        while g.count():
            w = g.takeAt(0).widget()
            if w:
                w.deleteLater()
        for r in range(g.rowCount()):
            g.setRowStretch(r, 0)
        hdr = [QLabel("Máy"), QLabel("Sử dụng 30 ngày qua"), QLabel("Việc đang chờ")]
        for i, h in enumerate(hdr):
            h.setStyleSheet("color:#6b7280;font-weight:600;")
            g.addWidget(h, 0, i)
        queue = {r["machine_id"]: (r["n"], r["m"]) for r in self.db.q(
            "SELECT machine_id, COUNT(*) n, COALESCE(SUM(est_minutes),0) m FROM production_jobs "
            "WHERE status!='done' AND machine_id IS NOT NULL GROUP BY machine_id")}
        for i, m in enumerate(machine_utilization(self.db, 30), start=1):
            g.addWidget(QLabel(m["name"]), i, 0)
            pb = QProgressBar()
            pb.setRange(0, 100)
            pb.setValue(int(min(100, m["utilization"])))
            pb.setFormat(f"{m['utilization']:.0f}%")
            g.addWidget(pb, i, 1)
            n, mins = queue.get(m["machine_id"], (0, 0))
            lb = QLabel(f"{n} việc · {mins / 60:.1f} giờ" if n else "trống")
            lb.setStyleSheet("color:#1e40af;" if n else "color:#15803d;")
            g.addWidget(lb, i, 2)
        g.setRowStretch(g.rowCount(), 1)
