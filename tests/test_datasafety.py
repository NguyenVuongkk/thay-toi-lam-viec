"""Test an toàn dữ liệu: sao lưu/khôi phục, nhật ký thao tác, kiểm tra & sửa CSDL."""
import sqlite3
import zipfile
from pathlib import Path

from smtjig import datasafety as ds
from smtjig.db import Database, now_str


def _order(db, code="DH-1", price=100.0):
    cid = db.insert("customers", name="KH A")
    return db.insert("orders", code=code, customer_id=cid, jig_type="wave_pallet", unit_price=price,
                     created_at=now_str())


# ------------------------------------------------------------ nhật ký
def test_audit_insert_update_delete(db):
    db.set_setting("operator_name", "Kỹ sư Vương")
    oid = _order(db)
    db.update("orders", oid, unit_price=150.0, quantity=1)  # quantity không đổi -> không ghi
    log = db.audit("orders", oid)
    assert [r["action"] for r in log] == ["update", "insert"]
    up = log[0]
    assert up["user"] == "Kỹ sư Vương" and up["ref"] == "DH-1"
    assert "unit_price: 100.0 -> 150.0" in up["changes"] and "quantity" not in up["changes"]
    db.update("orders", oid, unit_price=150.0)  # không thay đổi gì -> không ghi thêm
    assert len(db.audit("orders", oid)) == 2
    db.insert("payments", order_id=oid, paid_at=now_str(), amount=50)
    assert db.audit("payments")[0]["ref"] == "DH-1"
    db.x("DELETE FROM orders WHERE id=?", (oid,))
    assert db.audit("orders", oid)[0]["action"] == "delete"


def test_audit_board_json_not_dumped(db):
    oid = _order(db)
    db.update("orders", oid, board_json='{"big": "' + "x" * 5000 + '"}')
    ch = db.audit("orders", oid)[0]["changes"]
    assert "board_json: (đã thay đổi)" in ch and len(ch) < 200


def test_db_still_opens_without_app(tmp_path):
    """Trigger là TEMP nên mở CSDL bằng sqlite thường (DB Browser...) vẫn sửa được."""
    d = Database(tmp_path / "a.db")
    _order(d)
    d.close()
    c = sqlite3.connect(str(tmp_path / "a.db"))
    c.execute("UPDATE orders SET unit_price=1")
    c.commit()
    c.close()


# ------------------------------------------------------------ sao lưu / khôi phục
def test_backup_restore_roundtrip(db):
    oid = _order(db, price=100)
    (db.files_dir("orders", "DH-1") / "a.gbr").write_text("G04*")
    bk = ds.create_backup(db)
    assert bk.exists() and ds.check_backup_file(bk)[0]
    with zipfile.ZipFile(bk) as z:
        assert "smtjig.db" in z.namelist() and "files/orders/DH-1/a.gbr" in z.namelist()
    db.update("orders", oid, unit_price=999)
    (db.files_dir("orders", "DH-1") / "a.gbr").unlink()
    safety = ds.restore_backup(db, bk)
    assert safety.exists()
    assert db.q1("SELECT unit_price FROM orders WHERE id=?", (oid,))["unit_price"] == 100
    assert (db.data_dir / "files/orders/DH-1/a.gbr").exists()
    # nhật ký & trigger vẫn hoạt động sau khi mở lại kết nối
    db.update("orders", oid, unit_price=120)
    assert db.audit("orders", oid)[0]["changes"].startswith("unit_price: 100.0 -> 120.0")
    assert db.audit("restore")


def test_restore_rejects_bad_file(db, tmp_path):
    bad = tmp_path / "x.zip"
    with zipfile.ZipFile(bad, "w") as z:
        z.writestr("a.txt", "hi")
    assert not ds.check_backup_file(bad)[0]
    (tmp_path / "y.zip").write_text("not zip")
    assert not ds.check_backup_file(tmp_path / "y.zip")[0]


