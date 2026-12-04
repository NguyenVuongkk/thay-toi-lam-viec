"""Trang Thống kê: doanh thu / chi phí / lợi nhuận theo năm, khách hàng, máy; nhập chi phí; thanh toán."""
from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (QComboBox, QDateEdit, QDoubleSpinBox, QFileDialog, QFrame, QGridLayout, QGroupBox, QHeaderView,
                               QHBoxLayout, QLabel, QLineEdit, QMessageBox, QSpinBox, QSplitter, QTabWidget,
                               QVBoxLayout, QWidget)

from ..db import Database
from ..orders import add_expense
from ..reports import stats as R
from .common import busy, confirm, error_box, fmt_dt, info_box, money
from .page_production import BLUE, GREEN, ColorTable, make_button
from .page_settings import VN_LOCALE

# Nhóm chi phí nhập tay hằng tháng (nhóm "purchase" do nhập kho tự ghi)
MANUAL_COST_CATS = [("electricity", "Tiền điện"), ("labor", "Lương / nhân công"), ("tooling", "Dao cụ"),
                    ("rent", "Thuê xưởng / mặt bằng"), ("material", "Vật liệu"), ("other", "Khác")]


def _pct(v) -> str:
    try:
        return f"{float(v):.1f} %"
    except (TypeError, ValueError):
        return ""


class StatCard(QFrame):
    def __init__(self, title: str, color: str, parent=None):
        super().__init__(parent)
        self.setObjectName("card")
        self.setStyleSheet(f"QFrame#card{{background:#ffffff; border:1px solid #d1d5db; border-left:6px solid {color};"
                           "border-radius:6px;}")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 8, 12, 8)
        self.lb_title = QLabel(title)
        self.lb_title.setStyleSheet("color:#4b5563; font-size:13px; border:none;")
        self.lb_value = QLabel("0")
        self.lb_value.setStyleSheet(f"color:{color}; font-size:22px; font-weight:700; border:none;")
        self.lb_sub = QLabel("")
        self.lb_sub.setStyleSheet("color:#6b7280; font-size:12px; border:none;")
        lay.addWidget(self.lb_title)
        lay.addWidget(self.lb_value)
        lay.addWidget(self.lb_sub)

    def set(self, value: str, sub: str = "") -> None:
        self.lb_value.setText(value)
        self.lb_sub.setText(sub)


class MonthChart(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
        from matplotlib.figure import Figure
        self.figure = Figure(figsize=(8, 3.4), dpi=96)
        self.canvas = FigureCanvasQTAgg(self.figure)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.canvas)
        self.setMinimumHeight(240)

    def plot(self, year: int, rev: list[float], cost: list[float]) -> None:
        import numpy as np
        from matplotlib.ticker import FuncFormatter
        prof = [r - c for r, c in zip(rev, cost)]
        fig = self.figure
        fig.clear()
        ax = fig.add_subplot(111)
        x = np.arange(12)
        w = 0.38
        ax.bar(x - w / 2, rev, w, label="Doanh thu", color="#2E75B6")
        ax.bar(x + w / 2, cost, w, label="Chi phí", color="#ED7D31")
        ax.plot(x, prof, marker="o", color="#2F9E44", linewidth=2, label="Lợi nhuận")
        ax.axhline(0, color="#999999", linewidth=0.8)
        ax.set_xticks(x)
        ax.set_xticklabels([f"T{m}" for m in range(1, 13)], fontsize=9)
        ax.yaxis.set_major_formatter(FuncFormatter(R._short_money))
        ax.tick_params(axis="y", labelsize=8)
        ax.set_title(f"Doanh thu – Chi phí – Lợi nhuận năm {year}", fontsize=11, fontweight="bold")
        ax.grid(axis="y", alpha=0.3)
        ax.spines[["top", "right"]].set_visible(False)
        ax.legend(loc="upper left", frameon=False, fontsize=9, ncol=3)
        try:
            fig.tight_layout()
        except Exception:  # noqa: BLE001
            pass
        self.canvas.draw_idle()


