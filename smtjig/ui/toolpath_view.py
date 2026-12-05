"""Mô phỏng đường chạy dao 2D/3D, kiểm tra va chạm & hành trình, nhật ký chạy thử trên máy thật."""
from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QFormLayout, QGroupBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QPlainTextEdit, QPushButton, QRadioButton, QSlider, QSplitter,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from ..cam.fanuc import parse_gcode_points
from ..cam.tooling import load_machine, load_tools
from ..cam.verify import (Clamp, VerifyReport, clamps_from_json, clamps_to_json, default_clamps,
                          verify_program)
from .common import info_box

_CLAMP_COLS = [("name", "Tên"), ("x0", "X từ"), ("y0", "Y từ"), ("x1", "X đến"), ("y1", "Y đến"),
               ("height", "Cao (mm)")]


class ToolpathDialog(QDialog):
    """Xem trước đường chạy dao (2D nhìn từ trên / 3D), tua theo tiến trình, kiểm tra chương trình."""

    def __init__(self, db, gcode: str, stock_x: float, stock_y: float, thickness: float,
                 machine: Optional[dict] = None, title: str = "", cam_program_id: Optional[int] = None,
                 parent=None):
        super().__init__(parent)
        from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg, NavigationToolbar2QT
        from matplotlib.figure import Figure
        self.db, self.gcode = db, gcode
        self.sx, self.sy, self.th = float(stock_x or 200), float(stock_y or 150), float(thickness or 8)
        self.machine = machine or load_machine(db)
        self.cam_program_id = cam_program_id
        self.tools = load_tools(db)
        self.lib = {t.t_no: t for t in self.tools}
        self.pts = parse_gcode_points(gcode)
        self.lines = gcode.splitlines()
        self.report: Optional[VerifyReport] = None
        self.mode = "2d"
        self.setWindowTitle(f"Mô phỏng & kiểm tra — {title}".strip(" —"))
        self.resize(1250, 800)

        root = QHBoxLayout(self)
        split = QSplitter(Qt.Horizontal)
        root.addWidget(split)

        # ---- trái: hình
        left = QWidget()
        ll = QVBoxLayout(left)
        bar = QHBoxLayout()
        self.rb2 = QRadioButton("2D nhìn từ trên")
        self.rb3 = QRadioButton("3D")
        self.rb2.setChecked(True)
        grp = QButtonGroup(self)
        grp.addButton(self.rb2)
        grp.addButton(self.rb3)
        self.rb2.toggled.connect(lambda on: self.set_mode("2d" if on else "3d"))
        bar.addWidget(self.rb2)
        bar.addWidget(self.rb3)
        bar.addWidget(QLabel("  Dao:"))
        self.cb_tool = QComboBox()
        self.cb_tool.addItem("Tất cả dao", 0)
        for t in sorted({p[4] for p in self.pts if p[4]}):
            lt = self.lib.get(t)
            self.cb_tool.addItem(f"T{t} {lt.name if lt else '(không có trong thư viện)'}", t)
        self.cb_tool.currentIndexChanged.connect(lambda *_: self.redraw())
        bar.addWidget(self.cb_tool)
        self.chk_rapid = QCheckBox("Hiện chạy nhanh G00")
        self.chk_rapid.setChecked(True)
        self.chk_rapid.toggled.connect(lambda *_: self.redraw())
        bar.addWidget(self.chk_rapid)
        bar.addStretch(1)
        ll.addLayout(bar)
        self.figure = Figure(figsize=(8, 6), dpi=96)
        self.canvas = FigureCanvasQTAgg(self.figure)
        ll.addWidget(NavigationToolbar2QT(self.canvas, self))
        ll.addWidget(self.canvas, 1)
        sl = QHBoxLayout()
        sl.addWidget(QLabel("Tiến trình:"))
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(0, max(0, len(self.pts) - 1))
        self.slider.setValue(self.slider.maximum())
        self.slider.valueChanged.connect(lambda *_: self.redraw())
        sl.addWidget(self.slider, 1)
        ll.addLayout(sl)
        self.lb_pos = QLabel()
        self.lb_pos.setStyleSheet("font-family:Consolas,monospace; color:#1f2937;")
        ll.addWidget(self.lb_pos)
        split.addWidget(left)

        # ---- phải: đồ kẹp + kết quả kiểm tra
        right = QWidget()
        rl = QVBoxLayout(right)
        gk = QGroupBox("Đồ kẹp (tọa độ mặt đang gia công, mm; chiều cao tính từ mặt trên phôi)")
        gl = QVBoxLayout(gk)
        self.tbl = QTableWidget(0, len(_CLAMP_COLS))
        self.tbl.setHorizontalHeaderLabels([c[1] for c in _CLAMP_COLS])
        self.tbl.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.tbl.setSelectionBehavior(QAbstractItemView.SelectRows)
        gl.addWidget(self.tbl)
        kb = QHBoxLayout()
        for text, slot in (("Thêm kẹp", self.add_clamp), ("Xóa kẹp", self.remove_clamp),
                           ("Kẹp mặc định", self.use_default_clamps)):
            b = QPushButton(text)
            b.clicked.connect(lambda *_, s=slot: s())
            kb.addWidget(b)
        gl.addLayout(kb)
        rl.addWidget(gk)
        self.btn_verify = QPushButton("Kiểm tra chương trình")
        self.btn_verify.setMinimumHeight(34)
        self.btn_verify.setStyleSheet("QPushButton{background:#1d4ed8;color:white;font-weight:600;}")
        self.btn_verify.clicked.connect(lambda *_: self.run_verify())
        rl.addWidget(self.btn_verify)
        m = self.machine
        g54 = "chưa nhập" if m.get("g54_x") is None else \
            f"X{m.get('g54_x')} Y{m.get('g54_y')} Z{m.get('g54_z')}"
        info = QLabel(f"Phôi {self.sx:g}×{self.sy:g}×{self.th:g} mm • Máy {m.get('name')} hành trình "
                      f"{m.get('travel_x')}×{m.get('travel_y')}×{m.get('travel_z')} • G54: {g54}")
        info.setWordWrap(True)
        info.setStyleSheet("color:#374151;")
        rl.addWidget(info)
        self.lb_sum = QLabel()
        self.lb_sum.setStyleSheet("font-weight:600;")
        rl.addWidget(self.lb_sum)
        self.issues = QListWidget()
        self.issues.setWordWrap(True)
        self.issues.itemClicked.connect(self._goto_issue)
        rl.addWidget(self.issues, 1)
        hint = QLabel("Bấm vào một lỗi để tua hình tới vị trí đó. Kẹp được lưu cùng chương trình khi kiểm tra.")
        hint.setWordWrap(True)
        hint.setStyleSheet("color:#6b7280;")
        rl.addWidget(hint)
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.button(QDialogButtonBox.Close).setText("Đóng")
        bb.rejected.connect(self.reject)
        rl.addWidget(bb)
        split.addWidget(right)
        split.setSizes([800, 450])

        saved = []
        if cam_program_id:
            r = db.q1("SELECT clamps FROM cam_programs WHERE id=?", (cam_program_id,))
            saved = clamps_from_json(r["clamps"]) if r and r["clamps"] else []
        self.set_clamps(saved or default_clamps(self.sx, self.sy, db))
        self.run_verify()

    # ------------------------------------------------------------------ đồ kẹp
    def set_clamps(self, clamps: list[Clamp]) -> None:
        self.tbl.setRowCount(0)
        for c in clamps:
            self._append_row(c)

    def _append_row(self, c: Clamp) -> None:
        r = self.tbl.rowCount()
        self.tbl.insertRow(r)
        for k, (key, _) in enumerate(_CLAMP_COLS):
            v = getattr(c, key)
            self.tbl.setItem(r, k, QTableWidgetItem(v if isinstance(v, str) else f"{v:g}"))

    def clamps(self) -> list[Clamp]:
        out = []
        for r in range(self.tbl.rowCount()):
            vals = {}
            try:
                for k, (key, _) in enumerate(_CLAMP_COLS):
                    it = self.tbl.item(r, k)
                    txt = (it.text() if it else "").strip()
                    vals[key] = txt if key == "name" else float(txt.replace(",", "."))
            except ValueError:
                continue
            out.append(Clamp(**vals).norm())
        return out

    def add_clamp(self) -> None:
        n = self.tbl.rowCount() + 1
        h = float(self.db.get_setting("cam_clamp_h", "15") or 15)
        self._append_row(Clamp(-25, -25, 5, 5, h, f"K{n}"))

    def remove_clamp(self) -> None:
        rows = sorted({i.row() for i in self.tbl.selectedIndexes()}, reverse=True)
        for r in rows or ([self.tbl.rowCount() - 1] if self.tbl.rowCount() else []):
            self.tbl.removeRow(r)

    def use_default_clamps(self) -> None:
        self.set_clamps(default_clamps(self.sx, self.sy, self.db))

    # ------------------------------------------------------------------ kiểm tra
    def run_verify(self) -> VerifyReport:
        clamps = self.clamps()
        self.report = verify_program(self.gcode, self.sx, self.sy, self.th, self.tools, self.machine,
                                     clamps=clamps, db=self.db)
        if self.cam_program_id:
            self.db.update("cam_programs", self.cam_program_id, clamps=clamps_to_json(clamps))
        self.issues.clear()
        for i in self.report.issues:
            it = QListWidgetItem(i.text())
            it.setForeground(Qt.red if i.level == "error" else Qt.darkYellow)
            it.setData(Qt.UserRole, i.line)
            self.issues.addItem(it)
        ok = self.report.ok
        self.lb_sum.setText(("✔ Không có lỗi chặn. " if ok else "✖ Có lỗi - sửa trước khi chạy máy. ")
                            + self.report.summary())
        self.lb_sum.setStyleSheet(f"font-weight:600; color:{'#15803d' if ok else '#b91c1c'};")
        self.redraw()
        return self.report

    def _goto_issue(self, item: QListWidgetItem) -> None:
        line = item.data(Qt.UserRole)
        if not line:
            return
        for k, p in enumerate(self.pts):
            if p[5] + 1 >= line:
                self.slider.setValue(k)
                return

    # ------------------------------------------------------------------ vẽ
    def set_mode(self, mode: str) -> None:
        self.mode = mode
        if (mode == "3d") != self.rb3.isChecked():
            (self.rb3 if mode == "3d" else self.rb2).setChecked(True)
        self.redraw()

    def _segments(self, upto: int):
        want = self.cb_tool.currentData() or 0
        show_rapid = self.chk_rapid.isChecked()
        cut, rapid = [], []
        for a, b in zip(self.pts[:upto], self.pts[1:upto + 1]):
            if a[4] != b[4] or a[2] >= 99 or b[2] >= 99:
                continue
            if want and b[4] != want:
                continue
            if b[3]:
                if show_rapid:
                    rapid.append((a[:3], b[:3]))
            else:
                cut.append((a[:3], b[:3]))
        return cut, rapid

    def redraw(self) -> None:
        if not self.pts:
            return
        upto = self.slider.value()
        cut, rapid = self._segments(upto)
        cur = self.pts[min(upto, len(self.pts) - 1)]
        t = self.lib.get(cur[4])
        src = self.lines[cur[5]].strip() if cur[5] < len(self.lines) else ""
        self.lb_pos.setText(f"Dòng {cur[5] + 1}: {src[:60]}   |   T{cur[4]}   X{cur[0]:.3f} Y{cur[1]:.3f} "
                            f"Z{cur[2]:.3f}")
        fig = self.figure
        fig.clear()
        if self.mode == "3d":
            self._draw3d(fig, cut, rapid, cur)
        else:
            self._draw2d(fig, cut, rapid, cur, t.radius if t else 0.5)
        self.canvas.draw_idle()

    def _err_points(self):
        if not self.report:
            return []
        return [(i.x, i.y, i.z) for i in self.report.errors if i.x is not None]

    def _draw2d(self, fig, cut, rapid, cur, r) -> None:
        from matplotlib.collections import LineCollection
        from matplotlib.patches import Circle, Rectangle
        ax = fig.add_subplot(111)
        ax.add_patch(Rectangle((0, 0), self.sx, self.sy, fill=True, fc="#f5f5f4", ec="black", lw=1.2))
        for c in self.clamps():
            ax.add_patch(Rectangle((c.x0, c.y0), c.x1 - c.x0, c.y1 - c.y0, fc="#f59e0b", alpha=0.45, ec="#b45309"))
            ax.text((c.x0 + c.x1) / 2, (c.y0 + c.y1) / 2, f"{c.name}\nH{c.height:g}", ha="center", va="center",
                    fontsize=7)
        if cut:
            ax.add_collection(LineCollection([[(a[0], a[1]), (b[0], b[1])] for a, b in cut],
                                             colors="tab:blue", linewidths=0.6))
        if rapid:
            ax.add_collection(LineCollection([[(a[0], a[1]), (b[0], b[1])] for a, b in rapid],
                                             colors="red", linewidths=0.5, linestyles="--"))
        ax.add_patch(Circle((cur[0], cur[1]), max(r, 0.5), fc="#16a34a", ec="black", alpha=0.8, zorder=5))
        errs = self._err_points()
        if errs:
            ax.scatter([e[0] for e in errs], [e[1] for e in errs], marker="x", s=80, c="#dc2626", zorder=6)
        pad = 30
        ax.set_xlim(-pad, self.sx + pad)
        ax.set_ylim(-pad, self.sy + pad)
        ax.set_aspect("equal")
        ax.grid(True, lw=0.3, alpha=0.5)
        ax.set_xlabel("X (mm)")
        ax.set_ylabel("Y (mm)")
        ax.set_title("Xanh: cắt • Đỏ đứt: G00 • Cam: kẹp • Xanh lá: dao • X đỏ: lỗi", fontsize=9)
        fig.tight_layout()

    def _draw3d(self, fig, cut, rapid, cur) -> None:
        from mpl_toolkits.mplot3d.art3d import Line3DCollection
        ax = fig.add_subplot(111, projection="3d")
        sx, sy, th = self.sx, self.sy, self.th
        # khung phôi
        for z in (0, -th):
            ax.plot([0, sx, sx, 0, 0], [0, 0, sy, sy, 0], [z] * 5, color="black", lw=0.8)
        for x, y in ((0, 0), (sx, 0), (sx, sy), (0, sy)):
            ax.plot([x, x], [y, y], [0, -th], color="black", lw=0.8)
        for c in self.clamps():
            ax.bar3d(c.x0, c.y0, 0, c.x1 - c.x0, c.y1 - c.y0, c.height, color="#f59e0b", alpha=0.35, shade=True)
        if cut:
            ax.add_collection3d(Line3DCollection(cut, colors="tab:blue", linewidths=0.5))
        if rapid:
            ax.add_collection3d(Line3DCollection(rapid, colors="red", linewidths=0.4, linestyles="--"))
        ax.scatter([cur[0]], [cur[1]], [cur[2]], c="#16a34a", s=40, depthshade=False)
        errs = self._err_points()
        if errs:
            ax.scatter([e[0] for e in errs], [e[1] for e in errs], [e[2] for e in errs], marker="x", c="#dc2626",
                       s=60, depthshade=False)
        zs = [p[2] for p in self.pts if p[2] < 99]
        ax.set_xlim(-20, sx + 20)
        ax.set_ylim(-20, sy + 20)
        ax.set_zlim(min(zs + [-th]) - 2, max(zs + [10]) + 2)
        try:
            ax.set_box_aspect((sx + 40, sy + 40, max(40.0, (sx + sy) / 6)))
        except AttributeError:
            pass
        ax.set_xlabel("X")
        ax.set_ylabel("Y")
        ax.set_zlabel("Z")


