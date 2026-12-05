"""Trang Sản xuất: hàng đợi gia công theo máy, bắt đầu/hoàn thành việc, lập lịch lại,
in bảng gia công, chương trình CNC (mở, xem đường chạy dao, chép ra USB) và biểu đồ Gantt 2 tuần."""
from __future__ import annotations

import re
import shutil
import tempfile
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Optional, Sequence

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QFont, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
                               QHBoxLayout, QInputDialog, QLabel, QMessageBox, QPushButton, QScrollArea,
                               QSplitter, QVBoxLayout, QWidget)

from ..db import Database
from ..documents.fmt import parse_date, parse_dt
from ..planning import scheduler as S
from .common import DataTable, DictTableModel, busy, confirm, error_box, fmt_dt, fmt_minutes, info_box


# --------------------------------------------------------------------------- bảng có tô nền
class _ColorModel(DictTableModel):
    def __init__(self, columns, parent=None):
        super().__init__(columns, parent=parent)
        self.row_bg: Optional[Callable[[dict], Optional[str]]] = None
        self.row_bold: Optional[Callable[[dict], bool]] = None

    def data(self, index, role=Qt.DisplayRole):
        if index.isValid():
            if role == Qt.BackgroundRole and self.row_bg:
                c = self.row_bg(self.rows[index.row()])
                return QColor(c) if c else None
            if role == Qt.FontRole and self.row_bold and self.row_bold(self.rows[index.row()]):
                f = QFont()
                f.setBold(True)
                return f
        return super().data(index, role)


class ColorTable(DataTable):
    """DataTable có thêm tô nền (`row_bg`), chữ màu (`row_color`), chữ đậm (`row_bold`) theo dòng."""

    def __init__(self, columns: Sequence[tuple], parent=None, multi: bool = False):
        super().__init__(columns, parent)
        self.model_ = _ColorModel(columns, parent=self)
        self.proxy.setSourceModel(self.model_)
        if multi:
            self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        # giữ thứ tự nguồn (thứ tự hàng đợi / tháng...) cho đến khi người dùng bấm tiêu đề cột
        self.horizontalHeader().setSortIndicator(-1, Qt.AscendingOrder)
        self.proxy.sort(-1)
        self.max_col_width = 300

    def set_rows(self, rows, keep_key: Optional[str] = "id") -> None:
        """Nạp dữ liệu, giữ lại dòng đang chọn (theo khóa `keep_key`) nếu vẫn còn."""
        cur = self.selected_row()
        super().set_rows(rows)
        hh = self.horizontalHeader()
        for c in range(self.model_.columnCount() - (1 if hh.stretchLastSection() else 0)):
            if self.columnWidth(c) > self.max_col_width:
                self.setColumnWidth(c, self.max_col_width)
        if keep_key and cur and cur.get(keep_key) is not None:
            self.select_where(lambda r: r.get(keep_key) == cur.get(keep_key))

    def set_style(self, fg=None, bg=None, bold=None) -> None:
        self.model_.row_color = fg
        self.model_.row_bg = bg
        self.model_.row_bold = bold

    def selected_rows(self) -> list[dict]:
        out = []
        for idx in self.selectionModel().selectedRows():
            r = self.model_.row_at(self.proxy.mapToSource(idx).row())
            if r is not None:
                out.append(r)
        return out

    def select_where(self, pred: Callable[[dict], bool]) -> bool:
        for i, r in enumerate(self.model_.rows):
            if pred(r):
                self.selectRow(self.proxy.mapFromSource(self.model_.index(i, 0)).row())
                return True
        return False


def make_button(text: str, slot, tip: str = "", style: str = "") -> QPushButton:
    b = QPushButton(text)
    b.setMinimumHeight(34)
    if tip:
        b.setToolTip(tip)
    if style:
        b.setStyleSheet(style)
    b.clicked.connect(lambda *_: slot())
    return b


GREEN = "QPushButton{background:#15803d;color:white;font-weight:600;padding:4px 12px;border-radius:4px;}" \
        "QPushButton:disabled{background:#9ca3af;}"
