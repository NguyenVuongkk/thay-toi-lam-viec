"""Widget dùng cho cửa sổ đơn hàng: thanh bước, xem bảng mạch (matplotlib), xem ảnh, chạy nền."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QApplication, QComboBox, QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea,
                               QSizePolicy, QVBoxLayout, QWidget)

from ..db import Database
from .common import STATUS_COLORS, Worker, error_box

# Mặc định chạy nền bằng QThread; kiểm thử có thể đặt True để chạy đồng bộ.
RUN_SYNC = False

STEPS = [
    ("quoting", "Báo giá"),
    ("design_review", "Duyệt bản vẽ"),
    ("machining", "Gia công"),
    ("assembly", "Lắp ráp"),
    ("waiting_delivery", "Chờ giao"),
    ("delivered", "Đã giao"),
]


def hint(text: str, name: str = "hint") -> QLabel:
    """Hộp hướng dẫn nền xanh nhạt (name='warnBox' cho hộp cảnh báo vàng)."""
    lb = QLabel(text)
    lb.setObjectName(name)
    lb.setWordWrap(True)
    lb.setTextFormat(Qt.RichText)
    lb.setTextInteractionFlags(Qt.TextSelectableByMouse)
    return lb


def kpi(label: str) -> tuple[QFrame, QLabel]:
    """Ô số liệu nhỏ: tiêu đề + giá trị. Trả (khung, nhãn giá trị)."""
    fr = QFrame()
    fr.setObjectName("card")
    lay = QVBoxLayout(fr)
    lay.setContentsMargins(10, 6, 10, 6)
    lay.setSpacing(1)
    t = QLabel(label)
    t.setObjectName("kpiLabel")
    v = QLabel("—")
    v.setObjectName("kpiValue")
    v.setTextInteractionFlags(Qt.TextSelectableByMouse)
    lay.addWidget(t)
    lay.addWidget(v)
    return fr, v


class StepBar(QWidget):
    """Thanh tiến trình các bước của đơn hàng."""

    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.items: list[tuple[QLabel, QLabel]] = []
        for i, (key, name) in enumerate(STEPS):
            if i:
                line = QFrame()
                line.setFixedHeight(3)
                line.setMinimumWidth(18)
                line.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
                lay.addWidget(line, 1)
                self.items.append((line, None))  # type: ignore[arg-type]
            circ = QLabel(str(i + 1))
            circ.setFixedSize(28, 28)
            circ.setAlignment(Qt.AlignCenter)
            txt = QLabel(name)
            box = QHBoxLayout()
            box.setSpacing(6)
            box.addWidget(circ)
            box.addWidget(txt)
            w = QWidget()
            w.setLayout(box)
            lay.addWidget(w)
            self.items.append((circ, txt))
        self.cancel_lb = QLabel("  ĐƠN ĐÃ HỦY  ")
        self.cancel_lb.setStyleSheet("background:#fee2e2;color:#b91c1c;font-weight:700;border-radius:4px;padding:4px;")
        self.cancel_lb.hide()
        lay.addSpacing(10)
        lay.addWidget(self.cancel_lb)

    def set_status(self, status: str) -> None:
        keys = [k for k, _ in STEPS]
        cur = keys.index(status) if status in keys else -1
        self.cancel_lb.setVisible(status == "cancelled")
        step = 0
        for circ, txt in self.items:
            if txt is None:  # đường nối
                done = step <= cur and cur >= 0
                circ.setStyleSheet(f"background:{'#16a34a' if done else '#d1d5db'};")
                continue
            if cur >= 0 and step < cur or status == "delivered":
                col, fg, weight, mark = "#16a34a", "white", 400, "✓"
            elif step == cur:
                col, fg, weight, mark = STATUS_COLORS.get(status, "#1d4ed8"), "white", 700, str(step + 1)
            else:
                col, fg, weight, mark = "#e5e7eb", "#6b7280", 400, str(step + 1)
            circ.setText(mark)
            circ.setStyleSheet(f"background:{col};color:{fg};border-radius:14px;font-weight:700;")
            txt.setStyleSheet(f"font-weight:{weight};color:{'#111827' if step <= cur else '#6b7280'};")
            step += 1


class ImageViewer(QWidget):
    """Xem ảnh PNG (bản vẽ) có phóng to / thu nhỏ / vừa khung."""

    def __init__(self, parent=None, empty_text: str = "Chưa có hình"):
        super().__init__(parent)
        self.empty_text = empty_text
        self.pix: Optional[QPixmap] = None
        self.scale = 1.0
        self.fit = True
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        bar = QHBoxLayout()
        self.b_out = QPushButton("－ Thu nhỏ")
        self.b_in = QPushButton("＋ Phóng to")
        self.b_fit = QPushButton("Vừa khung")
        self.b_100 = QPushButton("100%")
        for b in (self.b_out, self.b_in, self.b_fit, self.b_100):
            bar.addWidget(b)
        bar.addStretch(1)
        self.info = QLabel("")
        self.info.setStyleSheet("color:#6b7280;")
        bar.addWidget(self.info)
        v.addLayout(bar)
        self.area = QScrollArea()
        self.area.setAlignment(Qt.AlignCenter)
        self.label = QLabel(empty_text)
        self.label.setAlignment(Qt.AlignCenter)
        self.label.setStyleSheet("background:white;color:#9ca3af;")
        self.area.setWidget(self.label)
        self.area.setWidgetResizable(False)
        v.addWidget(self.area, 1)
        self.b_in.clicked.connect(lambda: self._zoom(1.25))
        self.b_out.clicked.connect(lambda: self._zoom(0.8))
        self.b_fit.clicked.connect(self._fit)
        self.b_100.clicked.connect(lambda: self._set_scale(1.0))

    def set_image(self, path: Any) -> None:
        self.pix = None
        if path and Path(str(path)).is_file():
            p = QPixmap(str(path))
            if not p.isNull():
                self.pix = p
        if self.pix is None:
            self.label.setPixmap(QPixmap())
            self.label.setText(self.empty_text)
            self.label.adjustSize()
            self.info.setText("")
            return
        self.fit = True
        self._render()

    def _fit(self) -> None:
        self.fit = True
        self._render()

    def _zoom(self, f: float) -> None:
        if self.pix is None:
            return
        self._set_scale(max(0.05, min(6.0, self.scale * f)))

    def _set_scale(self, s: float) -> None:
        self.fit = False
        self.scale = s
        self._render()

    def _render(self) -> None:
        if self.pix is None:
            return
        if self.fit:
            vw = max(100, self.area.width() - 24)
            vh = max(100, self.area.height() - 24)
            self.scale = min(vw / self.pix.width(), vh / self.pix.height(), 1.5)
        w, h = int(self.pix.width() * self.scale), int(self.pix.height() * self.scale)
        self.label.setPixmap(self.pix.scaled(w, h, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        self.label.resize(w, h)
        self.info.setText(f"{self.scale * 100:.0f}%")

    def resizeEvent(self, e):  # noqa: N802
        super().resizeEvent(e)
        if self.fit:
            self._render()


class BoardView(QWidget):
    """Hình xem trước bảng mạch vẽ bằng matplotlib: viền, lỗ, linh kiện (trên xanh / dưới cam)."""

    SIDES = [("both", "Cả hai mặt"), ("top", "Mặt trên (TOP)"), ("bottom", "Mặt dưới (BOTTOM)")]

    def __init__(self, parent=None):
        super().__init__(parent)
        from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
        from matplotlib.figure import Figure
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        bar = QHBoxLayout()
        bar.addWidget(QLabel("Hiển thị:"))
        self.side = QComboBox()
        for k, n in self.SIDES:
            self.side.addItem(n, k)
        self.side.currentIndexChanged.connect(self.redraw)
        bar.addWidget(self.side)
        legend = QLabel("<span style='color:#2563eb'>■</span> mặt trên &nbsp; "
                        "<span style='color:#ea580c'>■</span> mặt dưới &nbsp; "
                        "<span style='color:#dc2626'>▭</span> cần xác nhận kích thước &nbsp; ● lỗ")
        legend.setTextFormat(Qt.RichText)
        bar.addWidget(legend)
        bar.addStretch(1)
        v.addLayout(bar)
        self.fig = Figure(figsize=(5, 3.5), dpi=90)
        self.fig.set_facecolor("white")
        self.canvas = FigureCanvasQTAgg(self.fig)
        self.canvas.setMinimumHeight(220)
        v.addWidget(self.canvas, 1)
        self.board = None
        self.flagged: set[str] = set()
        self.redraw()

    def set_board(self, board, flagged: Optional[set[str]] = None) -> None:
        self.board = board
        self.flagged = flagged or set()
        self.redraw()

    def redraw(self) -> None:
        from matplotlib.patches import Circle, Polygon
        self.fig.clear()
        ax = self.fig.add_subplot(111)
        ax.set_aspect("equal")
        b = self.board
        if b is None or not b.outline:
            ax.text(0.5, 0.5, "Chưa có dữ liệu bảng mạch\nHãy bấm “Nạp file...”", ha="center", va="center",
                    color="#9ca3af", fontsize=12, transform=ax.transAxes)
            ax.set_axis_off()
            self.canvas.draw_idle()
            return
        side = self.side.currentData()
        ax.add_patch(Polygon(b.outline, closed=True, facecolor="#ecfdf5", edgecolor="#065f46", lw=1.4))
        for h in b.holes:
            ax.add_patch(Circle((h.x, h.y), max(h.d / 2, 0.15), facecolor="white" if h.plated else "#111827",
                                edgecolor="#374151", lw=0.6))
        few = len(b.components) <= 90
        for c in b.components:
            if side != "both" and c.side != side:
                continue
            col = "#2563eb" if c.side == "top" else "#ea580c"
            flag = c.ref in self.flagged
            ax.add_patch(Polygon(c.footprint_polygon(), closed=True, facecolor=col, alpha=0.45,
                                 edgecolor="#dc2626" if flag else col, lw=1.6 if flag else 0.6,
                                 ls="--" if flag else "-"))
            if few:
                ax.text(c.x, c.y, c.ref, fontsize=6, ha="center", va="center", color="#111827")
        xs = [p[0] for p in b.outline]
        ys = [p[1] for p in b.outline]
        pad = max(2.0, 0.04 * max(b.width, b.height))
        ax.set_xlim(min(xs) - pad, max(xs) + pad)
        ax.set_ylim(min(ys) - pad, max(ys) + pad)
        ax.tick_params(labelsize=7)
        ax.set_xlabel("X (mm)", fontsize=8)
        ax.set_ylabel("Y (mm)", fontsize=8)
        ax.grid(True, lw=0.3, color="#e5e7eb")
        ax.set_title(f"{b.name or 'Bảng mạch'} — {b.width:.1f} × {b.height:.1f} mm (nhìn từ mặt trên)", fontsize=9)
        self.fig.tight_layout()
        self.canvas.draw_idle()


class TaskRunner:
    """Mixin: chạy hàm nặng ở luồng nền với Database riêng, khóa giao diện trong lúc chạy.

    Lớp dùng mixin cần: self.db, và (tùy chọn) phương thức _set_busy(bool, str)."""

    db: Database

    def run_task(self, label: str, fn: Callable[[Database], Any], on_done: Callable[[Any], None],
                 on_fail: Optional[Callable[[BaseException], None]] = None) -> None:
        path = self.db.path
        self._task_label = label

        def job():
            d = Database(path)
            try:
                return fn(d)
            finally:
                d.close()

        def fail(e):
            self._set_busy(False, "")
            if on_fail:
                on_fail(e)
            else:
                error_box(self, f"Lỗi: {label}", e)  # type: ignore[arg-type]

        def ok(res):
            self._set_busy(False, "")
            try:
                on_done(res)
            except Exception as e:  # noqa: BLE001
                error_box(self, f"Lỗi hiển thị kết quả: {label}", e)  # type: ignore[arg-type]

        self._set_busy(True, label)
        if RUN_SYNC:
            QApplication.setOverrideCursor(Qt.WaitCursor)
            try:
                res = job()
            except Exception as e:  # noqa: BLE001
                QApplication.restoreOverrideCursor()
                fail(e)
                return
            QApplication.restoreOverrideCursor()
            ok(res)
            return
        w = Worker(job, self)  # type: ignore[arg-type]
        w.done.connect(ok)
        w.failed.connect(fail)
        if not hasattr(self, "_workers"):
            self._workers = []
        self._workers.append(w)
        w.finished.connect(lambda w=w: self._workers.remove(w) if w in self._workers else None)
        w.start()

    def is_busy(self) -> bool:
        return any(w.isRunning() for w in getattr(self, "_workers", []))

    def _set_busy(self, on: bool, label: str) -> None:  # có thể ghi đè
        pass


class ClickableCard(QFrame):
    """Thẻ có thể bấm (dùng ở Bảng điều khiển)."""
    clicked = Signal()

    def mousePressEvent(self, e):  # noqa: N802
        if e.button() == Qt.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(e)


def make_table(columns, stretch: Optional[int] = None):
    """DataTable giữ nguyên thứ tự dòng ban đầu (người dùng vẫn bấm tiêu đề để sắp xếp).
    stretch: cột co giãn theo chiều rộng bảng."""
    from PySide6.QtWidgets import QHeaderView
    from .common import DataTable
    t = DataTable(columns)
    t.horizontalHeader().setSortIndicator(-1, Qt.AscendingOrder)
    t.proxy.sort(-1)
    if stretch is not None:
        t.horizontalHeader().setStretchLastSection(False)
        t.horizontalHeader().setSectionResizeMode(stretch, QHeaderView.Stretch)
    return t
