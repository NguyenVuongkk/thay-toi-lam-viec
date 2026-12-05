"""Người dùng & phân quyền, thư mục dữ liệu dùng chung, xuất/nhập Excel, dữ liệu mẫu theo loại jig."""
from pathlib import Path

import pytest

from smtjig import auth as A, demo as D, excel_io as X, localconfig as L, orders as O
from smtjig.db import Database, default_data_dir


# ------------------------------------------------------------------ người dùng
def test_single_user_mode_has_all_rights(db):
    assert not A.has_users(db)
    assert A.role_of(db) == "admin" and A.can(db, "admin") and A.can(db, "order.design")


def test_first_user_must_be_admin_and_login(db):
    with pytest.raises(ValueError):
        A.create_user(db, "lan", "1234", "sales")
    A.create_user(db, "admin", "matkhau", "admin", "Nguyễn Văn A")
    A.create_user(db, "lan", "1234", "sales", "Chị Lan")
    with pytest.raises(ValueError):
        A.create_user(db, "LAN", "1234", "cnc")          # trùng tên (không phân biệt hoa thường)
    assert A.has_users(db) and A.role_of(db) == ""         # có tài khoản mà chưa đăng nhập → không quyền
    assert not A.can(db, "page.orders")
    with pytest.raises(A.PermissionDenied):
        A.login(db, "lan", "sai")
    A.login(db, "lan", "1234")
    assert db.user == "Chị Lan" and A.role_of(db) == "sales"
    assert A.can(db, "order.quote") and not A.can(db, "order.design") and not A.can(db, "admin")
    # nhật ký ghi đúng người thao tác
    O.create_order(db, "Khách X", "wave_pallet", 1)
    assert db.q1("SELECT user FROM audit_log WHERE tbl='orders' ORDER BY id DESC")["user"] == "Chị Lan"
    A.logout(db)
    assert db.current_user is None


def test_permission_enforced_in_workflow(db):
    from smtjig import workflow as W
    A.create_user(db, "admin", "1234", "admin")
    A.create_user(db, "tho", "1234", "cnc")
    A.login(db, "admin", "1234")
    oid = O.create_order(db, "Khách X", "wave_pallet", 1)
    A.login(db, "tho", "1234")
    with pytest.raises(A.PermissionDenied):
        O.create_order(db, "Khách X", "wave_pallet", 1)
    with pytest.raises(A.PermissionDenied):
        W.confirm_order(db, oid)
    with pytest.raises(A.PermissionDenied):
        W.make_preliminary_design(db, oid)


def test_last_admin_protected(db):
    uid = A.create_user(db, "admin", "1234", "admin")
    with pytest.raises(ValueError):
        A.update_user(db, uid, role="sales")
    with pytest.raises(ValueError):
        A.update_user(db, uid, active=False)
    with pytest.raises(ValueError):
        A.delete_user(db, uid)
    A.set_password(db, uid, "moi123")
    assert A.authenticate(db, "admin", "moi123") and not A.authenticate(db, "admin", "1234")
    # mật khẩu không lưu dạng chữ, nhật ký không chứa băm
    assert "moi123" not in str(dict(db.q1("SELECT * FROM users")))
    assert not any("pass_hash" in (r["changes"] or "") and "->" in (r["changes"] or "")
                   for r in db.q("SELECT changes FROM audit_log WHERE tbl='users'"))


def test_sessions(db):
    A.start_session(db)
    A.heartbeat(db)
    assert len(A.active_sessions(db)) == 1
    A.end_session(db)
    assert A.active_sessions(db) == []


# ------------------------------------------------------------------ thư mục dữ liệu dùng chung
def test_localconfig_data_dir(tmp_path, monkeypatch):
    monkeypatch.delenv("SMTJIG_DATA", raising=False)
    monkeypatch.setenv("SMTJIG_LOCALCONFIG", str(tmp_path / "cfg" / "may_nay.json"))
    L.set_("data_dir", str(tmp_path / "share"))
    assert default_data_dir() == tmp_path / "share"
    L.set_("data_dir", "")
    assert default_data_dir() != tmp_path / "share"
    assert L.is_network_path(r"\\maychu\SMTJig") and not L.is_network_path(str(tmp_path))


def test_relink_paths_after_moving_data(tmp_path):
    a = tmp_path / "A"
    db = Database(a / "smtjig.db")
    oid = O.create_order(db, "K", "wave_pallet", 1)
    f = tmp_path / "x.gbr"
    f.write_text("G04*")
    O.add_order_file(db, oid, f, "gerber")
    db.auto_relink()
    db.close()
    import shutil
    shutil.copytree(a, tmp_path / "B")
    shutil.rmtree(a)                                   # thư mục cũ không còn → tự sửa đường dẫn
    db2 = Database(tmp_path / "B" / "smtjig.db")
    assert db2.auto_relink() == 1
    p = Path(db2.q1("SELECT path FROM order_files")["path"])
    assert p.is_file() and str(p).startswith(str(tmp_path / "B"))
    db2.close()