BLUE = "QPushButton{background:#1d4ed8;color:white;font-weight:600;padding:4px 12px;border-radius:4px;}" \
       "QPushButton:disabled{background:#9ca3af;}"

STATUS_BG = {"running": "#fff3bf", "blocked": "#ffe4cc", "done": "#dcfce7"}
STATUS_FG = {"running": "#92400e", "blocked": "#9a3412", "done": "#166534"}
LATE_FG = "#c62828"
_GANTT_COLORS = ["#4e79a7", "#f28e2b", "#59a14f", "#b07aa1", "#76b7b2", "#edc948", "#9c755f", "#ff9da7",
                 "#bab0ac", "#e15759"]


def _num(v: Any) -> str:
    try:
        return f"{float(v):g}"
    except (TypeError, ValueError):
        return ""


def job_due(j: dict) -> Optional[date]:
    return parse_date(j.get("promised_date") or j.get("requested_date"))


def job_is_late(j: dict, today: Optional[date] = None) -> bool:
    """Trễ: kết thúc dự kiến sau hạn giao, hoặc hạn giao đã qua mà việc chưa xong."""
    if j.get("status") == "done":
        return False
    due = job_due(j)
    if not due:
        return False
    today = today or date.today()
    end = parse_dt(j.get("planned_end"))
    return due < today or (end is not None and end.date() > due)


def stock_from_gcode(text: str) -> Optional[tuple[float, float]]:
    """Đọc kích thước phôi từ header '(STOCK: X120 Y80 Z10)'."""
    m = re.search(r"STOCK:\s*X\s*([\d.]+)\s*Y\s*([\d.]+)", text, re.I)
    if m:
        return float(m.group(1)), float(m.group(2))
    return None


class ImageDialog(QDialog):
    def __init__(self, title: str, png: Path, parent=None, note: str = ""):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(1000, 720)
        lay = QVBoxLayout(self)
        if note:
            lb = QLabel(note)
            lb.setWordWrap(True)
            lay.addWidget(lb)
        sa = QScrollArea()
        sa.setWidgetResizable(True)
        self.image = QLabel()
        self.image.setAlignment(Qt.AlignCenter)
        pm = QPixmap(str(png))
        if pm.width() > 960:
            pm = pm.scaledToWidth(960, Qt.SmoothTransformation)
        self.image.setPixmap(pm)
        sa.setWidget(self.image)
        lay.addWidget(sa, 1)
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.button(QDialogButtonBox.Close).setText("Đóng")
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)