# --------------------------------------------------------------------------- nhật ký chạy thử
class TrialDialog(QDialog):
    """Ghi kết quả chạy thử chương trình trên máy thật + quy trình chạy thử + gợi ý alarm."""

    def __init__(self, db, cam_program_id: Optional[int], program_no: Optional[int], machine_id: Optional[int],
                 title: str = "", parent=None):
        super().__init__(parent)
        from ..cam import trial as TR
        self.db, self.TR = db, TR
        self.cam_program_id, self.program_no, self.machine_id = cam_program_id, program_no, machine_id
        self.setWindowTitle(f"Chạy thử trên máy — {title}".strip(" —"))
        self.resize(820, 680)
        lay = QVBoxLayout(self)
        st = QLabel(TR.post_status(db))
        st.setStyleSheet("font-weight:600; color:#1d4ed8;")
        lay.addWidget(st)
        ck = QGroupBox("Quy trình chạy thử")
        cl = QVBoxLayout(ck)
        for i, s in enumerate(TR.CHECKLIST, 1):
            lb = QLabel(f"{i}. {s}")
            lb.setWordWrap(True)
            cl.addWidget(lb)
        lay.addWidget(ck)
        box = QGroupBox("Ghi kết quả")
        form = QFormLayout(box)
        self.cb_result = QComboBox()
        for k, v in TR.RESULTS:
            self.cb_result.addItem(v, k)
        form.addRow("Kết quả", self.cb_result)
        self.ed_alarm = QLineEdit()
        self.ed_alarm.setPlaceholderText("VD: PS0010, 500...")
        self.ed_alarm.textChanged.connect(lambda t: self.lb_hint.setText(TR.alarm_hint(t)))
        form.addRow("Alarm (nếu có)", self.ed_alarm)
        self.lb_hint = QLabel()
        self.lb_hint.setWordWrap(True)
        self.lb_hint.setStyleSheet("color:#b45309;")
        form.addRow("", self.lb_hint)
        self.ed_issues = QPlainTextEdit()
        self.ed_issues.setPlaceholderText("Hiện tượng: dừng ở dòng nào, lệch kích thước bao nhiêu, rung, cháy...")
        self.ed_issues.setMaximumHeight(70)
        form.addRow("Hiện tượng / đo được", self.ed_issues)
        self.ed_actions = QPlainTextEdit()
        self.ed_actions.setPlaceholderText("Đã sửa gì: chỉnh post, bù dao, chế độ cắt...")
        self.ed_actions.setMaximumHeight(70)
        form.addRow("Cách xử lý", self.ed_actions)
        self.ed_op = QLineEdit()
        form.addRow("Người chạy", self.ed_op)
        lay.addWidget(box)
        self.history = QListWidget()
        lay.addWidget(QLabel("Nhật ký gần đây"))
        lay.addWidget(self.history, 1)
        bb = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Close)
        bb.button(QDialogButtonBox.Save).setText("Lưu nhật ký")
        bb.button(QDialogButtonBox.Close).setText("Đóng")
        bb.accepted.connect(self.save)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.load_history()

    def load_history(self) -> None:
        self.history.clear()
        for r in self.TR.list_trials(self.db, 50):
            txt = f"{r['tried_at'][:16].replace('T', ' ')}  O{r['program_no'] or '?'}  {r.get('machine') or ''}  " \
                  f"Post V{r['post_version']}  {r['result_name']}"
            if r["alarm"]:
                txt += f"  Alarm {r['alarm']}"
            if r["issues"]:
                txt += f" — {r['issues']}"
            if r["actions"]:
                txt += f" → {r['actions']}"
            self.history.addItem(txt)

    def save(self) -> Optional[int]:
        tid = self.TR.record_trial(
            self.db, cam_program_id=self.cam_program_id, program_no=self.program_no, machine_id=self.machine_id,
            result=self.cb_result.currentData(), alarm=self.ed_alarm.text(),
            issues=self.ed_issues.toPlainText(), actions=self.ed_actions.toPlainText(), operator=self.ed_op.text())
        self.load_history()
        info_box(self, "Đã lưu", "Đã ghi nhật ký chạy thử.")
        return tid
