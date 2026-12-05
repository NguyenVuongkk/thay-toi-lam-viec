"""Hộp thoại cập nhật phần mềm + tự kiểm tra lúc khởi động (chạy nền, không làm treo giao diện)."""
from __future__ import annotations

import sys
from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QApplication, QCheckBox, QDialog, QDialogButtonBox, QFormLayout,
                               QHBoxLayout, QLabel, QLineEdit, QMessageBox, QProgressDialog,
                               QPushButton, QTextBrowser, QVBoxLayout, QWidget)

from .. import __version__, updater
from ..db import Database
from .common import Worker, busy, error_box


class UpdateDialog(QDialog):
    """Cài đặt nguồn cập nhật + kiểm tra ngay."""

    def __init__(self, db: Database, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.db = db
        self.setWindowTitle("Cập nhật phần mềm")
        self.resize(620, 260)
        v = QVBoxLayout(self)
        v.addWidget(QLabel(f"Phiên bản đang dùng: <b>{__version__}</b>"))
        form = QFormLayout()
        self.auto = QCheckBox("Tự kiểm tra bản mới khi mở phần mềm (tối đa 1 lần/ngày)")
        self.auto.setChecked(db.get_setting("update_auto", "1") == "1")
        form.addRow(self.auto)
        self.source = QLineEdit(db.get_setting("update_source", updater.DEFAULT_SOURCE))
        self.source.setToolTip("github:<chủ>/<kho>  |  http(s)://.../latest.json  |  "
                               "\\\\máy-chủ\\thư-mục (ổ mạng xưởng, chứa latest.json + bộ cài)")
        form.addRow("Nguồn cập nhật:", self.source)
        v.addLayout(form)
        hint = QLabel("Xưởng không có Internet: chép bộ cài <i>SMTJigManager-Setup-x.y.z.exe</i> và "
                      "<i>latest.json</i> lên ổ mạng chung rồi nhập đường dẫn thư mục đó.")
        hint.setWordWrap(True)
        hint.setStyleSheet("color:gray")
        v.addWidget(hint)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        v.addWidget(self.status)
        v.addStretch(1)
        bar = QHBoxLayout()
        self.btn_check = QPushButton("Kiểm tra ngay")
        self.btn_check.clicked.connect(self.check_now)
        bar.addWidget(self.btn_check)
        bar.addStretch(1)
        bb = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Close)
        bb.button(QDialogButtonBox.Save).setText("Lưu")
        bb.button(QDialogButtonBox.Close).setText("Đóng")
        bb.accepted.connect(self.save)
        bb.rejected.connect(self.reject)
        bar.addWidget(bb)
        v.addLayout(bar)

    def save(self) -> None:
        self.db.set_setting("update_auto", "1" if self.auto.isChecked() else "0")
        self.db.set_setting("update_source", self.source.text().strip() or updater.DEFAULT_SOURCE)
        self.accept()

    def check_now(self) -> Optional[updater.UpdateInfo]:
        src = self.source.text().strip() or updater.DEFAULT_SOURCE
        try:
            info = busy(lambda: updater.fetch_latest(src))
        except Exception as e:  # noqa: BLE001
            self.status.setText(f"<span style='color:#b91c1c'>Không kiểm tra được: {e}</span>")
            return None
        updater.mark_checked(self.db)
        if not updater.is_newer(info.version):
            self.status.setText(f"Đang dùng bản mới nhất (bản phát hành mới nhất: {info.version}).")
            return None
        self.status.setText(f"Có bản mới: <b>{info.version}</b>")
        offer_update(self, self.db, info, from_menu=True)
        return info


def offer_update(parent: QWidget, db: Database, info: updater.UpdateInfo, from_menu: bool = False) -> str:
    """Hỏi người dùng: tải & cài / bỏ qua bản này / để sau. Trả về lựa chọn ('install'|'skip'|'later')."""
    box = QMessageBox(parent)
    box.setWindowTitle("Có bản cập nhật mới")
    box.setIcon(QMessageBox.Information)
    box.setText(f"Đã có phiên bản <b>{info.version}</b> (đang dùng {__version__}).")
    if info.notes:
        box.setDetailedText(info.notes)
    b_install = box.addButton("Tải && cài đặt", QMessageBox.AcceptRole)
    b_skip = None if from_menu else box.addButton("Bỏ qua bản này", QMessageBox.DestructiveRole)
    box.addButton("Để sau", QMessageBox.RejectRole)
    if not info.url:
        b_install.setEnabled(False)
        box.setInformativeText("Bản phát hành chưa có file bộ cài. "
                               + (f"Xem tại: {info.page}" if info.page else ""))
    else:
        box.setInformativeText("Dữ liệu nằm ở thư mục riêng, không bị ảnh hưởng khi cài bản mới. "
                               "Nên sao lưu trước (Tệp → Sao lưu dữ liệu ngay).")
    box.exec()
    clicked = box.clickedButton()
    if clicked is b_install:
        install_update(parent, db, info)
        return "install"
    if b_skip is not None and clicked is b_skip:
        db.set_setting("update_skip_version", info.version)
        return "skip"
    return "later"


def install_update(parent: QWidget, db: Database, info: updater.UpdateInfo) -> None:
    prog = QProgressDialog("Đang tải bộ cài...", "Hủy", 0, 100, parent)
    prog.setWindowTitle("Cập nhật")
    prog.setWindowModality(Qt.WindowModal)
    prog.setMinimumDuration(0)

    def on_progress(got: int, total: int) -> None:
        if total:
            prog.setValue(int(got * 100 / total))
        QApplication.processEvents()
        if prog.wasCanceled():
            raise InterruptedError("Đã hủy tải.")

    try:
        path = updater.download(info, progress=on_progress)
    except InterruptedError:
        return
    except Exception as e:  # noqa: BLE001
        error_box(parent, "Tải bản cập nhật lỗi", e)
        return
    finally:
        prog.close()
    if sys.platform != "win32":
        QMessageBox.information(parent, "Đã tải", f"Đã tải bộ cài về:\n{path}")
        return
    try:
        from ..datasafety import create_backup  # sao lưu trước khi cài
        create_backup(db, note=f"Truoc khi cap nhat len {info.version}")
    except Exception:  # noqa: BLE001
        pass
    updater.run_installer(path)
    QApplication.quit()


def start_auto_check(window) -> Optional[Worker]:
    """Gọi sau khi cửa sổ chính hiện: kiểm tra nền, chỉ báo khi có bản mới chưa bị bỏ qua. Lỗi mạng: im lặng."""
    db = window.db
    if not updater.due_for_auto_check(db):
        return None
    src = db.get_setting("update_source", updater.DEFAULT_SOURCE)
    w = Worker(lambda: updater.check_for_update(src, timeout=8), window)

    def done(info):
        updater.mark_checked(db)
        if updater.should_notify(db, info):
            window.statusBar().showMessage(f"Có bản cập nhật {info.version}", 30000)
            offer_update(window, db, info)

    w.done.connect(done)
    w.failed.connect(lambda e: window.statusBar().showMessage(f"Không kiểm tra được bản cập nhật: {e}", 15000))
    window._update_worker = w
    w.start()
    return w
