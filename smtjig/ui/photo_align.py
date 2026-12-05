"""Hộp thoại căn ảnh chụp bảng mạch với Gerber và đo chiều cao linh kiện trên ảnh."""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from PySide6.QtCore import QPointF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QImageReader, QPainter, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QGraphicsScene, QGraphicsView, QGroupBox, QHBoxLayout, QHeaderView,
                               QLabel, QPushButton, QSplitter, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)

from ..gerber.photo_align import (Camera, PhotoAlignment, apply_h, component_box, homography,
                                  reference_points, visible_side)
from ..models import BoardData

C_OUT = QColor(0, 200, 255)
C_PAD = QColor(255, 220, 0)
C_OK = QColor(40, 200, 80)
C_WARN = QColor(255, 150, 0)
C_BAD = QColor(240, 40, 40)
C_SEL = QColor(255, 0, 255)
C_PT = QColor(255, 40, 40)


class PhotoView(QGraphicsView):
    """Xem ảnh: lăn chuột để phóng to, kéo chuột phải/giữa để di chuyển, bấm trái để chấm điểm."""
    clicked = Signal(float, float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setScene(QGraphicsScene(self))
        self.setRenderHint(QPainter.Antialiasing)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.setDragMode(QGraphicsView.NoDrag)
        self.setBackgroundBrush(QColor(40, 40, 40))
        self._pan: Optional[QPointF] = None
        self.pick_mode = False

    def wheelEvent(self, e) -> None:  # noqa: N802
        f = 1.25 if e.angleDelta().y() > 0 else 0.8
        self.scale(f, f)

    def mousePressEvent(self, e) -> None:  # noqa: N802
        if e.button() in (Qt.RightButton, Qt.MiddleButton):
            self._pan = e.position()
            self.setCursor(Qt.ClosedHandCursor)
            return
        if e.button() == Qt.LeftButton:
            p = self.mapToScene(e.position().toPoint())
            self.clicked.emit(p.x(), p.y())
            return
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e) -> None:  # noqa: N802
        if self._pan is not None:
            d = e.position() - self._pan
            self._pan = e.position()
            self.horizontalScrollBar().setValue(int(self.horizontalScrollBar().value() - d.x()))
            self.verticalScrollBar().setValue(int(self.verticalScrollBar().value() - d.y()))
            return
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e) -> None:  # noqa: N802
        if self._pan is not None:
            self._pan = None
            self.setCursor(Qt.CrossCursor if self.pick_mode else Qt.ArrowCursor)
            return
        super().mouseReleaseEvent(e)

    def fit(self) -> None:
        r = self.scene().itemsBoundingRect()
        if not r.isEmpty():
            self.fitInView(r, Qt.KeepAspectRatio)


def _ro(text: str) -> QTableWidgetItem:
    it = QTableWidgetItem(text)
    it.setFlags(it.flags() & ~Qt.ItemIsEditable)
    return it


