"""Kiểm thử khói cửa sổ chính + hộp thoại đơn hàng (chạy offscreen, tác vụ nền chạy đồng bộ)."""
import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from smtjig import orders as O
from smtjig.db import Database
from smtjig.ui import order_widgets
from smtjig.ui.main_window import MainWindow

SAMPLE = Path(__file__).resolve().parents[1] / "samples" / "demo_board.zip"


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def sync_tasks(monkeypatch):
    def run_task(self, label, fn, on_done, on_fail=None):
        d = Database(self.db.path)
        try:
            res = fn(d)
        finally:
            d.close()
        on_done(res)
    monkeypatch.setattr(order_widgets.TaskRunner, "run_task", run_task)
    monkeypatch.setattr("smtjig.ui.common.confirm", lambda *a, **k: True)


def test_main_window_and_order_flow(app, db, sync_tasks, tmp_path):
    w = MainWindow(db)
    w.show()
    for i in range(w.nav.count()):
        w.nav.setCurrentRow(i)
        app.processEvents()
    oid = O.create_order(db, "Khách UI", "wave_pallet", 2)
    dlg = w.open_order(oid, import_paths=[str(SAMPLE)], thickness=1.6) or w.order_windows[oid]
    app.processEvents()
    from smtjig import workflow as W
    if W.load_board(db, oid) is None:
        W.import_board_files(db, oid, [SAMPLE])
        dlg.reload() if hasattr(dlg, "reload") else None
    dlg.make_design()
    dlg.run_estimate()
    dlg.do_confirm(500000, None)
    dlg.do_approve("ok")
    for i in range(dlg.tabs.count()):
        dlg.tabs.setCurrentIndex(i)
        app.processEvents()
    assert O.get_order(db, oid)["status"] == "machining"
    dlg.close()
    w.close()