# --------------------------------------------------------------------------- Gantt
class GanttChart(QWidget):
    """Biểu đồ Gantt theo máy cho `days` ngày tới (matplotlib)."""

    def __init__(self, parent=None, days: int = 14):
        super().__init__(parent)
        from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
        from matplotlib.figure import Figure
        self.days = days
        self.figure = Figure(figsize=(10, 2.6), dpi=96)
        self.figure.set_facecolor("#ffffff")
        self.canvas = FigureCanvasQTAgg(self.figure)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.canvas)
        self.setMinimumHeight(200)

    def plot(self, jobs: list[dict], machines: list[dict], now: Optional[datetime] = None) -> None:
        import matplotlib.dates as mdates
        now = now or datetime.now()
        t0 = datetime.combine(now.date(), datetime.min.time())
        t1 = t0 + timedelta(days=self.days)
        fig = self.figure
        fig.clear()
        ax = fig.add_subplot(111)
        names = [m["name"] for m in machines]
        ypos = {m["id"]: i for i, m in enumerate(machines)}
        colors: dict[int, str] = {}
        n_bars = 0
        for j in jobs:
            if j.get("machine_id") not in ypos:
                continue
            s, e = parse_dt(j.get("planned_start")), parse_dt(j.get("planned_end"))
            if j.get("status") == "running" and j.get("started_at"):
                s = parse_dt(j["started_at"]) or s
            if not s or not e or e <= t0 or s >= t1:
                continue
            s, e = max(s, t0), min(e, t1)
            col = colors.setdefault(j["order_id"], _GANTT_COLORS[len(colors) % len(_GANTT_COLORS)])
            late = job_is_late(j)
            y = ypos[j["machine_id"]]
            x0, x1 = mdates.date2num(s), mdates.date2num(e)
            x1 = max(x1, x0 + 0.08)  # việc ngắn vẫn nhìn thấy được
            ax.barh(y, x1 - x0, left=x0, height=0.6, color=col, alpha=0.9 if j["status"] == "running" else 0.75,
                    edgecolor=LATE_FG if late else "#333333", linewidth=1.8 if late else 0.4)
            label = j.get("part_no") or j.get("order_code") or ""
            if (x1 - x0) > 0.35:
                ax.text((x0 + x1) / 2, y, label, ha="center", va="center", fontsize=7, color="white",
                        clip_on=True)
            n_bars += 1
        ax.set_yticks(range(len(names)))
        ax.set_yticklabels(names, fontsize=9)
        ax.set_ylim(-0.6, max(len(names), 1) - 0.4)
        ax.invert_yaxis()
        ax.set_xlim(mdates.date2num(t0), mdates.date2num(t1))
        ax.xaxis.set_major_locator(mdates.DayLocator())
        ax.xaxis.set_major_formatter(mdates.DateFormatter("%d/%m"))
        ax.tick_params(axis="x", labelsize=8)
        for d in range(self.days):
            day = t0 + timedelta(days=d)
            if day.weekday() == 6:
                ax.axvspan(mdates.date2num(day), mdates.date2num(day + timedelta(days=1)), color="#f1f5f9", zorder=0)
        ax.axvline(mdates.date2num(now), color=LATE_FG, linewidth=1.2, linestyle="--")
        ax.grid(axis="x", alpha=0.3)
        ax.spines[["top", "right"]].set_visible(False)
        title = f"Lịch máy {self.days} ngày tới (viền đỏ = trễ hạn, nét đứt đỏ = hiện tại)"
        if not n_bars:
            title += " — chưa có công việc nào được xếp lịch"
        ax.set_title(title, fontsize=10, loc="left")
        try:
            fig.tight_layout()
        except Exception:  # noqa: BLE001
            pass
        self.canvas.draw_idle()


