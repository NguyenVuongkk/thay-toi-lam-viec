"""Giao diện DXF to NC: Mở DXF → kiểm tra gán layer → tham số phôi/dao → Tạo NC (xem trước) → Lưu NC."""
from __future__ import annotations

import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QBrush, QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout,
                               QGraphicsScene, QGraphicsView, QGroupBox, QHBoxLayout, QHeaderView, QLabel,
                               QMainWindow, QMessageBox, QPlainTextEdit, QPushButton, QSpinBox, QSplitter,
                               QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget)

from . import APP_NAME, __version__, core
from .geom import Seg

ACI = {1: "#e00000", 2: "#d0c000", 3: "#00a000", 4: "#00a0c0", 5: "#0040ff", 6: "#c000c0", 7: "#303030",
       8: "#808080", 9: "#b0b0b0", 11: "#ff8080"}
OP_COLOR = {"drill": "#0060ff", "engrave": "#c000c0", "cut": "#e00000"}
MATERIALS = ["ACRYLIC", "MIKA", "POM", "FR4", "BAKELITE", "DUROSTONE", "NHOM 6061"]
HINT = ("Mẹo: phần mềm tự lấy vùng bên trong biên cắt (layer đỏ) nên khung bản vẽ thường tự bị bỏ. "
        "Nếu khung/ghi chú nằm chung layer với nét khắc mà vẫn bị khắc, hãy xóa khung trong CAD "
        "hoặc đặt layer đó là 'Bỏ qua'.")


def _dspin(v, lo, hi, step=0.1, dec=3, suffix=" mm") -> QDoubleSpinBox:
    s = QDoubleSpinBox()
    s.setRange(lo, hi)
    s.setDecimals(dec)
    s.setSingleStep(step)
    s.setValue(v)
    s.setSuffix(suffix)
    return s