class PhotoAlignDialog(QDialog):
    """B1: chấm >= 4 điểm (góc bảng, lỗ định vị) trên ảnh. B2: xem khối linh kiện chồng lên ảnh,
    chấm đỉnh linh kiện để đo chiều cao."""

    def __init__(self, parent, board: BoardData, photos: list[str]):
        super().__init__(parent)
        self.setWindowTitle("Căn ảnh bảng mạch với Gerber — kiểm tra chiều cao linh kiện")
        self.resize(1400, 860)
        self.board = board
        self.photos = [str(p) for p in photos]
        self.refs = reference_points(board)
        self.al = PhotoAlignment()
        self.cam: Optional[Camera] = None
        self.H = None
        self.side = "top"
        self.mode = ""                         # "ref" | "top" | ""
        self.overlay = []
        self.pix_item = None

        root = QVBoxLayout(self)
        top = QHBoxLayout()
        top.addWidget(QLabel("Ảnh:"))
        self.cb_photo = QComboBox()
        for p in self.photos:
            self.cb_photo.addItem(Path(p).name, p)
        top.addWidget(self.cb_photo, 1)
        b_fit = QPushButton("Vừa khung")
        top.addWidget(b_fit)
        root.addLayout(top)

        split = QSplitter(Qt.Horizontal)
        self.view = PhotoView()
        split.addWidget(self.view)
        side = QWidget()
        sv = QVBoxLayout(side)

        g1 = QGroupBox("Bước 1 — Căn chỉnh (chấm ít nhất 4 điểm)")
        g1v = QVBoxLayout(g1)
        g1v.addWidget(QLabel("Chọn điểm trên Gerber, bấm <b>Chấm trên ảnh</b> rồi bấm vào đúng vị trí đó "
                             "trên ảnh. Nên dùng 4 góc bảng + lỗ định vị. Lăn chuột: phóng to; "
                             "kéo chuột phải: di chuyển.<br><i>Muốn đo chiều cao: chụp nghiêng 30–60°, "
                             "thấy rõ 4 góc bảng.</i>"))
        g1v.itemAt(0).widget().setWordWrap(True)
        r1 = QHBoxLayout()
        self.cb_ref = QComboBox()
        for name, (x, y) in self.refs:
            self.cb_ref.addItem(f"{name}  [{x:.2f}; {y:.2f}]")
        r1.addWidget(self.cb_ref, 1)
        self.b_pick = QPushButton("Chấm trên ảnh")
        r1.addWidget(self.b_pick)
        g1v.addLayout(r1)
        self.t_pts = QTableWidget(0, 3)
        self.t_pts.setHorizontalHeaderLabels(["Điểm", "Gerber (mm)", "Ảnh (px)"])
        self.t_pts.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.t_pts.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.t_pts.setMaximumHeight(170)
        g1v.addWidget(self.t_pts)
        r2 = QHBoxLayout()
        self.b_del = QPushButton("Xóa điểm chọn")
        self.b_clear = QPushButton("Xóa hết")
        r2.addWidget(self.b_del)
        r2.addWidget(self.b_clear)
        r2.addStretch(1)
        g1v.addLayout(r2)
        self.lb_status = QLabel("")
        self.lb_status.setWordWrap(True)
        g1v.addWidget(self.lb_status)
        sv.addWidget(g1)

        g0 = QGroupBox("Hiển thị chồng lên ảnh")
        g0h = QHBoxLayout(g0)
        self.ck_out = QCheckBox("Viền")
        self.ck_pad = QCheckBox("Pad")
        self.ck_box = QCheckBox("Khối linh kiện (theo chiều cao)")
        for c in (self.ck_out, self.ck_pad, self.ck_box):
            c.setChecked(True)
            g0h.addWidget(c)
        sv.addWidget(g0)

        g2 = QGroupBox("Bước 2 — Đo chiều cao linh kiện")
        g2v = QVBoxLayout(g2)
        lb = QLabel("Chọn linh kiện, bấm <b>Chấm đỉnh</b> rồi bấm vào <b>tâm mặt trên</b> linh kiện trên ảnh. "
                    "<span style='color:#16a34a'>Xanh</span>: khớp, "
                    "<span style='color:#ea580c'>cam</span>: chiều cao ước lượng / chưa rõ, "
                    "<span style='color:#dc2626'>đỏ</span>: đo lệch so với dữ liệu.")
        lb.setWordWrap(True)
        g2v.addWidget(lb)
        self.t_comp = QTableWidget(0, 5)
        self.t_comp.setHorizontalHeaderLabels(["Ref", "Gói", "H dữ liệu", "H đo ảnh", "Lệch"])
        self.t_comp.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.t_comp.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.t_comp.setSelectionMode(QAbstractItemView.SingleSelection)
        g2v.addWidget(self.t_comp, 1)
        r3 = QHBoxLayout()
        self.b_top = QPushButton("Chấm đỉnh linh kiện chọn")
        self.b_unmeasure = QPushButton("Bỏ số đo")
        r3.addWidget(self.b_top)
        r3.addWidget(self.b_unmeasure)
        r3.addStretch(1)
        g2v.addLayout(r3)
        sv.addWidget(g2, 1)
        split.addWidget(side)
        split.setSizes([950, 450])
        root.addWidget(split, 1)

        bb = QDialogButtonBox()
        self.b_save = bb.addButton("Lưu chiều cao đo vào đơn", QDialogButtonBox.AcceptRole)
        bb.addButton("Đóng", QDialogButtonBox.RejectRole)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        root.addWidget(bb)

        self.cb_photo.currentIndexChanged.connect(self.load_photo)
        b_fit.clicked.connect(self.view.fit)
        self.b_pick.clicked.connect(lambda: self.set_mode("ref"))
        self.b_top.clicked.connect(lambda: self.set_mode("top"))
        self.b_del.clicked.connect(self.delete_point)
        self.b_clear.clicked.connect(self.clear_points)
        self.b_unmeasure.clicked.connect(self.unmeasure)
        self.view.clicked.connect(self.on_click)
        self.t_comp.itemSelectionChanged.connect(self.redraw)
        for c in (self.ck_out, self.ck_pad, self.ck_box):
            c.toggled.connect(self.redraw)
        if self.photos:
            self.load_photo()

    # ------------------------------------------------------------ dữ liệu
    def load_photo(self) -> None:
        if self.al.photo and self.al.board_pts:
            self._save_alignment()
        path = self.cb_photo.currentData()
        if not path:
            return
        sc = self.view.scene()
        sc.clear()
        self.overlay = []
        pm = QPixmap(path)
        if pm.isNull():
            r = QImageReader(path)
            self.lb_status.setText(f"Không mở được ảnh: {r.errorString()}")
            return
        self.pix_item = sc.addPixmap(pm)
        sc.setSceneRect(pm.rect().adjusted(-200, -200, 200, 200))
        self.al = PhotoAlignment.load(path) or PhotoAlignment(photo=path)
        self.al.photo = path
        self.al.image_size = (pm.width(), pm.height())
        self.view.fit()
        self.recompute()

    def _save_alignment(self) -> None:
        try:
            self.al.save()
        except OSError:
            pass

    def recompute(self) -> None:
        self.H = None
        self.cam = None
        msg = ""
        n = len(self.al.board_pts)
        try:
            if n >= 2:
                self.H = homography(self.al.board_pts, self.al.photo_pts)
        except Exception as e:  # noqa: BLE001
            msg = f"<span style='color:#dc2626'>Không căn được: {e}</span><br>"
            self.H = None
        if self.H is not None:
            bw, bh = self.board.width, self.board.height
            self.side = visible_side(self.H, (bw / 2, bh / 2))
            self.cam = self.al.camera() if n >= 4 else None
        if n < 4:
            msg += f"Đã chấm {n}/4 điểm tối thiểu."
        else:
            rms = self.al.rms_px()
            col = "#16a34a" if rms < 3 else "#ea580c" if rms < 8 else "#dc2626"
            msg += (f"{n} điểm — sai số căn chỉnh <b style='color:{col}'>{rms:.1f} px</b>. "
                    f"Ảnh chụp mặt <b>{'trên' if self.side == 'top' else 'dưới'}</b>. ")
            if self.cam is not None:
                msg += (f"Góc nghiêng ≈ {self.cam.tilt_deg:.0f}°, tiêu cự ≈ {self.cam.focal_px:.0f} px — "
                        f"<b style='color:#16a34a'>đo được chiều cao</b>.")
            else:
                msg += ("<b style='color:#ea580c'>Ảnh gần như chụp thẳng góc — chỉ đối chiếu 2D, "
                        "không đo được chiều cao</b> (chụp nghiêng 30–60° để đo).")
        self.lb_status.setText(msg)
        self.b_top.setEnabled(self.cam is not None)
        self.fill_points()
        self.fill_comps()
        self.redraw()

    def fill_points(self) -> None:
        t = self.t_pts
        t.setRowCount(0)
        for i, (bp, pp) in enumerate(zip(self.al.board_pts, self.al.photo_pts)):
            t.insertRow(i)
            lab = self.al.labels[i] if i < len(self.al.labels) else f"Điểm {i + 1}"
            t.setItem(i, 0, _ro(lab))
            t.setItem(i, 1, _ro(f"{bp[0]:.2f}; {bp[1]:.2f}"))
            t.setItem(i, 2, _ro(f"{pp[0]:.0f}; {pp[1]:.0f}"))

    def comps(self):
        return [c for c in self.board.components if c.side == self.side]

    def fill_comps(self) -> None:
        sel = self.selected_ref()
        t = self.t_comp
        t.blockSignals(True)
        t.setRowCount(0)
        rows = sorted(self.comps(), key=lambda c: (c.ref not in self.al.measured, -(c.height or 0)))
        for i, c in enumerate(rows):
            t.insertRow(i)
            hm = self.al.measured.get(c.ref)
            t.setItem(i, 0, _ro(c.ref))
            t.setItem(i, 1, _ro(c.package))
            t.setItem(i, 2, _ro("?" if c.height is None else f"{c.height:.2f}"))
            t.setItem(i, 3, _ro("" if hm is None else f"{hm:.2f}"))
            d = None if hm is None or c.height is None else hm - c.height
            it = _ro("" if d is None else f"{d:+.2f}")
            if d is not None:
                it.setForeground(QBrush(C_OK if abs(d) <= max(0.5, 0.2 * c.height) else C_BAD))
            t.setItem(i, 4, it)
            if c.ref == sel:
                t.selectRow(i)
        t.blockSignals(False)

    def selected_ref(self) -> Optional[str]:
        r = self.t_comp.currentRow()
        if r < 0 or not self.t_comp.selectedItems():
            return None
        it = self.t_comp.item(r, 0)
        return it.text() if it else None

    # ------------------------------------------------------------ thao tác
    def set_mode(self, mode: str) -> None:
        if mode == "top" and not self.selected_ref():
            self.lb_status.setText("Hãy chọn một linh kiện trong bảng trước.")
            return
        self.mode = mode
        self.view.pick_mode = bool(mode)
        self.view.setCursor(Qt.CrossCursor)
        if mode == "ref":
            self.lb_status.setText(f"Bấm vào <b>{self.refs[self.cb_ref.currentIndex()][0]}</b> trên ảnh...")
        else:
            self.lb_status.setText(f"Bấm vào tâm mặt trên của <b>{self.selected_ref()}</b> trên ảnh...")

    def on_click(self, x: float, y: float) -> None:
        mode, self.mode = self.mode, ""
        self.view.pick_mode = False
        self.view.setCursor(Qt.ArrowCursor)
        if mode == "ref" and self.refs:
            i = self.cb_ref.currentIndex()
            name, bp = self.refs[i]
            if name in self.al.labels:                        # chấm lại điểm đã có
                k = self.al.labels.index(name)
                self.al.photo_pts[k] = (x, y)
            else:
                self.al.labels.append(name)
                self.al.board_pts.append(bp)
                self.al.photo_pts.append((x, y))
            if i + 1 < self.cb_ref.count():
                self.cb_ref.setCurrentIndex(i + 1)
            self._save_alignment()
            self.recompute()
        elif mode == "top" and self.cam is not None:
            ref = self.selected_ref()
            c = next((c for c in self.board.components if c.ref == ref), None)
            if c is None:
                return
            h, sens = self.cam.height_at(c.x, c.y, x, y)
            if not (h == h) or h <= 0 or h > 200:
                self.lb_status.setText(f"Điểm chấm không hợp lý cho {ref} (h = {h:.2f} mm) — chấm lại "
                                       "đúng tâm mặt trên linh kiện.")
                return
            self.al.measured[ref] = round(h, 2)
            self._save_alignment()
            self.fill_comps()
            self.redraw()
            self.lb_status.setText(f"{ref}: chiều cao đo được <b>{h:.2f} mm</b> "
                                   f"(sai số ≈ ±{sens:.2f} mm cho mỗi pixel chấm lệch).")

    def delete_point(self) -> None:
        r = self.t_pts.currentRow()
        if 0 <= r < len(self.al.board_pts):
            for lst in (self.al.board_pts, self.al.photo_pts, self.al.labels):
                if r < len(lst):
                    del lst[r]
            self._save_alignment()
            self.recompute()

    def clear_points(self) -> None:
        self.al.board_pts.clear()
        self.al.photo_pts.clear()
        self.al.labels.clear()
        self._save_alignment()
        self.recompute()

    def unmeasure(self) -> None:
        ref = self.selected_ref()
        if ref and ref in self.al.measured:
            del self.al.measured[ref]
            self._save_alignment()
            self.fill_comps()
            self.redraw()

    def heights(self) -> dict[str, float]:
        return dict(self.al.measured)

    def accept(self) -> None:
        self._save_alignment()
        super().accept()

    def reject(self) -> None:
        self._save_alignment()
        super().reject()

    # ------------------------------------------------------------ vẽ chồng
    def _poly(self, pts, color: QColor, width: float = 2.0, fill: Optional[QColor] = None):
        pen = QPen(color, width)
        pen.setCosmetic(True)
        it = self.view.scene().addPolygon(QPolygonF([QPointF(*p) for p in pts]), pen,
                                          QBrush(fill) if fill else QBrush(Qt.NoBrush))
        self.overlay.append(it)

    def _line(self, a, b, color: QColor, width: float = 2.0) -> None:
        pen = QPen(color, width)
        pen.setCosmetic(True)
        self.overlay.append(self.view.scene().addLine(a[0], a[1], b[0], b[1], pen))

    def redraw(self) -> None:
        sc = self.view.scene()
        for it in self.overlay:
            sc.removeItem(it)
        self.overlay = []
        if self.pix_item is None:
            return
        # điểm đã chấm
        r = max(4.0, max(self.al.image_size or (1000, 1000)) / 300)
        pen = QPen(C_PT, 2)
        pen.setCosmetic(True)
        for i, (u, v) in enumerate(self.al.photo_pts):
            self.overlay.append(sc.addEllipse(u - r, v - r, 2 * r, 2 * r, pen))
            t = sc.addSimpleText(str(i + 1))
            t.setBrush(QBrush(C_PT))
            t.setPos(u + r, v + r)
            t.setScale(r / 4)
            self.overlay.append(t)
        H = self.H
        if H is None:
            return
        if self.ck_out.isChecked() and self.board.outline:
            self._poly(apply_h(H, self.board.outline), C_OUT, 2)
        if self.ck_pad.isChecked():
            for p in self.board.pads:
                if p.side != self.side:
                    continue
                q = [(p.x - p.w / 2, p.y - p.h / 2), (p.x + p.w / 2, p.y - p.h / 2),
                     (p.x + p.w / 2, p.y + p.h / 2), (p.x - p.w / 2, p.y + p.h / 2)]
                self._poly(apply_h(H, q), C_PAD, 1)
        if not self.ck_box.isChecked():
            return
        sel = self.selected_ref()
        for c in self.comps():
            hm = self.al.measured.get(c.ref)
            if hm is not None and c.height is not None and abs(hm - c.height) > max(0.5, 0.2 * c.height):
                col = C_BAD
            elif c.dims_source in ("unknown", "estimated", "") or c.height is None:
                col = C_WARN
            else:
                col = C_OK
            wd = 3.0 if c.ref == sel else 1.5
            if c.ref == sel:
                col = C_SEL
            if self.cam is None or c.height is None:
                self._poly(apply_h(H, c.footprint_polygon()), col, wd)
                continue
            pts = self.cam.project(component_box(c))
            base, cap = pts[:4], pts[4:]
            self._poly(base, col, wd)
            self._poly(cap, col, wd, QColor(col.red(), col.green(), col.blue(), 50))
            for a, b in zip(base, cap):
                self._line(a, b, col, wd)
            if c.ref == sel and hm is not None:     # khối theo chiều cao đo được (nét đứt)
                cap2 = self.cam.project(component_box(c, hm))[4:]
                pen = QPen(QColor(255, 255, 255), 2, Qt.DashLine)
                pen.setCosmetic(True)
                self.overlay.append(sc.addPolygon(QPolygonF([QPointF(*p) for p in cap2]), pen))
