"""Test căn ảnh bảng mạch với Gerber và đo chiều cao linh kiện trên ảnh."""
from __future__ import annotations

import math
import os

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from smtjig.gerber.photo_align import (PhotoAlignment, apply_h, camera_from_h, homography,  # noqa: E402
                                       reference_points, visible_side)
from smtjig.models import BoardData, Component, Hole  # noqa: E402

IMG = (4000, 3000)


def _camera(tilt_deg: float, f: float = 3000.0, bottom: bool = False) -> np.ndarray:
    """Máy ảnh giả lập nhìn vào tâm bảng 100x80 mm từ khoảng cách 250 mm."""
    a = math.radians(tilt_deg)
    Rt = np.array([[1, 0, 0], [0, math.cos(a), -math.sin(a)], [0, math.sin(a), math.cos(a)]])
    R = np.diag([1, -1, -1]) @ Rt
    C = np.array([50, 40, 0]) + Rt.T @ np.array([0, 0, 250])
    t = -R @ C
    K = np.array([[f, 0, IMG[0] / 2], [0, f, IMG[1] / 2], [0, 0, 1]])
    P = K @ np.c_[R, t]
    if bottom:          # lật bảng 180° quanh trục X (qua tâm) rồi chụp: thấy mặt dưới
        P = P @ np.array([[1, 0, 0, 0], [0, -1, 0, 80], [0, 0, -1, 0], [0, 0, 0, 1.0]])
    return P


def _proj(P, x, y, z=0.0):
    v = P @ np.array([x, y, z, 1.0])
    return float(v[0] / v[2]), float(v[1] / v[2])


def _board() -> BoardData:
    return BoardData(name="T", outline=[(0, 0), (100, 0), (100, 80), (0, 80)],
                     holes=[Hole(5, 5, 3.2, False), Hole(95, 75, 3.2, False)],
                     components=[Component("C1", "CAP_D8", x=60, y=30, length=8, width=8, height=10.0,
                                           dims_source="library"),
                                 Component("R1", "R0603", x=20, y=60, length=1.6, width=0.8, height=0.5,
                                           dims_source="library")])


def test_homography_exact():
    src = [(0, 0), (10, 0), (10, 5), (0, 5), (3, 2)]
    H0 = np.array([[2.0, 0.3, 100], [-0.1, -1.8, 900], [1e-4, 2e-4, 1]])
    dst = apply_h(H0, src)
    H = homography(src, dst)
    assert np.allclose(apply_h(H, [(7, 1)]), apply_h(H0, [(7, 1)]), atol=1e-6)
    # 2 điểm: đồng dạng; 3 điểm: affine
    assert np.allclose(apply_h(homography(src[:2], dst[:2]), src[:2]), dst[:2], atol=1e-6)
    with pytest.raises(ValueError):
        homography([(0, 0), (1, 1), (2, 2)], [(0, 0), (1, 1), (2, 2)])


@pytest.mark.parametrize("tilt", [25, 45, 60])
def test_measure_height_from_tilted_photo(tilt):
    P = _camera(tilt)
    b = _board()
    al = PhotoAlignment(image_size=IMG)
    for name, (x, y) in reference_points(b):
        al.labels.append(name)
        al.board_pts.append((x, y))
        al.photo_pts.append(_proj(P, x, y))
    assert al.ready() and al.rms_px() < 1e-6
    cam = al.camera()
    assert cam is not None and abs(cam.focal_px - 3000) < 1 and abs(cam.tilt_deg - tilt) < 0.5
    u, v = _proj(P, 60, 30, 12.5)                # đỉnh thật cao 12.5 mm
    h, sens = cam.height_at(60, 30, u, v)
    assert abs(h - 12.5) < 1e-3 and 0 < sens < 1
    assert visible_side(al.H(), (50, 40)) == "top"


def test_straight_photo_cannot_measure():
    P = _camera(0)
    b = _board()
    pts = [p for _, p in reference_points(b)]
    H = homography(pts, [_proj(P, x, y) for x, y in pts])
    assert camera_from_h(H, IMG) is None


def test_bottom_side_photo():
    P = _camera(40, bottom=True)
    pts = [(0, 0), (100, 0), (100, 80), (0, 80)]
    H = homography(pts, [_proj(P, x, y) for x, y in pts])
    assert visible_side(H, (50, 40)) == "bottom"
    cam = camera_from_h(H, IMG)
    u, v = _proj(P, 30, 30, -4.0)                # linh kiện mặt dưới cao 4 mm (hướng về máy ảnh)
    assert abs(cam.height_at(30, 30, u, v)[0] - 4.0) < 1e-3


def test_alignment_save_load(tmp_path):
    photo = tmp_path / "a.jpg"
    photo.write_bytes(b"x")
    al = PhotoAlignment(photo=str(photo), image_size=(10, 20), board_pts=[(1, 2)], photo_pts=[(3, 4)],
                        labels=["A"], measured={"C1": 9.5})
    al.save()
    al2 = PhotoAlignment.load(photo)
    assert al2.board_pts == [(1, 2)] and al2.measured == {"C1": 9.5} and al2.image_size == (10, 20)


def test_dialog_and_apply_heights(db, tmp_path):
    from PySide6.QtGui import QColor, QImage
    from PySide6.QtWidgets import QApplication

    from smtjig import orders as O, workflow as W
    from smtjig.ui.photo_align import PhotoAlignDialog

    QApplication.instance() or QApplication([])
    img = QImage(IMG[0], IMG[1], QImage.Format_RGB32)
    img.fill(QColor(30, 90, 40))
    photo = tmp_path / "board.png"
    img.save(str(photo))

    oid = O.create_order(db, "Khách ảnh", "wave_pallet", 1)
    board = _board()
    W.save_board(db, oid, board)
    P = _camera(45)

    dlg = PhotoAlignDialog(None, board, [str(photo)])
    for i, (_name, (x, y)) in enumerate(dlg.refs):
        dlg.cb_ref.setCurrentIndex(i)
        dlg.set_mode("ref")
        dlg.on_click(*_proj(P, x, y))
    assert dlg.cam is not None and dlg.side == "top"
    assert "đo được chiều cao" in dlg.lb_status.text()
    row = next(r for r in range(dlg.t_comp.rowCount()) if dlg.t_comp.item(r, 0).text() == "C1")
    dlg.t_comp.selectRow(row)
    dlg.set_mode("top")
    dlg.on_click(*_proj(P, 60, 30, 13.0))       # thực tế cao 13 mm, dữ liệu ghi 10 mm
    assert abs(dlg.heights()["C1"] - 13.0) < 0.05
    dlg.accept()

    # căn chỉnh được lưu cạnh ảnh, mở lại vẫn còn
    assert PhotoAlignment.load(photo).measured["C1"] == pytest.approx(13.0, abs=0.05)
    done = W.apply_photo_heights(db, oid, dlg.heights())
    assert done == ["C1"]
    c1 = next(c for c in W.load_board(db, oid).components if c.ref == "C1")
    assert c1.height == pytest.approx(13.0, abs=0.05) and c1.dims_source == "photo"