class Preview(QGraphicsView):
    """Xem trước đường dao: lăn chuột = phóng to, kéo = di chuyển."""

    def __init__(self):
        super().__init__()
        self.setScene(QGraphicsScene(self))
        self.setRenderHint(QPainter.Antialiasing)
        self.setDragMode(QGraphicsView.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.setBackgroundBrush(QBrush(QColor("#fbfbf8")))
        self.scale(1, -1)
        self.show_rapid = True

    def wheelEvent(self, e):
        k = 1.25 if e.angleDelta().y() > 0 else 0.8
        self.scale(k, k)

    def fit(self):
        r = self.scene().itemsBoundingRect()
        if r.width() > 0:
            self.fitInView(r.adjusted(-10, -10, 10, 10), Qt.KeepAspectRatio)

    def show_program(self, prog: Optional[core.Program]):
        sc = self.scene()
        sc.clear()
        if not prog or not prog.ops:
            return
        rapid = QPainterPath()
        for op in prog.ops:
            path = QPainterPath()
            pos = [0.0, 0.0, 1.0]
            for m in op.moves:
                nx = pos[0] if m.x is None else m.x
                ny = pos[1] if m.y is None else m.y
                nz = pos[2] if m.z is None else m.z
                if m.g == 0:
                    rapid.moveTo(pos[0], pos[1])
                    rapid.lineTo(nx, ny)
                    path.moveTo(nx, ny)
                elif m.g in (2, 3) and m.i is not None:
                    s = Seg("A", (pos[0], pos[1]), (nx, ny), (pos[0] + m.i, pos[1] + (m.j or 0)), m.g == 3)
                    for q in s.points(0.02)[1:]:
                        path.lineTo(*q)
                else:
                    if (nx, ny) != (pos[0], pos[1]):
                        path.lineTo(nx, ny)
                pos = [nx, ny, nz]
            pen = QPen(QColor(OP_COLOR.get(op.kind, "#000")), 0)
            pen.setCosmetic(True)
            pen.setWidthF(1.3 if op.kind != "engrave" else 1.0)
            sc.addPath(path, pen)
        if self.show_rapid:
            pen = QPen(QColor("#9a9a9a"), 0, Qt.DashLine)
            pen.setCosmetic(True)
            sc.addPath(rapid, pen)
        # gốc G54
        w, h = prog.size
        ax = QPen(QColor("#00a000"), 0)
        ax.setCosmetic(True)
        ax.setWidthF(2)
        L = max(10.0, min(w, h) * 0.08)
        sc.addLine(0, 0, L, 0, ax)
        sc.addLine(0, 0, 0, L, ax)
        self.fit()


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"{APP_NAME} {__version__} — xuất chương trình CNC Fanuc từ DXF")
        self.resize(1300, 820)
        self.params = core.load_params()
        self.data: Optional[core.DxfData] = None
        self.prog: Optional[core.Program] = None
        self.nc_text = ""
        self.pool = ThreadPoolExecutor(1)
        self._job = None
        self._job_done = None
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._poll)
        self.setAcceptDrops(True)

        # --- thanh nút
        self.b_open = QPushButton("① Mở DXF…")
        self.b_make = QPushButton("② Tạo NC")
        self.b_save = QPushButton("③ Lưu NC…")
        self.b_make.setEnabled(False)
        self.b_save.setEnabled(False)
        for b in (self.b_open, self.b_make, self.b_save):
            b.setMinimumHeight(34)
        self.b_open.clicked.connect(self.open_dxf)
        self.b_make.clicked.connect(self.make_nc)
        self.b_save.clicked.connect(self.save_nc)
        self.lbl_file = QLabel("Chưa mở file. Có thể kéo-thả file DXF vào cửa sổ.")
        top = QHBoxLayout()
        for w in (self.b_open, self.b_make, self.b_save):
            top.addWidget(w)
        top.addWidget(self.lbl_file, 1)

        # --- tab trái
        self.tabs = QTabWidget()
        self.tabs.addTab(self._tab_main(), "Layer && phôi")
        self.tabs.addTab(self._tab_tools(), "Dao && máy")

        # --- phải: xem trước + thông tin
        self.view = Preview()
        self.chk_rapid = QCheckBox("Hiện đường chạy nhanh (G0)")
        self.chk_rapid.setChecked(True)
        self.chk_rapid.toggled.connect(self._toggle_rapid)
        self.lbl_stats = QLabel("")
        self.lbl_stats.setWordWrap(True)
        self.txt_log = QPlainTextEdit()
        self.txt_log.setReadOnly(True)
        self.txt_log.setMaximumHeight(150)
        self.txt_nc = QPlainTextEdit()
        self.txt_nc.setReadOnly(True)
        self.txt_nc.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.txt_nc.setStyleSheet("font-family: Consolas, monospace;")
        rt = QTabWidget()
        pv = QWidget()
        lv = QVBoxLayout(pv)
        lv.setContentsMargins(0, 0, 0, 0)
        lv.addWidget(self.view, 1)
        row = QHBoxLayout()
        row.addWidget(QLabel("<span style='color:#0060ff'>■ lỗ</span> &nbsp; "
                             "<span style='color:#c000c0'>■ khắc</span> &nbsp; "
                             "<span style='color:#e00000'>■ cắt biên</span> &nbsp; "
                             "<span style='color:#00a000'>┗ gốc G54</span>"))
        row.addStretch(1)
        row.addWidget(self.chk_rapid)
        bfit = QPushButton("Vừa màn hình")
        bfit.clicked.connect(self.view.fit)
        row.addWidget(bfit)
        lv.addLayout(row)
        rt.addTab(pv, "Xem trước đường dao")
        rt.addTab(self.txt_nc, "Nội dung NC")
        right = QWidget()
        lr = QVBoxLayout(right)
        lr.setContentsMargins(0, 0, 0, 0)
        lr.addWidget(rt, 1)
        lr.addWidget(self.lbl_stats)
        lr.addWidget(QLabel("Cảnh báo / ghi chú:"))
        lr.addWidget(self.txt_log)

        sp = QSplitter()
        sp.addWidget(self.tabs)
        sp.addWidget(right)
        sp.setSizes([430, 870])
        cw = QWidget()
        lay = QVBoxLayout(cw)
        lay.addLayout(top)
        lay.addWidget(sp, 1)
        self.setCentralWidget(cw)
        self._load_params_to_ui()

    # ------------------------------------------------------------------ tab
    def _tab_main(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        g = QGroupBox("Layer → thao tác (tự đoán, sửa được, phần mềm nhớ theo tên layer)")
        gl = QVBoxLayout(g)
        self.tbl_layers = QTableWidget(0, 4)
        self.tbl_layers.setHorizontalHeaderLabels(["Layer", "Màu", "Số hình", "Thao tác"])
        self.tbl_layers.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.tbl_layers.verticalHeader().setVisible(False)
        gl.addWidget(self.tbl_layers)
        hint = QLabel(HINT)
        hint.setWordWrap(True)
        hint.setStyleSheet("color:#666;")
        gl.addWidget(hint)
        v.addWidget(g, 1)

        g2 = QGroupBox("Phôi && gia công")
        f = QFormLayout(g2)
        self.cb_mat = QComboBox()
        self.cb_mat.setEditable(True)
        self.cb_mat.addItems(MATERIALS)
        self.sp_thick = _dspin(3.0, 0.1, 100, 0.5)
        self.sp_skin = _dspin(0.3, -2, 50, 0.05)
        self.sp_skin.setToolTip("Chiều dày da để lại khi cắt biên/lỗ (giữ chi tiết dính tấm). "
                                "Đặt 0 để cắt vừa hết, số âm để cắt lố xuống bàn.")
        self.lbl_depth = QLabel()
        self.sp_eng = _dspin(0.1, 0.01, 5, 0.05)
        self.chk_chamfer = QCheckBox("Vát mép biên bằng dao vát, sâu")
        self.sp_chamfer = _dspin(0.1, 0.01, 3, 0.05)
        hc = QHBoxLayout()
        hc.addWidget(self.chk_chamfer)
        hc.addWidget(self.sp_chamfer)
        self.sp_offx = _dspin(10, -1000, 1000, 1)
        self.sp_offy = _dspin(10, -1000, 1000, 1)
        ho = QHBoxLayout()
        ho.addWidget(QLabel("X"))
        ho.addWidget(self.sp_offx)
        ho.addWidget(QLabel("Y"))
        ho.addWidget(self.sp_offy)
        self.cb_cut = QComboBox()
        self.cb_eng = QComboBox()
        self.chk_auto = QCheckBox("Tự hạ dao nếu góc lõm nhỏ hơn bán kính dao")
        f.addRow("Vật liệu", self.cb_mat)
        f.addRow("Dày phôi", self.sp_thick)
        f.addRow("Da chừa lại", self.sp_skin)
        f.addRow("", self.lbl_depth)
        f.addRow("Sâu khắc", self.sp_eng)
        f.addRow(hc)
        f.addRow("Gốc G54 = góc dưới-trái\nbiên chi tiết lùi", ho)
        f.addRow("Dao cắt biên", self.cb_cut)
        f.addRow("", self.chk_auto)
        f.addRow("Dao khắc", self.cb_eng)
        for s in (self.sp_thick, self.sp_skin):
            s.valueChanged.connect(self._upd_depth)
        v.addWidget(g2)
        return w

    def _tab_tools(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        g = QGroupBox("Danh sách dao (H = số dao)")
        gl = QVBoxLayout(g)
        self.tbl_tools = QTableWidget(0, 6)
        self.tbl_tools.setHorizontalHeaderLabels(["T", "Loại", "Ø (mm)", "S (v/ph)", "F chạy", "F cắm"])
        self.tbl_tools.verticalHeader().setVisible(False)
        self.tbl_tools.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        gl.addWidget(self.tbl_tools)
        hb = QHBoxLayout()
        ba = QPushButton("+ Thêm dao")
        bd = QPushButton("− Xóa dao chọn")
        ba.clicked.connect(lambda: self._add_tool_row(core.Tool(self._next_tool_no())))
        bd.clicked.connect(lambda: self.tbl_tools.removeRow(self.tbl_tools.currentRow()))
        hb.addWidget(ba)
        hb.addWidget(bd)
        hb.addStretch(1)
        gl.addLayout(hb)
        v.addWidget(g, 1)

        g2 = QGroupBox("Chạy dao && máy Fanuc")
        f = QFormLayout(g2)
        self.sp_helix = _dspin(0.3, 0.02, 5, 0.05)
        self.sp_ramp = _dspin(0.3, 0.02, 5, 0.05)
        self.sp_safe = _dspin(1.0, 0.2, 100, 0.5)
        self.sp_appr = _dspin(0.2, 0.0, 10, 0.1)
        self.sp_retf = _dspin(1200, 10, 20000, 100, 0, "")
        self.sp_ratio = _dspin(0.6, 0.2, 0.95, 0.05, 2, "")
        self.chk_n = QCheckBox("Đánh số dòng N")
        self.chk_a = QCheckBox("Có trục A (ghi A0.)")
        self.chk_m8 = QCheckBox("Bật nước làm mát M8/M9")
        f.addRow("Bước xoắn lỗ / vòng", self.sp_helix)
        f.addRow("Bước vào dao biên / vòng", self.sp_ramp)
        f.addRow("Z an toàn", self.sp_safe)
        f.addRow("Z bắt đầu cắm", self.sp_appr)
        f.addRow("F rút dao", self.sp_retf)
        f.addRow("Dao lỗ ≤ tỉ lệ × Ø lỗ", self.sp_ratio)
        f.addRow(self.chk_n)
        f.addRow(self.chk_a)
        f.addRow(self.chk_m8)
        v.addWidget(g2)
        b = QPushButton("Lưu làm mặc định")
        b.clicked.connect(lambda: (self._ui_to_params(), core.save_params(self.params),
                                   self.statusBar().showMessage("Đã lưu cài đặt", 3000)))
        v.addWidget(b)
        return w

    def _next_tool_no(self) -> int:
        nos = [int(self.tbl_tools.item(r, 0).text() or 0) for r in range(self.tbl_tools.rowCount())
               if self.tbl_tools.item(r, 0)]
        return max(nos + [0]) + 1

    def _add_tool_row(self, t: core.Tool) -> None:
        r = self.tbl_tools.rowCount()
        self.tbl_tools.insertRow(r)
        self.tbl_tools.setItem(r, 0, QTableWidgetItem(str(t.no)))
        cb = QComboBox()
        cb.addItems(["flat", "chamfer"])
        cb.setItemText(0, "Phay đầu bằng")
        cb.setItemText(1, "Dao vát (khắc)")
        cb.setCurrentIndex(1 if t.kind == "chamfer" else 0)
        self.tbl_tools.setCellWidget(r, 1, cb)
        for c, v in ((2, t.dia), (3, t.rpm), (4, t.feed), (5, t.plunge)):
            self.tbl_tools.setItem(r, c, QTableWidgetItem(f"{v:g}"))

    def _read_tools(self):
        tools = []
        for r in range(self.tbl_tools.rowCount()):
            try:
                val = lambda c: float(self.tbl_tools.item(r, c).text().replace(",", "."))  # noqa: E731
                kind = "chamfer" if self.tbl_tools.cellWidget(r, 1).currentIndex() == 1 else "flat"
                tools.append(core.Tool(int(val(0)), kind, val(2), int(val(3)), val(4), val(5)))
            except (AttributeError, ValueError):
                continue
        return tools

    def _fill_tool_combos(self) -> None:
        for cb, want, kinds in ((self.cb_cut, self.params.cut_tool, ("flat",)),
                                (self.cb_eng, self.params.engrave_tool, ("chamfer", "flat"))):
            cb.clear()
            for t in self.params.tools:
                if t.kind in kinds:
                    cb.addItem(f"T{t.no} — {t.label.lower()}", t.no)
            i = cb.findData(want)
            cb.setCurrentIndex(max(i, 0))

    def _load_params_to_ui(self) -> None:
        p = self.params
        self.cb_mat.setCurrentText(p.material)
        self.sp_thick.setValue(p.thickness)
        self.sp_skin.setValue(p.skin)
        self.sp_eng.setValue(p.engrave_depth)
        self.chk_chamfer.setChecked(p.chamfer_outline)
        self.sp_chamfer.setValue(p.chamfer_depth)
        self.sp_offx.setValue(p.off_x)
        self.sp_offy.setValue(p.off_y)
        self.chk_auto.setChecked(p.auto_tool)
        self.sp_helix.setValue(p.helix_pitch)
        self.sp_ramp.setValue(p.ramp_pitch)
        self.sp_safe.setValue(p.safe_z)
        self.sp_appr.setValue(p.approach_z)
        self.sp_retf.setValue(p.retract_feed)
        self.sp_ratio.setValue(p.drill_ratio)
        self.chk_n.setChecked(p.line_numbers)
        self.chk_a.setChecked(p.a_axis)
        self.chk_m8.setChecked(p.coolant)
        self.tbl_tools.setRowCount(0)
        for t in p.tools:
            self._add_tool_row(t)
        self._fill_tool_combos()
        self._upd_depth()

    def _ui_to_params(self) -> core.Params:
        p = self.params
        p.material = self.cb_mat.currentText().strip() or "ACRYLIC"
        p.thickness = self.sp_thick.value()
        p.skin = self.sp_skin.value()
        p.engrave_depth = self.sp_eng.value()
        p.chamfer_outline = self.chk_chamfer.isChecked()
        p.chamfer_depth = self.sp_chamfer.value()
        p.off_x = self.sp_offx.value()
        p.off_y = self.sp_offy.value()
        p.auto_tool = self.chk_auto.isChecked()
        p.helix_pitch = self.sp_helix.value()
        p.ramp_pitch = self.sp_ramp.value()
        p.safe_z = self.sp_safe.value()
        p.approach_z = self.sp_appr.value()
        p.retract_feed = self.sp_retf.value()
        p.drill_ratio = self.sp_ratio.value()
        p.line_numbers = self.chk_n.isChecked()
        p.a_axis = self.chk_a.isChecked()
        p.coolant = self.chk_m8.isChecked()
        tools = self._read_tools()
        if tools:
            p.tools = tools
        if self.cb_cut.currentData() is not None:
            p.cut_tool = int(self.cb_cut.currentData())
        if self.cb_eng.currentData() is not None:
            p.engrave_tool = int(self.cb_eng.currentData())
        self._fill_tool_combos()
        for r in range(self.tbl_layers.rowCount()):
            name = self.tbl_layers.item(r, 0).text()
            p.layer_ops[name] = self.tbl_layers.cellWidget(r, 3).currentData()
        return p

    def _upd_depth(self) -> None:
        d = self.sp_thick.value() - self.sp_skin.value()
        self.lbl_depth.setText(f"→ cắt biên/lỗ sâu Z-{d:.2f}")

    def _toggle_rapid(self, on: bool) -> None:
        self.view.show_rapid = on
        self.view.show_program(self.prog)

    # ------------------------------------------------------------------ việc nền
    def _run(self, fn, done) -> None:
        QApplication.setOverrideCursor(Qt.WaitCursor)
        self.b_open.setEnabled(False)
        self.b_make.setEnabled(False)
        self._t0 = time.time()
        self._job = self.pool.submit(fn)
        self._job_done = done
        self._timer.start(100)

    def _poll(self) -> None:
        if not self._job or not self._job.done():
            self.statusBar().showMessage(f"Đang xử lý… {time.time() - self._t0:.0f} s")
            return
        self._timer.stop()
        QApplication.restoreOverrideCursor()
        self.b_open.setEnabled(True)
        self.b_make.setEnabled(self.data is not None)
        job, self._job = self._job, None
        try:
            res = job.result()
        except Exception as e:  # noqa: BLE001
            QMessageBox.critical(self, "Lỗi", f"{type(e).__name__}: {e}")
            self.statusBar().clearMessage()
            return
        self.statusBar().showMessage(f"Xong trong {time.time() - self._t0:.1f} s", 5000)
        self._job_done(res)

    def wait_idle(self, timeout: float = 120) -> None:
        """Dùng cho test/selftest: chờ việc nền xong."""
        t = time.time()
        while self._job is not None and time.time() - t < timeout:
            QApplication.processEvents()
            time.sleep(0.02)
            self._poll()

    # ------------------------------------------------------------------ thao tác
    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        for u in e.mimeData().urls():
            if u.toLocalFile().lower().endswith(".dxf"):
                self.load(u.toLocalFile())
                break

    def open_dxf(self) -> None:
        f, _ = QFileDialog.getOpenFileName(self, "Chọn bản vẽ DXF", "", "DXF (*.dxf)")
        if f:
            self.load(f)

    def load(self, path: str) -> None:
        self._ui_to_params()
        remembered = dict(self.params.layer_ops)
        self.lbl_file.setText(f"Đang đọc {Path(path).name}…")
        self._run(lambda: core.read_dxf(path, remembered), self._loaded)

    def _loaded(self, data: core.DxfData) -> None:
        self.data = data
        self.prog = None
        self.b_save.setEnabled(False)
        self.lbl_file.setText(f"<b>{Path(data.path).name}</b> — {len(data.items)} hình")
        t = self.tbl_layers
        t.setRowCount(0)
        for li in sorted(data.layers.values(), key=lambda x: (x.op == core.OP_IGNORE, x.name)):
            r = t.rowCount()
            t.insertRow(r)
            t.setItem(r, 0, QTableWidgetItem(li.name))
            it = QTableWidgetItem(str(li.color))
            it.setBackground(QColor(ACI.get(li.color, "#ffffff")))
            it.setForeground(QColor("#ffffff" if li.color in (1, 5, 6, 7) else "#000000"))
            t.setItem(r, 1, it)
            extra = f" (+{li.texts} chữ)" if li.texts else ""
            t.setItem(r, 2, QTableWidgetItem(f"{li.count}{extra}"))
            cb = QComboBox()
            for k, v in core.OP_NAMES.items():
                cb.addItem(v, k)
            cb.setCurrentIndex(cb.findData(li.op))
            t.setCellWidget(r, 3, cb)
        t.resizeColumnsToContents()
        t.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        texts = sum(li.texts for li in data.layers.values()
                    if li.op != core.OP_IGNORE and li.name.lower() not in ("khung bv",))
        if texts:
            self.txt_log.setPlainText(f"Lưu ý: có {texts} chữ dạng TEXT/MTEXT — không được khắc; nếu cần khắc "
                                      "hãy Explode chữ thành nét trong CAD.")
        else:
            self.txt_log.clear()
        self.make_nc()

    def make_nc(self) -> None:
        if not self.data:
            return
        p = self._ui_to_params()
        data = self.data
        name = Path(data.path).name

        def job():
            prog = core.plan(data, p)
            return prog, core.write_nc(prog, p, name)
        self._run(job, self._made)

    def _made(self, res) -> None:
        self.prog, self.nc_text = res
        self.view.show_program(self.prog)
        lines = self.nc_text.count("\n")
        self.txt_nc.setPlainText(self.nc_text if lines < 60000 else
                                 "\n".join(self.nc_text.splitlines()[:60000]) + "\n… (còn nữa, xem file đã lưu)")
        st = self.prog.stats()
        ops = "; ".join(f"{op.name.lower()} — T{op.tool.no} Ø{op.tool.dia:g}" for op in self.prog.ops)
        self.lbl_stats.setText(
            f"<b>Chi tiết {self.prog.size[0]:.2f} × {self.prog.size[1]:.2f} mm</b> · {lines} dòng NC · "
            f"cắt {st['cut_m']:.1f} m · chạy nhanh {st['rapid_m']:.1f} m · "
            f"ước tính <b>{st['minutes']:.0f} phút</b><br>{ops}")
        old = self.txt_log.toPlainText()
        warn = "\n".join("• " + w for w in self.prog.warnings) or "Không có cảnh báo."
        self.txt_log.setPlainText((old.split("\n\n")[0] + "\n\n" if old.startswith("Lưu ý") else "") + warn)
        self.b_save.setEnabled(bool(self.prog.ops))

    def save_nc(self) -> None:
        if not self.nc_text or not self.data:
            return
        start = str(Path(self.data.path).with_name(core.nc_name(self.data.path)))
        f, _ = QFileDialog.getSaveFileName(self, "Lưu chương trình NC", start, "NC (*.NC *.nc);;Tất cả (*.*)")
        if not f:
            return
        self.write_to(f)
        core.save_params(self.params)
        QMessageBox.information(self, "Đã lưu", f"Đã lưu:\n{f}")

    def write_to(self, f) -> None:
        Path(f).write_text(self.nc_text, encoding="ascii", errors="replace", newline="\r\n")

    def closeEvent(self, e):
        try:
            self._ui_to_params()
            core.save_params(self.params)
        except OSError:
            pass
        super().closeEvent(e)


def main(argv=None) -> int:
    app = QApplication.instance() or QApplication(argv or sys.argv)
    w = MainWindow()
    w.show()
    args = [a for a in (argv or sys.argv)[1:] if a.lower().endswith(".dxf")]
    if args:
        w.load(args[0])
    return app.exec()
