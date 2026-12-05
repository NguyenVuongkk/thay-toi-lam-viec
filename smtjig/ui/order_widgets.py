"""Widget dùng cho cửa sổ đơn hàng: thanh bước, xem bảng mạch (matplotlib), xem ảnh, chạy nền."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Optional

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPixmap, QPolygonF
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
    """Hình xem trước bảng mạch vẽ bằng matplotlib: viền, lỗ, linh kiện (trên xanh / dưới cam).

    Tương tác: lăn chuột để phóng to/thu nhỏ quanh con trỏ, nhấp đúp chuột để xem toàn bộ,
    nhấp vào linh kiện -> phát tín hiệu `component_clicked(ref)`. `set_highlight()` tô sáng linh kiện."""

    SIDES = [("both", "Cả hai mặt"), ("top", "Mặt trên (TOP)"), ("bottom", "Mặt dưới (BOTTOM)")]
    component_clicked = Signal(str)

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
        self.canvas.setToolTip("Lăn chuột: phóng to/thu nhỏ · Nhấp đúp: xem toàn bộ · Nhấp vào linh kiện để chọn")
        v.addWidget(self.canvas, 1)
        self.board = None
        self.flagged: set[str] = set()
        self.highlight: set[str] = set()
        self.focus_ref: Optional[str] = None
        self.ax = None
        self._full_lim = None
        self._hl_artists: list = []
        self.canvas.mpl_connect("scroll_event", self._on_scroll)
        self.canvas.mpl_connect("button_press_event", self._on_click)
        self.redraw()

    def set_board(self, board, flagged: Optional[set[str]] = None) -> None:
        self.board = board
        self.flagged = flagged or set()
        self.redraw()

    def _visible(self, c) -> bool:
        side = self.side.currentData()
        return side == "both" or c.side == side

    def redraw(self) -> None:
        from matplotlib.patches import Circle, Polygon
        self.fig.clear()
        self._hl_artists = []
        ax = self.ax = self.fig.add_subplot(111)
        ax.set_aspect("equal")
        b = self.board
        if b is None or not b.outline:
            ax.text(0.5, 0.5, "Chưa có dữ liệu bảng mạch\nHãy bấm “Nạp file...”", ha="center", va="center",
                    color="#9ca3af", fontsize=12, transform=ax.transAxes)
            ax.set_axis_off()
            self._full_lim = None
            self.canvas.draw_idle()
            return
        ax.add_patch(Polygon(b.outline, closed=True, facecolor="#ecfdf5", edgecolor="#065f46", lw=1.4))
        for h in b.holes:
            ax.add_patch(Circle((h.x, h.y), max(h.d / 2, 0.15), facecolor="white" if h.plated else "#111827",
                                edgecolor="#374151", lw=0.6))
        few = len(b.components) <= 90
        for c in b.components:
            if not self._visible(c):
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
        self._full_lim = ((min(xs) - pad, max(xs) + pad), (min(ys) - pad, max(ys) + pad))
        ax.set_xlim(*self._full_lim[0])
        ax.set_ylim(*self._full_lim[1])
        ax.tick_params(labelsize=7)
        ax.set_xlabel("X (mm)", fontsize=8)
        ax.set_ylabel("Y (mm)", fontsize=8)
        ax.grid(True, lw=0.3, color="#e5e7eb")
        ax.set_title(f"{b.name or 'Bảng mạch'} — {b.width:.1f} × {b.height:.1f} mm (nhìn từ mặt trên)", fontsize=9)
        self.fig.tight_layout()
        self._draw_highlight()

    # ------------------------------------------------------------ tô sáng
    def set_highlight(self, refs, focus_ref: Optional[str] = None) -> None:
        """Tô sáng các linh kiện `refs` (viền vàng đậm); `focus_ref` được đánh dấu thêm vòng tròn."""
        self.highlight = set(refs or [])
        self.focus_ref = focus_ref
        self._draw_highlight()

    def _draw_highlight(self) -> None:
        from matplotlib.patches import Circle, Polygon
        for a in self._hl_artists:
            try:
                a.remove()
            except Exception:  # noqa: BLE001
                pass
        self._hl_artists = []
        b, ax = self.board, self.ax
        if b is None or ax is None or not b.outline:
            self.canvas.draw_idle()
            return
        span = max(b.width, b.height, 1.0)
        for c in b.components:
            if c.ref not in self.highlight or not self._visible(c):
                continue
            self._hl_artists.append(ax.add_patch(Polygon(
                c.footprint_polygon(), closed=True, facecolor="#facc15", alpha=0.9,
                edgecolor="#111827", lw=1.6, zorder=5)))
            if c.ref == self.focus_ref:
                r = max(1.5, 0.03 * span)
                self._hl_artists.append(ax.add_patch(Circle((c.x, c.y), r, fill=False, edgecolor="#dc2626",
                                                            lw=2.2, zorder=6)))
                self._hl_artists.append(ax.text(c.x, c.y + r * 1.15, c.ref, fontsize=8, ha="center", va="bottom",
                                                color="#dc2626", fontweight="bold", zorder=7))
        self.canvas.draw_idle()

    # ------------------------------------------------------------ chuột
    def component_at(self, x: float, y: float):
        """Linh kiện tại điểm (x, y): ưu tiên linh kiện nhỏ nhất chứa điểm, nếu không thì gần nhất (≤ 2 mm)."""
        from matplotlib.path import Path as MPath
        b = self.board
        if b is None:
            return None
        inside, near, best_d = [], None, None
        for c in b.components:
            if not self._visible(c):
                continue
            poly = c.footprint_polygon()
            if MPath(poly).contains_point((x, y)):
                xs = [p[0] for p in poly]
                ys = [p[1] for p in poly]
                inside.append(((max(xs) - min(xs)) * (max(ys) - min(ys)), c))
            else:
                d = ((c.x - x) ** 2 + (c.y - y) ** 2) ** 0.5
                if best_d is None or d < best_d:
                    near, best_d = c, d
        if inside:
            return min(inside, key=lambda t: t[0])[1]
        if near is not None and best_d is not None and best_d <= 2.0:
            return near
        return None

    def _on_click(self, ev) -> None:
        if self.ax is None or ev.inaxes is not self.ax or ev.xdata is None:
            return
        if ev.dblclick:
            self.reset_zoom()
            return
        if ev.button != 1:
            return
        c = self.component_at(ev.xdata, ev.ydata)
        if c is not None:
            self.component_clicked.emit(c.ref)

    def _on_scroll(self, ev) -> None:
        if self.ax is None or ev.inaxes is not self.ax or ev.xdata is None or self._full_lim is None:
            return
        k = 1 / 1.25 if ev.button == "up" else 1.25
        x0, x1 = self.ax.get_xlim()
        y0, y1 = self.ax.get_ylim()
        fw = self._full_lim[0][1] - self._full_lim[0][0]
        if (x1 - x0) * k > fw * 1.05:
            self.reset_zoom()
            return
        if (x1 - x0) * k < 1.0:
            return
        cx, cy = ev.xdata, ev.ydata
        self.ax.set_xlim(cx - (cx - x0) * k, cx + (x1 - cx) * k)
        self.ax.set_ylim(cy - (cy - y0) * k, cy + (y1 - cy) * k)
        self.canvas.draw_idle()

    def reset_zoom(self) -> None:
        if self.ax is not None and self._full_lim is not None:
            self.ax.set_xlim(*self._full_lim[0])
            self.ax.set_ylim(*self._full_lim[1])
            self.canvas.draw_idle()

    def zoom_to(self, refs) -> None:
        """Phóng tới vùng chứa các linh kiện `refs` (nếu chúng chỉ chiếm một phần nhỏ bảng mạch)."""
        b = self.board
        if b is None or self.ax is None or self._full_lim is None:
            return
        cs = [c for c in b.components if c.ref in set(refs) and self._visible(c)]
        if not cs:
            return
        xs = [c.x for c in cs]
        ys = [c.y for c in cs]
        m = max(5.0, 0.08 * max(b.width, b.height))
        self.ax.set_xlim(min(xs) - m, max(xs) + m)
        self.ax.set_ylim(min(ys) - m, max(ys) + m)
        self.canvas.draw_idle()


class JigParamSketch(QWidget):
    """Hình mặt cắt minh họa (không theo tỉ lệ) giải thích các tham số thiết kế bằng ký hiệu A, B, C...

    `set_active(key)` tô đỏ kích thước của tham số đang được nhập."""

    W, H = 420.0, 215.0   # hệ tọa độ logic, tự co giãn theo khung

    # key -> (ký hiệu, kiểu, toạ độ): "h" = kích thước ngang (x1, x2, y), "v" = dọc (y1, y2, x)
    DIMS = {
        "stock_allowance": ("H", "h", (14, 38, 186)),
        "thickness": ("A", "v", (64, 152, 62)),
        "margin_x": ("B", "h", (296, 384, 32)),
        "board_clearance": ("D", "h", (296, 304, 52)),
        "comp_clearance_xy": ("E", "h", (230, 240, 120)),
        "comp_clearance_z": ("F", "v", (96, 106, 262)),
        "min_floor": ("G", "v", (106, 152, 210)),
    }
    ALIAS = {"margin_y": "margin_x", "comp_unsure_extra_z": "comp_clearance_z"}

    def __init__(self, parent=None):
        super().__init__(parent)
        self.active: Optional[str] = None
        self.setMinimumHeight(170)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setFixedHeight(200)
        self.setToolTip("Mặt cắt ngang jig (minh họa, không theo tỉ lệ). Bấm vào một ô tham số: "
                        "kích thước tương ứng sáng đỏ trên hình.")

    def set_active(self, key: Optional[str]) -> None:
        self.active = self.ALIAS.get(key or "", key)
        self.update()

    def paintEvent(self, _ev) -> None:  # noqa: N802 - Qt API
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), QColor("white"))
        k = min(self.width() / self.W, self.height() / self.H)
        p.translate((self.width() - self.W * k) / 2, (self.height() - self.H * k) / 2)
        p.scale(k, k)
        thin = QPen(QColor("#374151"), 1.0)
        # phôi thô (nét đứt)
        p.setPen(QPen(QColor("#9ca3af"), 1.0, Qt.DashLine))
        p.setBrush(Qt.NoBrush)
        p.drawRect(QRectF(14, 46, 394, 124))
        # tấm jig + hốc đặt bảng mạch + hốc tránh linh kiện (vẽ phần vật liệu còn lại)
        p.setPen(thin)
        p.setBrush(QColor("#d6c7a1"))
        plate = [(38, 64), (116, 64), (116, 74), (180, 74), (180, 106), (240, 106), (240, 74), (304, 74),
                 (304, 64), (384, 64), (384, 152), (38, 152)]
        p.drawPolygon(QPolygonF([QPointF(x, y) for x, y in plate]))
        # bảng mạch
        p.setBrush(QColor("#16a34a"))
        p.drawRect(QRectF(124, 62, 172, 10))
        # linh kiện mặt dưới (thò vào hốc tránh) + linh kiện mặt trên
        p.setBrush(QColor("#1f2937"))
        p.drawRect(QRectF(190, 72, 40, 24))
        p.drawRect(QRectF(150, 50, 22, 12))
        # chữ chú thích
        f = QFont(self.font())
        f.setPointSizeF(7.5)
        p.setFont(f)
        p.setPen(QColor("#6b7280"))
        p.drawText(QPointF(126, 58), "Bảng mạch")
        p.drawText(QPointF(244, 102), "Linh kiện")
        p.drawText(QPointF(300, 146), "Tấm jig")
        p.drawText(QPointF(306, 182), "Phôi thô (nét đứt)")
        p.drawText(QPointF(14, 208), "Mặt cắt ngang — minh họa, không theo tỉ lệ")
        # đường kích thước
        for key, (letter, kind, (a, b, c)) in self.DIMS.items():
            on = key == self.active
            col = QColor("#dc2626") if on else QColor("#2563eb")
            p.setPen(QPen(col, 2.0 if on else 1.0))
            fb = QFont(self.font())
            fb.setPointSizeF(10 if on else 8.5)
            fb.setBold(True)
            p.setFont(fb)
            t = 3.0
            if kind == "h":
                p.drawLine(QPointF(a, c), QPointF(b, c))
                for x, d in ((a, 1), (b, -1)):
                    p.drawLine(QPointF(x, c - 5), QPointF(x, c + 5))
                    p.drawLine(QPointF(x, c), QPointF(x + d * t, c - t))
                    p.drawLine(QPointF(x, c), QPointF(x + d * t, c + t))
                label = letter + ("  (C theo Y)" if letter == "B" else "")
                p.drawText(QPointF((a + b) / 2 - 4, c - 5), label)
            else:
                p.drawLine(QPointF(c, a), QPointF(c, b))
                for y, d in ((a, 1), (b, -1)):
                    p.drawLine(QPointF(c - 5, y), QPointF(c + 5, y))
                    p.drawLine(QPointF(c, y), QPointF(c - t, y + d * t))
                    p.drawLine(QPointF(c, y), QPointF(c + t, y + d * t))
                p.drawText(QPointF(c + 5, (a + b) / 2 + 4), letter)
        p.end()


class TaskRunner:
    """Mixin: chạy hàm nặng ở luồng nền với Database riêng, khóa giao diện trong lúc chạy.

    Lớp dùng mixin cần: self.db, và (tùy chọn) phương thức _set_busy(bool, str)."""

    db: Database

    def run_task(self, label: str, fn: Callable[[Database], Any], on_done: Callable[[Any], None],
                 on_fail: Optional[Callable[[BaseException], None]] = None) -> None:
        path = self.db.path
        user = self.db.current_user           # luồng nền giữ người đăng nhập (phân quyền + nhật ký)
        self._task_label = label

        def job():
            d = Database(path)
            d.current_user = user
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
