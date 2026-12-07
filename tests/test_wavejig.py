"""Phần mềm riêng Wave Pallet Designer (wavejig): lõi không giao diện + khói giao diện."""
from pathlib import Path

import pytest

SAMPLE = Path(__file__).resolve().parents[1] / "samples" / "demo_board.zip"


@pytest.fixture
def wdb(tmp_path, monkeypatch):
    monkeypatch.setenv("WAVEJIG_DATA", str(tmp_path / "data"))
    from wavejig import core
    d = core.open_db()
    yield d
    d.close()


def test_core_flow_and_project_roundtrip(wdb, tmp_path):
    from wavejig import core
    pr = core.Project()
    core.import_board(wdb, pr, [SAMPLE])
    assert pr.board is not None and pr.code == "demo"
    pr.params = {"thickness": 10.0}
    r = core.export_all(wdb, pr, tmp_path / "out")
    assert pr.design.jig_type == "wave_pallet"
    assert pr.design.parts[0].thickness == 10.0
    assert r["pdf"].exists() and r["png"].exists()
    assert r["dxf"] and all(p.exists() for p in r["dxf"])
    assert r["nc"] and all(p.exists() for p in r["nc"])
    for p in r["nc"]:
        txt = p.read_text(encoding="ascii")          # G-code chỉ ASCII
        assert "M30" in txt or "M02" in txt or "%" in txt
    q = core.Project.load(r["project"])
    assert q.params == {"thickness": 10.0} and q.board.width == pr.board.width
    assert q.design.parts[0].part_no == "demo-01"
    bad = tmp_path / "x.wpd"
    bad.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError):
        core.Project.load(bad)


def test_apply_component_dims_learns_without_order(wdb):
    from smtjig import workflow as W
    from smtjig.library.components import ComponentLibrary
    from wavejig import core
    pr = core.Project()
    core.import_board(wdb, pr, [SAMPLE])
    pkg = pr.board.components[0].package
    n = W.apply_component_dims(wdb, pr.board, pkg, 3.3, 2.2, 1.1)
    assert n >= 1
    assert all(c.height == 1.1 for c in pr.board.components if c.package == pkg)
    assert ComponentLibrary(wdb).lookup(pkg) is not None


def test_ui_main_window(wdb, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication
    from smtjig.ui import order_widgets
    from wavejig import core
    from wavejig.app import MainWindow
    from smtjig.ui.order_dialogs import ComponentDimsDialog
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(order_widgets, "RUN_SYNC", True)
    monkeypatch.setattr(ComponentDimsDialog, "exec", lambda self: (self.save(), 1)[1])
    w = MainWindow(wdb)
    w.show()
    for i in range(w.tabs.count()):
        w.tabs.setCurrentIndex(i)
        app.processEvents()
    w.design_tab.start_import([str(SAMPLE)], 1.6)
    assert w.project.board is not None
    w.design_tab.dims_clicked()
    w.design_tab.p_spins["thickness"].setValue(12)
    w.design_tab.make_design()
    assert w.project.design.parts[0].thickness == 12
    out = tmp_path / "xuat"
    w.design_tab.export_to(out)
    assert (out / "demo.wpd").exists() and list((out / "CNC").iterdir())
    w.new_project()
    assert w.project.board is None
    w.open_project(str(out / "demo.wpd"))
    assert w.project.board is not None and w.project.params.get("thickness") == 12
    w.save_project(path=str(tmp_path / "luu.wpd"))
    assert core.Project.load(tmp_path / "luu.wpd").code == "demo"
    w.close()
