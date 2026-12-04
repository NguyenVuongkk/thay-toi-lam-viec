import shutil
import subprocess
from datetime import date, datetime

import pytest

from smtjig import orders
from smtjig.documents import pdf as P
from smtjig.documents.fmt import money, money_words, number_to_words
from smtjig.planning import scheduler as sch
from smtjig.purchasing import service as pur
from test_orders_helpers import make_order


def _setup_company(db):
    db.set_setting("company_name", "CÔNG TY TNHH CƠ KHÍ CHÍNH XÁC ĐỨC THỊNH")
    db.set_setting("company_address", "Lô 12, KCN Quế Võ, Bắc Ninh")
    db.set_setting("company_phone", "0222 3456 789")
    db.set_setting("company_tax_code", "2301234567")


def _pdf_text(path):
    if not shutil.which("pdftotext"):
        return None
    return subprocess.run(["pdftotext", "-enc", "UTF-8", "-layout", str(path), "-"],
                          capture_output=True).stdout.decode("utf-8", "replace")


def test_fmt():
    assert money(1234567) == "1.234.567 đ"
    assert money(-5000) == "-5.000 đ"
    assert number_to_words(21_500_000) == "Hai mươi mốt triệu năm trăm nghìn"
    assert number_to_words(105) == "Một trăm linh năm"
    assert money_words(1000).endswith("đồng chẵn.")


def test_register_fonts_unicode():
    reg, bold = P.register_fonts()
    assert reg == P.FONT and bold == P.FONT_BOLD     # môi trường test có DejaVu/Arial


def test_delivery_note_pdf(db, tmp_path):
    _setup_company(db)
    oid, _ = make_order(db, qty=3)
    did = orders.record_delivery(db, oid, 2, receiver="Trần Thị Hương", note="Đóng thùng gỗ")
    r = db.q1("SELECT * FROM deliveries WHERE id=?", (did,))
    out = P.delivery_note_pdf(db, did, tmp_path / "gh.pdf")
    assert out.exists() and out.read_bytes()[:4] == b"%PDF" and out.stat().st_size > 5000
    txt = _pdf_text(out)
    if txt is not None:
        for s in ("PHIẾU GIAO HÀNG", "Trần Thị Hương", "Pallet hàn sóng", r["code"], "ĐỨC THỊNH",
                  "NGƯỜI NHẬN HÀNG"):
            assert s in txt, s
    if shutil.which("pdftoppm"):
        subprocess.run(["pdftoppm", "-r", "60", "-png", "-singlefile", str(out), str(tmp_path / "gh")], check=True)
        assert (tmp_path / "gh.png").stat().st_size > 1000


def test_purchase_order_pdf(db, tmp_path):
    _setup_company(db)
    sup = pur.get_or_create_supplier(db, "Công ty Vật tư Minh Phát", address="Hà Đông, Hà Nội")
    oid, d = make_order(db)
    pur.ensure_item(db, d.purchased[0], unit_price=8000, supplier_id=sup)
    pur.ensure_item(db, d.purchased[1], unit_price=1500, supplier_id=sup)
    pur.plan_materials_for_order(db, oid, d)
    pos = pur.auto_create_pos(db)
    po = [p for p in pos if db.q1("SELECT supplier_id FROM purchase_orders WHERE id=?", (p,))["supplier_id"] == sup][0]
    out = P.purchase_order_pdf(db, po, tmp_path / "po.pdf")
    assert out.exists() and out.stat().st_size > 5000
    txt = _pdf_text(out)
    if txt is not None:
        sub = 8 * 8000 + 16 * 1500
        assert "ĐƠN ĐẶT HÀNG" in txt and "Minh Phát" in txt
        assert money(sub, "") in txt and money(sub * 1.08, "") in txt     # VAT 8% mặc định
        assert "Thuế GTGT (8%)" in txt
    db.set_setting("vat_rate", "0.1")
    out2 = P.purchase_order_pdf(db, po, tmp_path / "po10.pdf")
    txt = _pdf_text(out2)
    if txt is not None:
        assert "Thuế GTGT (10%)" in txt


def test_quotation_pdf(db, tmp_path):
    _setup_company(db)
    oid, _ = make_order(db, qty=2, price=12_500_000)
    quote = {"items": [{"name": "Pallet hàn sóng Durostone 5mm", "qty": 2, "unit": "Bộ", "unit_price": 12_500_000},
                       {"name": "Phí thiết kế", "qty": 1, "unit": "Gói", "unit_price": 1_000_000,
                        "note": "Miễn phí nếu đặt ≥ 5 bộ"}],
             "delivery_date": date(2026, 12, 18), "valid_days": 10, "prepared_by": "Phạm Minh Đức"}
    out = P.quotation_pdf(db, oid, tmp_path / "bg.pdf", quote)
    assert out.exists()
    txt = _pdf_text(out)
    if txt is not None:
        assert "BẢNG BÁO GIÁ" in txt and "18/12/2026" in txt and "Hiệu lực báo giá: 10 ngày" in txt
        assert money(26_000_000, "") in txt
    # không truyền items → lấy từ đơn
    out2 = P.quotation_pdf(db, oid, tmp_path / "bg2.pdf", {})
    txt = _pdf_text(out2)
    if txt is not None:
        assert money(25_000_000, "") in txt


def test_work_sheet_pdf(db, tmp_path):
    _setup_company(db)
    for due in (5, 9):
        oid, _ = make_order(db, due_days=due)
        sch.create_jobs_for_order(db, oid)
    sch.reschedule(db, now=datetime(2026, 12, 7, 8, 0))
    out = P.work_sheet_pdf(db, tmp_path / "ws.pdf")
    assert out.exists() and out.stat().st_size > 5000
    txt = _pdf_text(out)
    if txt is not None:
        assert "BẢNG THỨ TỰ GIA CÔNG" in txt and "CNC-01" in txt and "MẶT" in txt
    mid = db.q1("SELECT id FROM machines WHERE name='CNC-02'")["id"]
    assert P.work_sheet_pdf(db, tmp_path / "ws2.pdf", machine_id=mid).exists()


def test_open_file_no_error(tmp_path, monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda *_: None)
    assert P.open_file(tmp_path / "khong_ton_tai.pdf") is False
