"""Giao diện Wave Pallet Designer: 1 cửa sổ, đi theo 4 bước
① Nạp Gerber → ② Xác nhận linh kiện → ③ Tham số + Tạo thiết kế → ④ Xuất bản vẽ/DXF/G-code.
Tab phụ: Thư viện linh kiện, Cài đặt (bản vẽ, máy CNC, dao, vật liệu, post Fanuc)."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout,
                               QFrame, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QListWidget, QMainWindow,
                               QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QSpinBox, QSplitter,
                               QTabWidget, QVBoxLayout, QWidget)

from smtjig.db import Database
from smtjig.ui.common import error_box, info_box
from smtjig.ui.order_dialogs import BoardFilesDialog, ComponentDimsDialog, OrderDialog
from smtjig.ui.order_widgets import BoardView, ImageViewer, JigParamSketch, TaskRunner, hint
from smtjig.ui.style import apply_style, set_kind

from . import APP_NAME, __version__, core

# Tab cài đặt của SMT Jig Manager không dùng trong phần mềm thiết kế riêng
_HIDE_SETTING_TABS = ("Lịch làm việc", "Người dùng", "Dữ liệu", "Khách hàng", "Nhà cung cấp")


def _btn(text: str, kind: str = "", tip: str = "") -> QPushButton:
    b = QPushButton(text)
    if kind:
        set_kind(b, kind)
    if tip:
        b.setToolTip(tip)
    return b


def _open(path) -> None:
    from smtjig.documents.pdf import open_file
    if path and Path(str(path)).exists():
        open_file(path)


class DesignTab(QWidget, TaskRunner):
    """Bước 1–4 trên một trang."""

    PARAM_GROUPS = OrderDialog.PARAM_GROUPS
    # tham số riêng của pallet hàn sóng (rules.py "wave_pallet")
    WAVE_PARAMS = [
        ("rail_keepout", "Vùng kẹp ray không khoét", "Mép pallet tì lên ray băng tải (≥5).", 0, 30, 0.5),
        ("window_margin", "Cửa sổ hàn rộng quanh chân THT", "Thường 1.5–2.", 0, 10, 0.1),
        ("window_merge", "Gộp cửa sổ cách nhau dưới", "Các cửa sổ gần hơn mức này gộp làm một.", 0, 20, 0.5),
        ("window_ledge", "Gờ đỡ mép bảng mạch", "Phần mép PCB giữ lại không khoét.", 0, 10, 0.1),
        ("window_smd_wall", "Vách giữa cửa sổ hàn và hốc SMD", "Tối thiểu để thiếc không tràn vào hốc.", 0, 10, 0.1),
        ("window_chamfer", "Vát mặt dưới cửa sổ hàn", "Vát 45° giảm bóng thiếc.", 0, 10, 0.1),
        ("smd_tht_warn_dist", "Cảnh báo SMD gần chân THT dưới", "Khoảng cách báo động.", 0, 20, 0.5),
        ("clip_offset", "Tâm lỗ kẹp cách mép PCB", "", 0, 30, 0.5),
    ]

    def __init__(self, win: "MainWindow"):
        super().__init__()
        self.win = win
        self.db: Database = win.db
        self.p_spins: dict[str, QDoubleSpinBox] = {}
        h = QHBoxLayout(self)

        # ---------------- cột trái: các bước + tham số
        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 6, 0)

        g1 = QGroupBox("① Bảng mạch")
        f1 = QFormLayout(g1)
        self.e_code = QLineEdit()
        self.e_code.setToolTip("Mã bản vẽ: chi tiết đặt tên <mã>-01; tên file xuất theo mã này")
        self.e_name = QLineEdit()
        self.s_qty = QSpinBox()
        self.s_qty.setRange(1, 999)
        f1.addRow("Mã bản vẽ", self.e_code)
        f1.addRow("Tên bảng mạch", self.e_name)
        f1.addRow("Số pallet", self.s_qty)
        self.b_import = _btn("Nạp file Gerber / Excellon / PnP / BOM…", "primary")
        self.b_import.clicked.connect(self.import_clicked)
        f1.addRow(self.b_import)
        self.b_dims = _btn("② Xác nhận kích thước linh kiện…")
        self.b_dims.setToolTip("Nhập L/W/H thân linh kiện; phần mềm học vào thư viện cho lần sau")
        self.b_dims.clicked.connect(self.dims_clicked)
        f1.addRow(self.b_dims)
        self.l_board = QLabel("Chưa nạp bảng mạch")
        self.l_board.setWordWrap(True)
        self.l_board.setStyleSheet("color:#374151;")
        f1.addRow(self.l_board)
        lv.addWidget(g1)

        lv.addWidget(hint("③ Tham số đã điền sẵn theo pallet hàn sóng — <b>thường không cần sửa</b>. "
                          "Bấm vào ô: kích thước tương ứng <b style='color:#dc2626'>sáng đỏ</b> trên hình."))
        self.p_sketch = JigParamSketch()
        lv.addWidget(self.p_sketch)
        gp = QGroupBox("Tham số pallet (mm)")
        f = QFormLayout(gp)
        self.p_mat = QComboBox()
        for r in self.db.q("SELECT name FROM materials ORDER BY category, name"):
            self.p_mat.addItem(r["name"])
        f.addRow("Vật liệu", self.p_mat)
        groups = list(self.PARAM_GROUPS) + [("Cửa sổ hàn sóng", [
            (k, "•", n, t, lo, hi, st) for k, n, t, lo, hi, st in self.WAVE_PARAMS])]
        for title, rows in groups:
            sec = QLabel(title)
            sec.setStyleSheet("font-weight:700;color:#1e3a8a;border-bottom:1px solid #c7d2fe;padding-top:6px;")
            f.addRow(sec)
            for key, letter, name, helptxt, lo, hi, step in rows:
                s = QDoubleSpinBox()
                s.setRange(lo, hi)
                s.setDecimals(2)
                s.setSingleStep(step)
                if key == "thickness":
                    s.setSpecialValueText("Tự động")
                s.setProperty("pkey", key)
                s.installEventFilter(self)
                s.setToolTip(helptxt)
                self.p_spins[key] = s
                lb = QLabel(f"<b style='color:#2563eb'>{letter}</b>&nbsp; {name}"
                            + (f"<br><span style='color:#6b7280;font-size:11px'>{helptxt}</span>" if helptxt else ""))
                lb.setTextFormat(Qt.RichText)
                lb.setWordWrap(True)
                f.addRow(lb, s)
        self.p_handles = QCheckBox("Rãnh tay cầm 2 đầu pallet")
        self.p_engrave = QCheckBox("Khắc mã/tên lên pallet (font 1 nét, cao ≥4.5)")
        f.addRow(self.p_handles)
        f.addRow(self.p_engrave)
        lv.addWidget(gp)
        ga = QGroupBox("Tham số nâng cao (JSON, tùy chọn)")
        gal = QVBoxLayout(ga)
        self.p_json = QPlainTextEdit()
        self.p_json.setPlaceholderText('VD: {"clip_count": 6, "engrave_code": "IM19855"}')
        self.p_json.setFixedHeight(54)
        gal.addWidget(self.p_json)
        self.b_save_def = _btn("Lưu làm mặc định cho các dự án sau")
        self.b_save_def.clicked.connect(self.save_defaults)
        gal.addWidget(self.b_save_def)
        lv.addWidget(ga)
        bh = QHBoxLayout()
        b_def = _btn("Khôi phục mặc định")
        b_def.clicked.connect(lambda: self.fill_params(self.base_rules()))
        self.b_design = _btn("Tạo thiết kế", "primary")
        self.b_design.clicked.connect(self.make_design)
        bh.addWidget(b_def)
        bh.addWidget(self.b_design, 1)
        lv.addLayout(bh)
        self.b_export = _btn("④ Xuất bản vẽ PDF + DXF + G-code Fanuc…", "primary")
        self.b_export.clicked.connect(self.export_clicked)
        lv.addWidget(self.b_export)
        lv.addStretch(1)
        sc = QScrollArea()
        sc.setWidget(left)
        sc.setWidgetResizable(True)
        sc.setFrameShape(QFrame.NoFrame)
        sc.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        sc.setMinimumWidth(460)
        sc.setMaximumWidth(500)
        h.addWidget(sc)

        # ---------------- bên phải: hình bảng mạch / bản vẽ + ghi chú
        right = QSplitter(Qt.Vertical)
        self.views = QTabWidget()
        self.board_view = BoardView()
        self.d_view = ImageViewer(empty_text="Chưa có bản vẽ — nạp Gerber rồi bấm “Tạo thiết kế”")
        self.views.addTab(self.d_view, "Bản vẽ pallet")
        self.views.addTab(self.board_view, "Bảng mạch")
        right.addWidget(self.views)
        self.notes = QListWidget()
        self.notes.setWordWrap(True)
        right.addWidget(self.notes)
        right.setSizes([800, 150])
        h.addWidget(right, 1)
        self.fill_params(self.base_rules())

    # ------------------------------------------------------------- tham số
    def eventFilter(self, obj, ev) -> bool:  # noqa: N802 - Qt API
        if ev.type() == ev.Type.FocusIn and obj.property("pkey"):
            self.p_sketch.set_active(obj.property("pkey"))
        return super().eventFilter(obj, ev)

    def user_defaults(self) -> dict:
        try:
            return json.loads(self.db.get_setting("wave_default_params", "") or "{}")
        except json.JSONDecodeError:
            return {}

    def base_rules(self) -> dict:
        return core.rules(self.user_defaults())

    def fill_params(self, r: dict) -> None:
        mat = r.get("material") or ""
        i = self.p_mat.findText(mat)
        if i < 0 and mat:
            self.p_mat.addItem(mat)
            i = self.p_mat.findText(mat)
        self.p_mat.setCurrentIndex(max(0, i))
        for k, s in self.p_spins.items():
            v = r.get(k)
            s.setValue(float(v) if isinstance(v, (int, float)) else 0.0)
        self.p_handles.setChecked(bool(r.get("handles")))
        self.p_engrave.setChecked(bool(r.get("engrave", True)))

    def params(self) -> dict:
        """Chỉ tham số khác mặc định + JSON nâng cao."""
        base = self.base_rules()
        p: dict = {k: v for k, v in self.user_defaults().items()}
        if self.p_mat.currentText() and self.p_mat.currentText() != base.get("material"):
            p["material"] = self.p_mat.currentText()
        for k, s in self.p_spins.items():
            v, d = s.value(), base.get(k)
            if k == "thickness" and v == 0:
                continue
            if d is None or abs(float(d) - v) > 1e-9:
                p[k] = v
        if self.p_handles.isChecked() != bool(base.get("handles")):
            p["handles"] = self.p_handles.isChecked()
        if self.p_engrave.isChecked() != bool(base.get("engrave", True)):
            p["engrave"] = self.p_engrave.isChecked()
        txt = self.p_json.toPlainText().strip()
        if txt:
            try:
                extra = json.loads(txt)
            except json.JSONDecodeError as e:
                raise ValueError(f"Tham số nâng cao không đúng JSON: {e}") from e
            if not isinstance(extra, dict):
                raise ValueError("Tham số nâng cao phải là {\"khóa\": giá trị}")
            p.update(extra)
        return p

    def save_defaults(self) -> None:
        try:
            p = self.params()
        except Exception as e:  # noqa: BLE001
            error_box(self, "Tham số không hợp lệ", e)
            return
        self.db.set_setting("wave_default_params", json.dumps(p, ensure_ascii=False))
        info_box(self, "Đã lưu", "Các dự án mới sẽ dùng tham số này làm mặc định.")

    # ------------------------------------------------------------- trạng thái
    def _set_busy(self, busy: bool, label: str) -> None:
        for b in (self.b_import, self.b_dims, self.b_design, self.b_export):
            b.setEnabled(not busy)
        self.win.statusBar().showMessage(label if busy else core.summary(self.win.project))
        if busy:
            QApplication.setOverrideCursor(Qt.WaitCursor)
        else:
            QApplication.restoreOverrideCursor()

    def sync_from_project(self) -> None:
        pr = self.win.project
        self.e_code.setText(pr.code)
        self.e_name.setText(pr.name)
        self.s_qty.setValue(pr.quantity)
        self.fill_params(core.rules({**self.user_defaults(), **pr.params}))
        known = set(self.p_spins) | {"material", "handles", "engrave"}
        extra = {k: v for k, v in pr.params.items() if k not in known}
        self.p_json.setPlainText(json.dumps(extra, ensure_ascii=False) if extra else "")
        self.refresh()

    def sync_to_project(self) -> None:
        pr = self.win.project
        pr.code = core.safe_code(self.e_code.text())
        pr.name = self.e_name.text().strip()
        pr.quantity = self.s_qty.value()
        pr.params = self.params()

    def refresh(self) -> None:
        pr = self.win.project
        self.l_board.setText(core.summary(pr))
        need: set[str] = set()
        if pr.board is not None:
            from smtjig.workflow import components_to_confirm
            need = {c.ref for c in components_to_confirm(pr.board)}
            self.board_view.set_board(pr.board, need)
            self.b_dims.setText(f"② Xác nhận kích thước linh kiện… ({len(need)} cần xác nhận)" if need
                                else "② Xác nhận kích thước linh kiện… (đủ)")
        self.notes.clear()
        if pr.design is not None:
            for n in pr.design.notes:
                self.notes.addItem(n)
        self.win.statusBar().showMessage(core.summary(pr))
        self.win.update_title()

    # ------------------------------------------------------------- hành động
    def import_clicked(self) -> None:
        dlg = BoardFilesDialog(self, thickness=self.win.project.thickness_pcb, title="Nạp file bảng mạch")
        if not dlg.exec():
            return
        self.start_import(dlg.paths(), dlg.thickness())

    def start_import(self, paths: list[str], thickness: float = 1.6) -> None:
        self.sync_to_project()
        pr = self.win.project

        def job(d):
            return core.import_board(d, pr, paths, thickness)

        def done(need):
            self.sync_from_project()
            self.views.setCurrentWidget(self.board_view)
            self.win.dirty = True
            if need:
                self.dims_clicked()

        self.run_task("Đang phân tích file bảng mạch...", job, done)

    def dims_clicked(self) -> None:
        pr = self.win.project
        if pr.board is None:
            error_box(self, "Chưa có bảng mạch", "Hãy nạp file Gerber trước.")
            return
        dlg = ComponentDimsDialog(self.db, None, pr.board, parent=self)
        if dlg.exec():
            pr.design = None
            self.win.dirty = True
        self.refresh()

    def make_design(self, then=None) -> None:
        try:
            self.sync_to_project()
        except Exception as e:  # noqa: BLE001
            error_box(self, "Tham số không hợp lệ", e)
            return
        pr = self.win.project
        if pr.board is None:
            error_box(self, "Chưa có bảng mạch", "Hãy nạp file Gerber trước.")
            return
        tmp = core.data_dir() / "preview"

        def job(d):
            core.make_design(d, pr)
            return core.render_preview(d, pr, tmp)

        def done(res):
            self.win.dirty = True
            self.d_view.set_image(res[1])
            self.views.setCurrentWidget(self.d_view)
            self.refresh()
            if then:
                then()

        self.run_task("Đang tạo thiết kế pallet và bản vẽ...", job, done)

    def export_clicked(self) -> None:
        pr = self.win.project
        if pr.board is None:
            error_box(self, "Chưa có bảng mạch", "Hãy nạp file Gerber trước.")
            return
        start = self.db.get_setting("wave_last_export_dir", "") or str(Path.home())
        d = QFileDialog.getExistingDirectory(self, "Chọn thư mục lưu kết quả", start)
        if not d:
            return
        self.db.set_setting("wave_last_export_dir", d)
        self.export_to(Path(d) / core.safe_code(self.e_code.text()))

    def export_to(self, out: Path) -> None:
        def go():
            pr = self.win.project
            self.run_task("Đang xuất bản vẽ, DXF và G-code...", lambda d: core.export_all(d, pr, out),
                          self._export_done)
        self.make_design(then=go)

    def _export_done(self, r: dict) -> None:
        self.win.project.path = r["project"]
        self.win.dirty = False
        self.win.update_title()
        self.last_export = r
        txt = (f"Đã lưu vào: {r['out_dir']}\n\n• Bản vẽ: {Path(r['pdf']).name}\n"
               f"• DXF: {len(r['dxf'])} file\n• G-code Fanuc: {len(r['nc'])} chương trình "
               f"(~{r['cnc_minutes']:g} phút/pallet)\n• Dự án: {Path(r['project']).name}")
        if r["warnings"]:
            txt += "\n\nLưu ý:\n" + "\n".join("- " + w for w in r["warnings"][:15])
        if QApplication.platformName() != "offscreen":
            box = QMessageBox(QMessageBox.Information, "Xuất xong", txt, parent=self)
            ob = box.addButton("Mở thư mục", QMessageBox.AcceptRole)
            box.addButton("Đóng", QMessageBox.RejectRole)
            box.exec()
            if box.clickedButton() is ob:
                _open(r["out_dir"])


class MainWindow(QMainWindow):
    def __init__(self, db: Database):
        super().__init__()
        self.db = db
        self.project = core.Project()
        self.dirty = False
        self.resize(1500, 920)
        tabs = QTabWidget()
        self.design_tab = DesignTab(self)
        tabs.addTab(self.design_tab, "Thiết kế pallet hàn sóng")
        from smtjig.ui.page_library import LibraryPage
        tabs.addTab(LibraryPage(db), "Thư viện linh kiện")
        from smtjig.ui.page_settings import SettingsPage
        sp = SettingsPage(db)
        for i in reversed(range(sp.tabs.count())):
            if sp.tabs.tabText(i).startswith(_HIDE_SETTING_TABS):
                sp.tabs.removeTab(i)
        tabs.addTab(sp, "Cài đặt")
        self.tabs = tabs
        self.setCentralWidget(tabs)
        m = self.menuBar().addMenu("&Tệp")
        m.addAction("Dự án mới", self.new_project, "Ctrl+N")
        m.addAction("Mở dự án…", self.open_project, "Ctrl+O")
        m.addAction("Lưu dự án", self.save_project, "Ctrl+S")
        m.addAction("Lưu dự án thành…", lambda: self.save_project(ask=True))
        m.addSeparator()
        m.addAction("Mở bộ Gerber mẫu", self.open_sample)
        m.addSeparator()
        m.addAction("Thoát", self.close)
        hm = self.menuBar().addMenu("Trợ &giúp")
        hm.addAction("Giới thiệu", lambda: info_box(
            self, APP_NAME, f"{APP_NAME} {__version__}\nThiết kế pallet hàn sóng từ Gerber: hốc tránh SMD mặt "
                            f"dưới, cửa sổ hàn chân THT, bản vẽ PDF/DXF, G-code Fanuc.\n"
                            f"Dữ liệu: {core.data_dir()}"))
        self.design_tab.sync_from_project()

    def update_title(self) -> None:
        name = self.project.path.name if self.project.path else (self.project.code or "Dự án mới")
        self.setWindowTitle(f"{name}{' *' if self.dirty else ''} — {APP_NAME} {__version__}")

    def _confirm_discard(self) -> bool:
        if not self.dirty or QApplication.platformName() == "offscreen":
            return True
        r = QMessageBox.question(self, APP_NAME, "Dự án hiện tại chưa lưu. Bỏ thay đổi?")
        return r == QMessageBox.Yes

    def new_project(self) -> None:
        if not self._confirm_discard():
            return
        self.project = core.Project()
        self.dirty = False
        self.design_tab.d_view.set_image(None)
        self.design_tab.sync_from_project()

    def open_project(self, path: Optional[str] = None) -> None:
        if not path:
            if not self._confirm_discard():
                return
            path, _ = QFileDialog.getOpenFileName(self, "Mở dự án", "", f"Dự án pallet (*{core.PROJECT_EXT})")
            if not path:
                return
        try:
            self.project = core.Project.load(path)
        except Exception as e:  # noqa: BLE001
            error_box(self, "Không mở được dự án", e)
            return
        self.dirty = False
        self.design_tab.d_view.set_image(None)
        self.design_tab.sync_from_project()
        if self.project.design is not None:
            self.design_tab.make_design()

    def save_project(self, ask: bool = False, path: Optional[str] = None) -> None:
        try:
            self.design_tab.sync_to_project()
        except Exception as e:  # noqa: BLE001
            error_box(self, "Tham số không hợp lệ", e)
            return
        if path is None:
            path = str(self.project.path) if self.project.path and not ask else ""
        if not path:
            path, _ = QFileDialog.getSaveFileName(self, "Lưu dự án", f"{self.project.code}{core.PROJECT_EXT}",
                                                  f"Dự án pallet (*{core.PROJECT_EXT})")
            if not path:
                return
        self.project.save(path)
        self.dirty = False
        self.update_title()

    def open_sample(self) -> None:
        from smtjig.demo import sample_zip
        self.design_tab.start_import([str(sample_zip())], 1.6)

    def closeEvent(self, ev) -> None:  # noqa: N802 - Qt API
        if self._confirm_discard():
            ev.accept()
        else:
            ev.ignore()


def main() -> int:
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName("WavePalletDesigner")
    apply_style(app)
    try:
        db = core.open_db()
    except Exception as e:  # noqa: BLE001
        error_box(None, "Không mở được dữ liệu", e)
        return 1
    w = MainWindow(db)
    w.show()
    args = [a for a in sys.argv[1:] if a.lower().endswith(core.PROJECT_EXT)]
    if args:
        w.open_project(args[0])
    return app.exec()