def test_auto_backup_daily_and_prune(db):
    assert ds.auto_backup_due(db)
    assert ds.run_auto_backup(db) is not None
    assert not ds.auto_backup_due(db) and ds.run_auto_backup(db) is None
    db.set_setting("backup_auto", "0")
    db.set_setting("last_auto_backup", "")
    assert not ds.auto_backup_due(db)
    for i in range(4):
        ds.create_backup(db, auto=True)
        p = ds.backup_dir(db.data_dir) / f"auto_2020010{i}_000000.zip"
        ds.create_backup(db, p, auto=True)
    ds.create_backup(db)  # thủ công không bị xóa
    ds.prune_auto_backups(db, keep=2)
    bks = ds.list_backups(db)
    assert sum(b["auto"] for b in bks) == 2 and sum(not b["auto"] for b in bks) >= 1


# ------------------------------------------------------------ kiểm tra & sửa CSDL
def test_check_ok_and_fix_orphans(tmp_path):
    p = tmp_path / "smtjig.db"
    d = Database(p)
    oid = _order(d)
    d.close()
    c = sqlite3.connect(str(p))  # tạo dữ liệu mồ côi (foreign_keys mặc định tắt)
    c.execute("INSERT INTO order_history(order_id,at,event) VALUES(9999,'x','mo coi')")
    c.execute("INSERT INTO payments(order_id,paid_at,amount) VALUES(8888,'x',5)")
    c.commit()
    c.close()
    rep = ds.check_and_repair(p)
    assert rep.ok and rep.repaired
    c = sqlite3.connect(str(p))
    assert c.execute("SELECT COUNT(*) FROM order_history WHERE order_id=9999").fetchone()[0] == 0
    assert c.execute("SELECT COUNT(*) FROM payments WHERE order_id IS NULL").fetchone()[0] == 1
    assert c.execute("PRAGMA foreign_key_check").fetchall() == []
    c.close()
    assert not ds.check_and_repair(p).repaired
    assert oid


def test_corrupt_db_restored_from_backup(tmp_path):
    p = tmp_path / "smtjig.db"
    d = Database(p)
    _order(d, "DH-OK")
    ds.create_backup(d, auto=True)
    d.close()
    p.write_bytes(b"rac" * 5000)  # hỏng hoàn toàn
    rep = ds.check_and_repair(p)
    assert not rep.ok and rep.repaired
    assert list(tmp_path.glob("corrupt_*.db"))
    d = Database(p)
    assert d.q1("SELECT code FROM orders")["code"] == "DH-OK"
    d.close()


def test_corrupt_db_without_backup_starts_fresh(tmp_path):
    p = tmp_path / "smtjig.db"
    p.write_bytes(b"SQLite format 3\x00" + b"\xff" * 4000)
    rep = ds.check_and_repair(p)
    assert rep.repaired and "KHÔNG có bản sao lưu" in rep.text()
    Database(p).close()


# ------------------------------------------------------------ giao diện
def test_ui_datasafety_tab(db, qapp=None):
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from smtjig.ui.page_datasafety import DataSafetyTab, order_audit_dialog, pretty_changes
    oid = _order(db)
    db.update("orders", oid, unit_price=200)
    tab = DataSafetyTab(db)
    tab.refresh()
    assert tab.tbl_log.model_.rowCount() >= 2
    bk = ds.create_backup(db)
    tab.refresh()
    assert tab.tbl_bk.model_.rowCount() == 1
    db.update("orders", oid, unit_price=300)
    assert tab.restore(Path(bk), ask=False)
    assert db.q1("SELECT unit_price FROM orders")["unit_price"] == 200
    dlg = order_audit_dialog(None, db, oid)
    assert dlg.table.model_.rowCount() >= 2
    assert pretty_changes("unit_price: 1 -> 2") == "Đơn giá: 1 → 2"
