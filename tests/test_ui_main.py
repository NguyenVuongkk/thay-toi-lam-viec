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


@pytest.mark.parametrize("role,visible,hidden", [
    ("cnc", {"production", "orders"}, {"reports", "purchasing"}),
    ("sales", {"orders", "reports", "purchasing"}, {"production", "settings"}),
])
def test_role_hides_pages_and_buttons(app, db, role, visible, hidden):
    from smtjig import auth as A
    A.create_user(db, "admin", "1234", "admin")
    A.create_user(db, "u", "1234", role)
    A.login(db, "admin", "1234")
    oid = O.create_order(db, "Khách R", "wave_pallet", 1)
    A.login(db, "u", "1234")
    w = MainWindow(db)
    shown = {w.nav.item(i).data(0x0100) for i in range(w.nav.count()) if not w.nav.item(i).isHidden()}
    assert visible <= shown and not (hidden & shown)
    dlg = w.open_order(oid)
    assert dlg.b_design.isHidden() == (role != "design")
    assert dlg.b_quote_pdf.isHidden() == (role != "sales")
    dlg.close()
    w.close()


def test_users_tab_and_guide(app, db):
    from smtjig.ui.page_settings import SettingsPage
    p = SettingsPage(db)
    titles = [p.tabs.tabText(i) for i in range(p.tabs.count())]
    assert "Người dùng && dữ liệu dùng chung" in titles
    p.users_tab.refresh()
    assert "1 người" in p.users_tab.lb_me.text()
    w = MainWindow(db)
    g = w.guide_dialog(1)
    from PySide6.QtWidgets import QTabWidget
    assert g.findChild(QTabWidget).count() == 2
    from smtjig.ui.main_window import quick_guide_text
    assert "Pallet hàn sóng" in quick_guide_text()
    w.close()