class ReportsPage(QWidget):
    def __init__(self, db: Database, parent=None):
        super().__init__(parent)
        self.db = db
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 12)
        head = QHBoxLayout()
        title = QLabel("Thống kê kinh doanh")
        title.setStyleSheet("font-size:20px; font-weight:700;")
        head.addWidget(title)
        head.addStretch(1)
        head.addWidget(QLabel("Năm:"))
        self.sp_year = QSpinBox()
        self.sp_year.setRange(2000, 2100)
        self.sp_year.setValue(date.today().year)
        self.sp_year.setMinimumWidth(90)
        self.sp_year.valueChanged.connect(lambda *_: self.refresh())
        head.addWidget(self.sp_year)
        head.addWidget(make_button("Xuất Excel", self.export_excel, "Báo cáo năm đầy đủ ra file Excel", GREEN))
        lay.addLayout(head)

        cards = QHBoxLayout()
        self.card_rev = StatCard("Doanh thu (theo ngày giao)", "#1d4ed8")
        self.card_cost = StatCard("Chi phí", "#c2410c")
        self.card_profit = StatCard("Lợi nhuận", "#15803d")
        self.card_orders = StatCard("Số đơn đã giao", "#7c3aed")
        for c in (self.card_rev, self.card_cost, self.card_profit, self.card_orders):
            cards.addWidget(c)
        lay.addLayout(cards)

        self.tabs = QTabWidget()
        lay.addWidget(self.tabs, 1)
        self.tabs.addTab(self._build_overview(), "Tổng quan")
        self.tabs.addTab(self._build_expenses(), "Chi phí")
        self.tabs.addTab(self._build_payments(), "Thanh toán")
        self.refresh()

    def year(self) -> int:
        return int(self.sp_year.value())

    # ------------------------------------------------------------------ tổng quan
    def _build_overview(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        split = QSplitter(Qt.Vertical)
        top = QWidget()
        tl = QHBoxLayout(top)
        tl.setContentsMargins(0, 0, 0, 0)
        self.chart = MonthChart()
        tl.addWidget(self.chart, 3)
        right = QVBoxLayout()
        g1 = QGroupBox("Khách hàng doanh thu cao nhất")
        l1 = QVBoxLayout(g1)
        self.tbl_cust = ColorTable([("rank", "#"), ("name", "Khách hàng"), ("orders", "Số đơn"),
                                    ("qty", "Số bộ"), ("revenue", "Doanh thu", money)])
        l1.addWidget(self.tbl_cust)
        g2 = QGroupBox("Mức sử dụng máy 30 ngày gần nhất")
        l2 = QVBoxLayout(g2)
        self.tbl_mach = ColorTable([("name", "Máy"), ("jobs", "Số việc"), ("busy_h", "Giờ chạy"),
                                    ("avail_h", "Giờ khả dụng"), ("utilization", "Tỷ lệ", _pct)])
        l2.addWidget(self.tbl_mach)
        right.addWidget(g1)
        right.addWidget(g2)
        tl.addLayout(right, 2)
        split.addWidget(top)
        self.tbl_month = ColorTable([("month", "Tháng")])
        self.tbl_month.setSortingEnabled(False)
        split.addWidget(self.tbl_month)
        split.setSizes([330, 300])
        lay.addWidget(split)
        return w

    def _make_month_columns(self, cats: list[str]) -> list[tuple]:
        cols = [("month", "Tháng"), ("rev", "Doanh thu", money), ("pay", "Thu tiền", money)]
        cols += [(f"c_{c}", f"CP {R.COST_CATEGORIES.get(c, c)}", money) for c in cats]
        cols += [("cost", "Tổng chi phí", money), ("profit", "Lợi nhuận", money)]
        return cols

    def refresh_overview(self) -> None:
        y = self.year()
        rev, pay = R.monthly_revenue(self.db, y), R.monthly_payments(self.db, y)
        costs = R.monthly_costs(self.db, y)
        cats = sorted(costs, key=lambda k: list(R.COST_CATEGORIES).index(k) if k in R.COST_CATEGORIES else 99)
        tot = R.monthly_total_costs(self.db, y)
        rows = []
        for m in range(12):
            r = {"month": f"Tháng {m + 1}", "rev": rev[m], "pay": pay[m], "cost": tot[m], "profit": rev[m] - tot[m]}
            for c in cats:
                r[f"c_{c}"] = costs[c][m]
            rows.append(r)
        total = {"month": "CẢ NĂM", "rev": sum(rev), "pay": sum(pay), "cost": sum(tot),
                 "profit": sum(rev) - sum(tot), "_total": True}
        for c in cats:
            total[f"c_{c}"] = sum(costs[c])
        rows.append(total)
        cols = self._make_month_columns(cats)
        self.tbl_month.model_.beginResetModel()
        self.tbl_month.model_.columns = cols
        self.tbl_month.model_.endResetModel()
        self.tbl_month.set_style(fg=lambda r: "#c62828" if r.get("profit", 0) < 0 else None,
                                 bold=lambda r: bool(r.get("_total")),
                                 bg=lambda r: "#dbeafe" if r.get("_total") else None)
        self.tbl_month.set_rows(rows)
        self.tbl_month.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.chart.plot(y, rev, tot)

        s = R.year_summary(self.db, y)
        n_orders = self.db.q1("SELECT COUNT(DISTINCT order_id) n, COALESCE(SUM(qty),0) q FROM deliveries "
                              "WHERE substr(delivered_at,1,4)=?", (f"{y:04d}",))
        self.card_rev.set(money(s["revenue"]), f"Đã thu: {money(s['payments'])}")
        self.card_cost.set(money(s["costs"]))
        margin = (100 * s["profit"] / s["revenue"]) if s["revenue"] else 0
        self.card_profit.set(money(s["profit"]), f"Tỷ suất: {margin:.1f} %" if s["revenue"] else "")
        self.card_profit.lb_value.setStyleSheet(
            f"color:{'#15803d' if s['profit'] >= 0 else '#c62828'}; font-size:22px; font-weight:700; border:none;")
        self.card_orders.set(str(n_orders["n"]), f"{n_orders['q']} bộ jig")

        self.tbl_cust.set_rows([dict(c, rank=i) for i, c in enumerate(R.top_customers(self.db, y, 10), 1)])
        mach = []
        for m in R.machine_utilization(self.db, 30):
            mach.append(dict(m, busy_h=round(m["busy_minutes"] / 60, 1), avail_h=round(m["available_minutes"] / 60, 1)))
        self.tbl_mach.set_rows(mach)

    def export_excel(self, path: Optional[str] = None) -> Optional[Path]:
        y = self.year()
        if not path:
            path, _ = QFileDialog.getSaveFileName(self, "Xuất báo cáo Excel", f"BaoCao_{y}.xlsx", "Excel (*.xlsx)")
        if not path:
            return None
        if not path.lower().endswith(".xlsx"):
            path += ".xlsx"
        try:
            p = busy(lambda: R.export_report_xlsx(self.db, y, path))
        except Exception as e:  # noqa: BLE001
            error_box(self, "Không xuất được Excel", e)
            return None
        info_box(self, "Đã xuất Excel", f"Đã lưu báo cáo năm {y}:\n{p}")
        return Path(p)

    # ------------------------------------------------------------------ chi phí
    def _build_expenses(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        box = QGroupBox("Nhập chi phí (tiền điện, lương, dao cụ, thuê xưởng...)")
        g = QGridLayout(box)
        self.de_exp = QDateEdit(QDate.currentDate())
        self.de_exp.setCalendarPopup(True)
        self.de_exp.setDisplayFormat("dd/MM/yyyy")
        self.cb_exp_cat = QComboBox()
        for k, v in MANUAL_COST_CATS:
            self.cb_exp_cat.addItem(v, k)
        self.sp_exp_amount = QDoubleSpinBox()
        self.sp_exp_amount.setRange(0, 1e12)
        self.sp_exp_amount.setDecimals(0)
        self.sp_exp_amount.setSingleStep(100000)
        self.sp_exp_amount.setGroupSeparatorShown(True)
        self.sp_exp_amount.setSuffix(" đ")
        self.sp_exp_amount.setLocale(VN_LOCALE)
        self.sp_exp_amount.setMinimumWidth(180)
        self.sp_exp_amount.setAlignment(Qt.AlignRight)
        self.ed_exp_note = QLineEdit()
        self.ed_exp_note.setPlaceholderText("Ví dụ: Tiền điện tháng 11, hóa đơn số ...")
        g.addWidget(QLabel("Ngày chi:"), 0, 0)
        g.addWidget(self.de_exp, 0, 1)
        g.addWidget(QLabel("Nhóm chi phí:"), 0, 2)
        g.addWidget(self.cb_exp_cat, 0, 3)
        g.addWidget(QLabel("Số tiền:"), 0, 4)
        g.addWidget(self.sp_exp_amount, 0, 5)
        g.addWidget(QLabel("Ghi chú:"), 1, 0)
        g.addWidget(self.ed_exp_note, 1, 1, 1, 4)
        g.addWidget(make_button("Thêm chi phí", self.add_expense_clicked, style=GREEN), 1, 5)
        g.setColumnStretch(6, 1)
        lay.addWidget(box)
        bar = QHBoxLayout()
        bar.addWidget(QLabel("Tháng:"))
        self.cb_exp_month = QComboBox()
        self.cb_exp_month.addItem("Cả năm", None)
        for m in range(1, 13):
            self.cb_exp_month.addItem(f"Tháng {m}", m)
        self.cb_exp_month.currentIndexChanged.connect(lambda *_: self.refresh_expenses())
        bar.addWidget(self.cb_exp_month)
        bar.addWidget(make_button("Xóa chi phí đã chọn", self.delete_expense))
        bar.addStretch(1)
        self.lb_exp_total = QLabel()
        self.lb_exp_total.setStyleSheet("font-weight:600;")
        bar.addWidget(self.lb_exp_total)
        lay.addLayout(bar)
        self.tbl_exp = ColorTable([("spent_at", "Ngày", lambda v: fmt_dt(v, False)),
                                  ("category", "Nhóm", lambda v: R.COST_CATEGORIES.get(v, v or "")),
                                  ("amount", "Số tiền", money), ("note", "Ghi chú"), ("order_code", "Đơn hàng"),
                                  ("po_code", "PO")])
        lay.addWidget(self.tbl_exp, 1)
        return w

    def add_expense_clicked(self) -> Optional[int]:
        amount = float(self.sp_exp_amount.value())
        if amount <= 0:
            QMessageBox.warning(self, "Chưa nhập số tiền", "Số tiền chi phí phải lớn hơn 0.")
            return None
        d = self.de_exp.date().toPython()
        eid = add_expense(self.db, self.cb_exp_cat.currentData(), amount, spent_at=f"{d.isoformat()} 00:00:00",
                          note=self.ed_exp_note.text().strip())
        self.sp_exp_amount.setValue(0)
        self.ed_exp_note.clear()
        if d.year != self.year():
            self.sp_year.setValue(d.year)  # tự refresh
        else:
            self.refresh()
        return eid

    def refresh_expenses(self) -> None:
        y = self.year()
        m = self.cb_exp_month.currentData()
        prefix = f"{y:04d}-{m:02d}" if m else f"{y:04d}"
        rows = [dict(r) for r in self.db.q(
            """SELECT e.*, o.code AS order_code, p.code AS po_code FROM expenses e
               LEFT JOIN orders o ON o.id=e.order_id LEFT JOIN purchase_orders p ON p.id=e.po_id
               WHERE substr(e.spent_at,1,?)=? ORDER BY e.spent_at DESC, e.id DESC""", (len(prefix), prefix))]
        self.tbl_exp.set_rows(rows)
        self.lb_exp_total.setText(f"{len(rows)} khoản • tổng {money(sum(r['amount'] for r in rows))}")

    def delete_expense(self) -> bool:
        r = self.tbl_exp.selected_row()
        if not r:
            info_box(self, "Chưa chọn", "Hãy chọn một khoản chi phí.")
            return False
        msg = f"Xóa khoản chi {money(r['amount'])} ({R.COST_CATEGORIES.get(r['category'], r['category'])})?"
        if r.get("po_id"):
            msg += "\n\nKhoản này được ghi tự động khi nhập kho PO — chỉ xóa nếu ghi nhầm."
        if not confirm(self, "Xóa chi phí", msg):
            return False
        self.db.x("DELETE FROM expenses WHERE id=?", (r["id"],))
        self.refresh()
        return True

    # ------------------------------------------------------------------ thanh toán
    def _build_payments(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        self.lb_pay = QLabel()
        self.lb_pay.setStyleSheet("font-weight:600;")
        lay.addWidget(self.lb_pay)
        self.tbl_pay = ColorTable([("paid_at", "Ngày thu", lambda v: fmt_dt(v, False)), ("order_code", "Đơn hàng"),
                                  ("customer_name", "Khách hàng"), ("amount", "Số tiền", money), ("note", "Ghi chú")])
        lay.addWidget(self.tbl_pay, 1)
        hint = QLabel("Ghi nhận thanh toán của khách tại màn hình chi tiết đơn hàng.")
        hint.setStyleSheet("color:#666;")
        lay.addWidget(hint)
        return w

    def refresh_payments(self) -> None:
        y = self.year()
        rows = [dict(r) for r in self.db.q(
            """SELECT p.*, o.code AS order_code, c.name AS customer_name FROM payments p
               LEFT JOIN orders o ON o.id=p.order_id LEFT JOIN customers c ON c.id=o.customer_id
               WHERE substr(p.paid_at,1,4)=? ORDER BY p.paid_at DESC, p.id DESC""", (f"{y:04d}",))]
        self.tbl_pay.set_rows(rows)
        self.lb_pay.setText(f"Năm {y}: {len(rows)} lần thanh toán • tổng thu {money(sum(r['amount'] for r in rows))}")

    # ------------------------------------------------------------------ chung
    def refresh(self) -> None:
        self.refresh_overview()
        self.refresh_expenses()
        self.refresh_payments()