# ------------------------------------------------------------------ Excel
def test_excel_roundtrip(db, tmp_path):
    O.create_order(db, "Công ty ABC", "wave_pallet", 2, board_name="MAIN", unit_price=1_500_000,
                   requested_date="2027-01-15", address="Hà Nội")
    path = X.export_excel(db, tmp_path / "dl.xlsx")
    from openpyxl import load_workbook
    wb = load_workbook(path)
    ws = wb["Don hang"]
    head = [c.value for c in ws[1]]
    row = [c.value for c in ws[2]]
    assert row[head.index("Loại jig")] == "Pallet hàn sóng" and row[head.index("Số lượng")] == 2
    # sửa số lượng + thêm 1 đơn mới, 1 khách mới, 1 vật tư; 1 dòng lỗi
    ws.cell(2, head.index("Số lượng") + 1, 5)
    ws.append(["", "Khách Mới", "carrier reflow", 3, "B2", "1.200.000", "20/01/2027", "", "ghi chú"])
    ws.append(["", "Khách Mới", "loai la", 1])
    wb["Khach hang"].append(["Khách Mới", "Bắc Ninh", "0987", "", "", "", "30"])
    wb["Vat tu"].append(["CHOT-D3", "Chốt D3", "Chốt", "D3x10", "cái", "NCC Một", "8.000", 3, 50, 10])
    wb.save(path)
    res = X.import_excel(db, path)
    assert res["orders"] == {"added": 1, "updated": 1}
    assert len(res["errors"]) == 1 and "loại jig" in res["errors"][0]
    assert res["customers"]["added"] == 1 and res["items"]["added"] == 1
    o = db.q1("SELECT * FROM orders WHERE board_name='B2'")
    assert o["jig_type"] == "reflow_carrier" and o["unit_price"] == 1_200_000 and o["requested_date"] == "2027-01-20"
    assert db.q1("SELECT quantity FROM orders WHERE board_name='MAIN'")["quantity"] == 5
    assert db.q1("SELECT distance_km FROM customers WHERE name='Khách Mới'")["distance_km"] == 30
    it = db.q1("SELECT i.*, s.name sup FROM items i JOIN suppliers s ON s.id=i.supplier_id WHERE code='CHOT-D3'")
    assert it["unit_price"] == 8000 and it["category"] == "pin" and it["sup"] == "NCC Một"
    # nhập lại lần 2: không thay đổi gì
    res2 = X.import_excel(db, path)
    assert res2["orders"]["updated"] == 0 and res2["items"]["updated"] == 0


def test_excel_import_needs_permission(db, tmp_path):
    path = X.export_excel(db, tmp_path / "dl.xlsx")
    A.create_user(db, "admin", "1234", "admin")
    A.create_user(db, "tk", "1234", "design")
    A.login(db, "tk", "1234")
    with pytest.raises(A.PermissionDenied):
        X.import_excel(db, path)


def test_excel_template(db, tmp_path):
    p = D.write_excel_template(tmp_path / "mau.xlsx")
    res = X.import_excel(db, p)
    assert res["orders"]["added"] == len(D.DEMO_ORDERS) and not res["errors"]
    assert {r["jig_type"] for r in db.q("SELECT jig_type FROM orders")} == set(D.DEMO_ORDERS)


# ------------------------------------------------------------------ dữ liệu mẫu
def test_demo_each_jig_type(db):
    ids = D.load_demo(db)
    assert len(ids) == len(D.DEMO_ORDERS)
    for oid in ids:
        assert db.q1("SELECT 1 FROM designs WHERE order_id=?", (oid,)), oid
    assert D.remove_demo(db) == len(ids)
    assert not D.demo_orders(db) and not db.q1("SELECT 1 FROM customers WHERE name=?", (D.DEMO_CUSTOMER,))


def test_move_data_to_shared_folder(db, tmp_path, monkeypatch):
    from smtjig import shared_data as SD
    monkeypatch.setenv("SMTJIG_LOCALCONFIG", str(tmp_path / "cfg.json"))
    oid = O.create_order(db, "K", "wave_pallet", 1)
    f = tmp_path / "a.gbr"
    f.write_text("G04*")
    O.add_order_file(db, oid, f, "gerber")
    share = tmp_path / "share"
    assert SD.folder_state(share) == "missing"
    dest = SD.move_data_to(db, share)
    assert SD.folder_state(dest) == "has_data" and L.get("data_dir") == str(dest)
    db2 = Database(dest / "smtjig.db")
    p = Path(db2.q1("SELECT path FROM order_files")["path"])
    assert p.is_file() and str(p).startswith(str(dest))
    db2.close()
    with pytest.raises(FileExistsError):
        SD.move_data_to(db, share)                     # đã có dữ liệu → không ghi đè
    SD.use_local()
    assert not L.get("data_dir")
    assert SD.use_existing(share) == share