# --------------------------------------------------------------------------- trang
class ProductionPage(QWidget):
    open_order_requested = Signal(int)

    COLUMNS = [
        ("stt", "STT"),
        ("machine_name", "Máy"),
        ("order_code", "Mã đơn"),
        ("part_no", "Mã chi tiết"),
        ("display_name", "Tên công việc"),
        ("side_name", "Mặt gá"),
        ("mat_label", "Vật liệu / độ dày"),
        ("stock", "Phôi (mm)"),
        ("qty", "SL"),
        ("program", "Chương trình"),
        ("est_minutes", "Thời gian DK", fmt_minutes),
        ("actual_minutes", "Thực tế", lambda v: fmt_minutes(v) if v else ""),
        ("planned_start", "Bắt đầu DK", fmt_dt),
        ("planned_end", "Kết thúc DK", fmt_dt),
        ("status_text", "Trạng thái"),
        ("due", "Hạn giao", lambda v: fmt_dt(v, False)),
    ]

    def __init__(self, db: Database, parent=None):
        super().__init__(parent)
        self.db = db
        self.jobs: list[dict] = []
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 12)

        head = QHBoxLayout()
        title = QLabel("Sản xuất — hàng đợi gia công")
        title.setStyleSheet("font-size:20px; font-weight:700;")
        head.addWidget(title)
        head.addStretch(1)
        head.addWidget(QLabel("Máy:"))
        self.cb_machine = QComboBox()
        self.cb_machine.setMinimumWidth(180)
        self.cb_machine.currentIndexChanged.connect(lambda *_: self.load_queue())
        head.addWidget(self.cb_machine)
        self.chk_done = QCheckBox("Hiện cả việc đã xong")
        self.chk_done.toggled.connect(lambda *_: self.load_queue())
        head.addWidget(self.chk_done)
        head.addWidget(make_button("Làm mới", self.refresh))
        lay.addLayout(head)

        bar1 = QHBoxLayout()
        self.btn_start = make_button("▶ Bắt đầu", self.start_selected, "Công nhân bắt đầu chạy việc đang chọn", GREEN)
        self.btn_finish = make_button("✔ Hoàn thành", self.finish_selected, "Báo xong việc đang chọn", BLUE)
        bar1.addWidget(self.btn_start)
        bar1.addWidget(self.btn_finish)
        run_btns = [self.btn_start, self.btn_finish,
                    make_button("Sửa giờ thực tế", self.edit_actual_selected,
                                "Nhập lại giờ thực tế của việc đã xong (dùng để chỉnh hệ số báo giá)"),
                    make_button("Ưu tiên đơn này", self.prioritize_selected,
                                "Đưa đơn của việc đang chọn lên ưu tiên cao nhất rồi lập lịch lại"),
                    make_button("Lập lịch lại", self.reschedule, "Xếp lại thứ tự mọi việc chưa làm trên các máy")]
        for b in run_btns[2:]:
            bar1.addWidget(b)
        from ..auth import can
        if not can(self.db, "prod.run"):        # không có quyền vận hành máy: chỉ xem
            for b in run_btns:
                b.setVisible(False)
        bar1.addStretch(1)
        bar1.addWidget(make_button("In bảng gia công PDF", self.print_pdf, "Bảng thứ tự gia công cho công nhân"))
        bar1.addWidget(make_button("Xuất Excel", self.export_excel))
        lay.addLayout(bar1)

        bar2 = QHBoxLayout()
        bar2.addWidget(QLabel("Chương trình CNC:"))
        bar2.addWidget(make_button("Mở chương trình CNC", self.open_program, "Mở thư mục chứa file .NC của việc đang chọn"))
        bar2.addWidget(make_button("Xem đường chạy dao", self.show_backplot, "Hình mô phỏng đường chạy dao nhìn từ trên"))
        bar2.addWidget(make_button("Mô phỏng 2D/3D && kiểm tra", self.open_simulator,
                                   "Xem đường chạy dao 2D/3D, kiểm tra va chạm kẹp, chiều dài dao, "
                                   "quá chiều dày phôi, vượt hành trình máy"))
        bar2.addWidget(make_button("Chạy thử trên máy", self.open_trial,
                                   "Quy trình chạy thử + ghi nhật ký kết quả trên máy thật để chỉnh post"))
        bar2.addWidget(make_button("Sao chép file NC ra USB/thư mục...", self.copy_nc,
                                   "Chép file .NC của các việc đang chọn (hoặc cả máy nếu không chọn)"))
        bar2.addStretch(1)
        self.lb_summary = QLabel()
        self.lb_summary.setStyleSheet("color:#374151;")
        bar2.addWidget(self.lb_summary)
        lay.addLayout(bar2)

        split = QSplitter(Qt.Vertical)
        self.table = ColorTable(self.COLUMNS, multi=True)
        self.table.set_style(fg=self._row_fg, bg=lambda r: STATUS_BG.get(r.get("status")),
                             bold=lambda r: r.get("status") == "running")
        self.table.doubleClicked.connect(self._on_double_click)
        split.addWidget(self.table)
        self.gantt = GanttChart(days=14)
        split.addWidget(self.gantt)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        lay.addWidget(split, 1)
        legend = QLabel("<span style='background:#fff3bf'>&nbsp;Đang chạy&nbsp;</span> "
                        "<span style='background:#ffe4cc'>&nbsp;Chờ vật tư&nbsp;</span> "
                        "<span style='background:#dcfce7'>&nbsp;Xong&nbsp;</span> "
                        f"<span style='color:{LATE_FG}'><b>Chữ đỏ = trễ hạn giao</b></span> • "
                        "Nhấp đúp một dòng để mở đơn hàng")
        lay.addWidget(legend)
        self.refresh()

    # ------------------------------------------------------------------ dữ liệu
    def _row_fg(self, r: dict) -> Optional[str]:
        if r.get("late"):
            return LATE_FG
        return STATUS_FG.get(r.get("status"))

    def machine_id(self) -> Optional[int]:
        return self.cb_machine.currentData()

    def _machines(self) -> list[dict]:
        return [dict(r) for r in self.db.q(
            "SELECT * FROM machines WHERE active=1 ORDER BY CASE kind WHEN 'cnc_mill' THEN 0 ELSE 1 END, id")]

    def refresh(self) -> None:
        cur = self.machine_id()
        self.cb_machine.blockSignals(True)
        self.cb_machine.clear()
        self.cb_machine.addItem("Tất cả các máy", None)
        for m in self._machines():
            self.cb_machine.addItem(m["name"], m["id"])
        i = self.cb_machine.findData(cur)
        self.cb_machine.setCurrentIndex(max(0, i))
        self.cb_machine.blockSignals(False)
        self.load_queue()
        self.load_gantt()

    def _decorate(self, jobs: list[dict]) -> list[dict]:
        out = []
        counters: dict[Any, int] = {}
        today = date.today()
        for j in jobs:
            d = dict(j)
            key = d.get("machine_id")
            counters[key] = counters.get(key, 0) + 1
            d["stt"] = counters[key]
            d["display_name"] = d.get("part_name") or d.get("title") or ""
            if d.get("kind") != "machining":
                d["display_name"] = d.get("title") or d.get("kind_name")
            d["mat_label"] = d.get("material") or S.material_label(d.get("part_material"), d.get("thickness"))
            d["stock"] = (f"{_num(d['stock_x'])} × {_num(d['stock_y'])} × {_num(d['thickness'])}"
                          if d.get("stock_x") else "")
            d["program"] = f"O{int(d['program_no']):04d}" if d.get("program_no") is not None else ""
            due = job_due(d)
            d["due"] = due.isoformat() if due else ""
            d["late"] = job_is_late(d, today)
            st = d.get("status_name") or ""
            if d["status"] == "running" and d.get("operator"):
                st += f" ({d['operator']})"
            if d["late"]:
                st += " • TRỄ"
            d["status_text"] = st
            out.append(d)
        return out

    def load_queue(self) -> None:
        mid = self.machine_id()
        keep = self.selected_job()
        self.table.clearSelection()
        self.jobs = self._decorate(S.machine_queue(self.db, mid, include_done=self.chk_done.isChecked()))
        self.table.set_rows(self.jobs)
        self.table.setColumnHidden(1, mid is not None)
        if keep:
            self.table.select_where(lambda r: r["id"] == keep["id"])
        if self.table.columnWidth(4) > 240:
            self.table.setColumnWidth(4, 240)
        total = sum(float(j.get("est_minutes") or 0) for j in self.jobs if j["status"] != "done")
        late = sum(1 for j in self.jobs if j["late"])
        txt = f"{sum(1 for j in self.jobs if j['status'] != 'done')} việc chờ/đang chạy • tổng {fmt_minutes(total)}"
        if late:
            txt += f" • <span style='color:{LATE_FG}'><b>{late} việc trễ hạn</b></span>"
        self.lb_summary.setText(txt)

    def load_gantt(self) -> None:
        try:
            self.gantt.plot(S.machine_queue(self.db), self._machines())
        except Exception as e:  # noqa: BLE001  (biểu đồ lỗi không làm hỏng trang)
            self.gantt.figure.clear()
            self.gantt.figure.text(0.02, 0.5, f"Không vẽ được biểu đồ: {e}")
            self.gantt.canvas.draw_idle()

    def selected_job(self) -> Optional[dict]:
        rows = self.table.selected_rows()
        return rows[0] if rows else self.table.selected_row()

    def _need_job(self) -> Optional[dict]:
        j = self.selected_job()
        if not j:
            info_box(self, "Chưa chọn công việc", "Hãy chọn một dòng trong bảng hàng đợi.")
        return j

    def _on_double_click(self, *_):
        j = self.selected_job()
        if j:
            self.open_order_requested.emit(int(j["order_id"]))

    # ------------------------------------------------------------------ thao tác
    def start_selected(self) -> bool:
        j = self._need_job()
        if not j:
            return False
        if j["status"] == "running":
            info_box(self, "Đang chạy", "Công việc này đang chạy rồi.")
            return False
        if j["status"] == "done":
            info_box(self, "Đã xong", "Công việc này đã hoàn thành.")
            return False
        name, ok = QInputDialog.getText(self, "Bắt đầu công việc",
                                        f"{j['order_code']} — {j['display_name']}\n\nTên công nhân đứng máy:")
        if not ok:
            return False
        try:
            S.start_job(self.db, j["id"], name.strip())
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "Chưa bắt đầu được", str(e))
            return False
        self.refresh()
        self.table.select_where(lambda r: r["id"] == j["id"])
        return True

    def finish_selected(self) -> bool:
        j = self._need_job()
        if not j:
            return False
        if j["status"] == "done":
            info_box(self, "Đã xong", "Công việc này đã hoàn thành.")
            return False
        actual = self._ask_actual(j, "Hoàn thành công việc")
        if actual is None:
            return False
        try:
            S.finish_job(self.db, j["id"], actual_minutes=actual)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "Không cập nhật được", str(e))
            return False
        self.refresh()
        return True

    def _ask_actual(self, j: dict, title: str) -> Optional[float]:
        """Hỏi giờ thực tế (giờ). Trả về phút; 0 = không ghi; None = hủy."""
        from ..planning.actuals import measured_minutes
        from ..db import now_str
        measured = j.get("actual_minutes") or (measured_minutes(self.db, j.get("started_at"), now_str())
                                               if j.get("status") == "running" else None)
        default = (measured or 0) / 60        # không đoán bằng số dự kiến để khỏi làm sai hệ số
        msg = (f"{j['order_code']} — {j['display_name']} ({j['qty']} cái)\n"
               f"Dự kiến: {float(j.get('est_minutes') or 0) / 60:.2f} giờ"
               + (f", đo từ lúc bắt đầu: {measured / 60:.2f} giờ" if measured else
                  "\n(Chưa bấm «Bắt đầu» nên không tự đo được)")
               + "\n\nGiờ máy THỰC TẾ cho cả việc (nhập 0 nếu không muốn ghi):")
        h, ok = QInputDialog.getDouble(self, title, msg, round(default, 2), 0, 1000, 2)
        if not ok:
            return None
        return round(h * 60, 1)

    def edit_actual_selected(self) -> bool:
        j = self._need_job()
        if not j:
            return False
        if j["status"] != "done":
            info_box(self, "Chưa xong", "Chỉ sửa giờ thực tế cho việc đã hoàn thành. "
                                        "Việc đang chạy: bấm «Hoàn thành» để nhập.")
            return False
        m = self._ask_actual(j, "Sửa giờ thực tế")
        if not m:
            return False
        from ..planning.actuals import record_actual
        record_actual(self.db, j["id"], m)
        self.refresh()
        return True

    def reschedule(self, quiet: bool = False) -> Optional[dict]:
        try:
            res = busy(lambda: S.reschedule(self.db))
        except Exception as e:  # noqa: BLE001
            error_box(self, "Lỗi lập lịch", e)
            return None
        self.refresh()
        if not quiet:
            info_box(self, "Đã lập lịch lại", self.schedule_summary(res))
        return res

    @staticmethod
    def schedule_summary(res: dict) -> str:
        lines = [f"Số công việc đã xếp: {res.get('jobs', 0)}"]
        if res.get("makespan_end"):
            lines.append(f"Dự kiến xong toàn bộ: {fmt_dt(res['makespan_end'])} "
                         f"({fmt_minutes(res.get('makespan_minutes', 0))} làm việc)")
        for name, m in (res.get("machines") or {}).items():
            lines.append(f"  • {name}: {m['jobs']} việc, xong lúc {fmt_dt(m['end'])}")
        if res.get("late_orders"):
            lines.append("")
            lines.append(f"⚠ ĐƠN CÓ NGUY CƠ TRỄ HẠN: {', '.join(res['late_orders'])}")
        else:
            lines.append("Không có đơn nào trễ hạn.")
        warns = res.get("warnings") or []
        if warns:
            lines.append("")
            lines.append("Cảnh báo:")
            lines += [f"  - {w}" for w in warns[:10]]
            if len(warns) > 10:
                lines.append(f"  ... và {len(warns) - 10} cảnh báo khác")
        return "\n".join(lines)

    def prioritize_selected(self) -> bool:
        j = self._need_job()
        if not j:
            return False
        top = self.db.q1("SELECT COALESCE(MAX(priority),0) p FROM production_jobs WHERE status!='done'")["p"]
        cur = int(j.get("priority") or 0)
        new = cur if cur >= top and cur > 0 else int(top) + 1
        if not confirm(self, "Ưu tiên đơn hàng",
                       f"Đưa đơn {j['order_code']} lên ưu tiên cao nhất (mức {new}) và lập lịch lại?"):
            return False
        S.set_order_priority(self.db, int(j["order_id"]), new)
        res = self.reschedule(quiet=True)
        if res is not None:
            info_box(self, "Đã ưu tiên", f"Đơn {j['order_code']} được ưu tiên mức {new}.\n\n"
                     + self.schedule_summary(res))
        return True

    def _export_dir(self) -> Path:
        return self.db.files_dir("bang_gia_cong")

    def print_pdf(self) -> Optional[Path]:
        from ..documents.pdf import open_file, work_sheet_pdf
        mid = self.machine_id()
        suffix = re.sub(r"[^A-Za-z0-9_-]+", "_", self.cb_machine.currentText()) if mid is not None else "TatCa"
        path = self._export_dir() / f"BangGiaCong_{suffix}_{datetime.now():%Y%m%d_%H%M}.pdf"
        try:
            busy(lambda: work_sheet_pdf(self.db, path, mid))
        except Exception as e:  # noqa: BLE001
            error_box(self, "Không tạo được PDF", e)
            return None
        if not open_file(path):
            info_box(self, "Đã tạo PDF", f"Đã lưu bảng gia công tại:\n{path}")
        return path

    def export_excel(self) -> Optional[Path]:
        mid = self.machine_id()
        default = str(self._export_dir() / f"BangGiaCong_{datetime.now():%Y%m%d}.xlsx")
        fn, _ = QFileDialog.getSaveFileName(self, "Xuất bảng gia công Excel", default, "Excel (*.xlsx)")
        if not fn:
            return None
        if not fn.lower().endswith(".xlsx"):
            fn += ".xlsx"
        try:
            p = busy(lambda: S.export_work_sheet_xlsx(self.db, fn, mid))
        except Exception as e:  # noqa: BLE001
            error_box(self, "Không xuất được Excel", e)
            return None
        info_box(self, "Đã xuất Excel", f"Đã lưu:\n{p}")
        return Path(p)

    # ------------------------------------------------------------------ chương trình CNC
    def _program_of(self, j: Optional[dict]) -> Optional[Path]:
        if not j:
            return None
        if not j.get("program_path"):
            info_box(self, "Không có chương trình", "Công việc này không có chương trình CNC "
                                                    "(lắp ráp / kiểm tra hoặc chưa phát lệnh).")
            return None
        p = Path(j["program_path"])
        if not p.exists():
            QMessageBox.warning(self, "Không tìm thấy file", f"Không tìm thấy file chương trình:\n{p}")
            return None
        return p

    def open_program(self) -> Optional[Path]:
        from ..documents.pdf import open_file
        p = self._program_of(self._need_job())
        if not p:
            return None
        if not open_file(p.parent):
            info_box(self, "Thư mục chương trình", f"File chương trình nằm tại:\n{p}")
        return p.parent

    def backplot_png(self, j: dict) -> Optional[Path]:
        from ..cam.fanuc import render_backplot
        p = self._program_of(j)
        if not p:
            return None
        text = p.read_text(encoding="utf-8", errors="replace")
        dims = stock_from_gcode(text) or (float(j.get("stock_x") or 0), float(j.get("stock_y") or 0))
        if not dims[0] or not dims[1]:
            dims = (200.0, 150.0)
        out = Path(tempfile.mkdtemp(prefix="smtjig_bp_")) / f"{p.stem}.png"
        title = f"{j.get('program')} {j.get('part_no') or ''} {j.get('side_name') or ''}".strip()
        return render_backplot(text, out, dims[0], dims[1], title=title)

    def show_backplot(self) -> Optional[Path]:
        j = self._need_job()
        if not j:
            return None
        try:
            png = busy(lambda: self.backplot_png(j))
        except Exception as e:  # noqa: BLE001
            error_box(self, "Không vẽ được đường chạy dao", e)
            return None
        if png:
            ImageDialog(f"Đường chạy dao — {j.get('program')} {j.get('part_no') or ''}", png, self,
                        "Nét liền xanh: dao cắt • Nét đứt đỏ: chạy dao nhanh (G00) • Khung đen: phôi. "
                        "Gốc X0 Y0 ở góc dưới-trái phôi.").exec()
        return png

    def simulator_dialog(self, j: dict):
        from ..cam.tooling import load_machine
        from .toolpath_view import ToolpathDialog
        p = self._program_of(j)
        if not p:
            return None
        text = p.read_text(encoding="utf-8", errors="replace")
        dims = stock_from_gcode(text) or (float(j.get("stock_x") or 0), float(j.get("stock_y") or 0))
        machine = load_machine(self.db, j.get("machine_id")) if j.get("machine_kind") == "cnc_mill" else None
        title = f"{j.get('program')} {j.get('part_no') or ''} {j.get('side_name') or ''}".strip()
        return ToolpathDialog(self.db, text, dims[0] or 200, dims[1] or 150, float(j.get("thickness") or 0),
                              machine, title, j.get("cam_program_id"), self)

    def open_simulator(self):
        j = self._need_job()
        if not j:
            return None
        try:
            dlg = busy(lambda: self.simulator_dialog(j))
        except Exception as e:  # noqa: BLE001
            error_box(self, "Không mô phỏng được", e)
            return None
        if dlg:
            dlg.exec()
        return dlg

    def open_trial(self):
        from .toolpath_view import TrialDialog
        j = self._need_job()
        if not j:
            return None
        if not j.get("cam_program_id"):
            info_box(self, "Không có chương trình", "Chọn một việc gia công có chương trình CNC.")
            return None
        dlg = TrialDialog(self.db, j.get("cam_program_id"), j.get("program_no"), j.get("machine_id"),
                          f"{j.get('program')} {j.get('part_no') or ''}", self)
        dlg.exec()
        return dlg

    def nc_files_to_copy(self) -> list[Path]:
        rows = self.table.selected_rows() or [j for j in self.jobs if j["status"] != "done"]
        files: list[Path] = []
        for j in rows:
            if j.get("program_path"):
                p = Path(j["program_path"])
                if p.exists() and p not in files:
                    files.append(p)
        return files

    def copy_nc(self) -> list[Path]:
        files = self.nc_files_to_copy()
        if not files:
            info_box(self, "Không có file", "Không có file chương trình .NC nào để sao chép "
                                            "(chọn các dòng gia công, hoặc bỏ chọn để chép cả máy).")
            return []
        dest = QFileDialog.getExistingDirectory(self, f"Chọn USB / thư mục để chép {len(files)} file NC")
        if not dest:
            return []
        out = []
        skipped = []
        for f in files:
            target = Path(dest) / f.name
            try:
                shutil.copy2(f, target)
                out.append(target)
            except OSError as e:
                skipped.append(f"{f.name}: {e}")
        msg = f"Đã chép {len(out)} file .NC vào:\n{dest}"
        if skipped:
            msg += "\n\nLỗi:\n" + "\n".join(skipped)
        info_box(self, "Sao chép chương trình", msg)
        return out
