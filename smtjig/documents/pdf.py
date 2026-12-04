"""Chứng từ PDF (reportlab): phiếu giao hàng, đơn đặt hàng NCC, báo giá, bảng thứ tự gia công.

Font Unicode tiếng Việt: Arial → Tahoma (Windows) → DejaVu Sans (Linux). Gọi `register_fonts()`
một lần (các hàm dựng chứng từ tự gọi).
"""
from __future__ import annotations

import os
import subprocess
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Optional

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle)

from ..models import JIG_TYPES
from .fmt import money, money_words, num, parse_date, vn_date, vn_date_long

FONT = "VNSans"
FONT_BOLD = "VNSans-Bold"
_registered: Optional[tuple[str, str]] = None

_FONT_CANDIDATES = [
    ("C:/Windows/Fonts/arial.ttf", "C:/Windows/Fonts/arialbd.ttf"),
    ("C:/Windows/Fonts/tahoma.ttf", "C:/Windows/Fonts/tahomabd.ttf"),
    ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    ("/usr/share/fonts/TTF/DejaVuSans.ttf", "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf"),
    ("/Library/Fonts/Arial.ttf", "/Library/Fonts/Arial Bold.ttf"),
]

BLUE = colors.HexColor("#1F4E78")
LIGHT = colors.HexColor("#DDEBF7")
GRID = colors.HexColor("#8EA9C1")


def _matplotlib_dejavu() -> Optional[tuple[str, str]]:
    try:
        import matplotlib
        d = Path(matplotlib.get_data_path()) / "fonts" / "ttf"
        r, b = d / "DejaVuSans.ttf", d / "DejaVuSans-Bold.ttf"
        if r.is_file():
            return str(r), str(b if b.is_file() else r)
    except Exception:
        pass
    return None


def register_fonts() -> tuple[str, str]:
    """Đăng ký font Unicode (regular, bold) cho reportlab. Trả về tên font đã đăng ký."""
    global _registered
    if _registered:
        return _registered
    # Ưu tiên DejaVu đi kèm matplotlib: luôn có, đủ dấu tiếng Việt. Arial (Windows) bị mất ký tự
    # ngoài Latin-1 (Ơ, Ư, Đ, Ế...) khi reportlab nhúng font -> chỉ dùng làm dự phòng.
    cands = list(_FONT_CANDIDATES)
    windir = os.environ.get("WINDIR")
    if windir:
        cands.append((os.path.join(windir, "Fonts", "arial.ttf"), os.path.join(windir, "Fonts", "arialbd.ttf")))
    mpl = _matplotlib_dejavu()
    if mpl:
        cands.insert(0, mpl)
    for reg, bold in cands:
        if not os.path.isfile(reg):
            continue
        try:
            pdfmetrics.registerFont(TTFont(FONT, reg))
            pdfmetrics.registerFont(TTFont(FONT_BOLD, bold if os.path.isfile(bold) else reg))
            from reportlab.lib.fonts import addMapping
            addMapping(FONT, 0, 0, FONT)
            addMapping(FONT, 1, 0, FONT_BOLD)
            addMapping(FONT, 0, 1, FONT)
            addMapping(FONT, 1, 1, FONT_BOLD)
            _registered = (FONT, FONT_BOLD)
            return _registered
        except Exception:
            continue
    _registered = ("Helvetica", "Helvetica-Bold")   # không có font Unicode: tiếng Việt sẽ lỗi dấu
    return _registered


def _styles() -> dict[str, ParagraphStyle]:
    f, fb = register_fonts()
    base = ParagraphStyle("base", fontName=f, fontSize=9.5, leading=12.5)
    return {
        "base": base,
        "small": ParagraphStyle("small", parent=base, fontSize=8, leading=10),
        "smallc": ParagraphStyle("smallc", parent=base, fontSize=8, leading=10, alignment=TA_CENTER),
        "cell": ParagraphStyle("cell", parent=base, fontSize=9, leading=11),
        "cellc": ParagraphStyle("cellc", parent=base, fontSize=9, leading=11, alignment=TA_CENTER),
        "cellr": ParagraphStyle("cellr", parent=base, fontSize=9, leading=11, alignment=TA_RIGHT),
        "head": ParagraphStyle("head", parent=base, fontName=fb, fontSize=9, leading=11, alignment=TA_CENTER,
                               textColor=colors.white),
        "company": ParagraphStyle("company", parent=base, fontName=fb, fontSize=12.5, leading=15, textColor=BLUE),
        "title": ParagraphStyle("title", parent=base, fontName=fb, fontSize=18, leading=22, alignment=TA_CENTER,
                                spaceBefore=4, spaceAfter=2),
        "subtitle": ParagraphStyle("subtitle", parent=base, fontSize=9.5, alignment=TA_CENTER,
                                   textColor=colors.HexColor("#404040")),
        "bold": ParagraphStyle("bold", parent=base, fontName=fb),
        "boldc": ParagraphStyle("boldc", parent=base, fontName=fb, alignment=TA_CENTER),
        "boldr": ParagraphStyle("boldr", parent=base, fontName=fb, alignment=TA_RIGHT),
        "italicc": ParagraphStyle("italicc", parent=base, fontSize=8.5, alignment=TA_CENTER,
                                  textColor=colors.HexColor("#606060")),
        "right": ParagraphStyle("right", parent=base, alignment=TA_RIGHT),
    }


def _esc(s: Any) -> str:
    return (str(s if s is not None else "")).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;") \
        .replace("\n", "<br/>")


def _company(db: Any) -> dict:
    return {k: db.get_setting(f"company_{k}") or "" for k in ("name", "address", "phone", "tax_code")} | {
        "email": db.get_setting("company_email", "") or "", "bank": db.get_setting("company_bank", "") or ""}


def _header(db: Any, st: dict, width: float, doc_no: str = "", doc_date: Any = None) -> list:
    c = _company(db)
    left = [Paragraph(_esc(c["name"]), st["company"])]
    if c["address"]:
        left.append(Paragraph("Địa chỉ: " + _esc(c["address"]), st["small"]))
    line = " • ".join(x for x in [("ĐT: " + c["phone"]) if c["phone"] else "",
                                  ("MST: " + c["tax_code"]) if c["tax_code"] else "",
                                  ("Email: " + c["email"]) if c["email"] else ""] if x)
    if line:
        left.append(Paragraph(_esc(line), st["small"]))
    right = []
    if doc_no:
        right.append(Paragraph(f"Số: <b>{_esc(doc_no)}</b>", st["right"]))
    right.append(Paragraph(_esc(vn_date_long(doc_date)), st["right"]))
    t = Table([[left, right]], colWidths=[width * 0.66, width * 0.34])
    t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"),
                           ("LINEBELOW", (0, 0), (-1, 0), 1.2, BLUE),
                           ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                           ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0)]))
    return [t, Spacer(1, 4 * mm)]


def _info_table(rows: list[tuple[str, Any]], st: dict, width: float, label_w: float = 36 * mm) -> Table:
    data = [[Paragraph(_esc(k), st["bold"]), Paragraph(_esc(v), st["base"])] for k, v in rows]
    t = Table(data, colWidths=[label_w, width - label_w])
    t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"),
                           ("LEFTPADDING", (0, 0), (-1, -1), 0),
                           ("TOPPADDING", (0, 0), (-1, -1), 1.5), ("BOTTOMPADDING", (0, 0), (-1, -1), 1.5)]))
    return t


def _grid_table(header: list[str], rows: list[list], col_w: list[float], st: dict,
                align: Optional[list[str]] = None, extra_styles: Optional[list] = None,
                total_rows: int = 0) -> Table:
    align = align or ["l"] * len(header)
    sty = {"l": st["cell"], "c": st["cellc"], "r": st["cellr"]}
    data = [[Paragraph(_esc(h), st["head"]) for h in header]]
    for r in rows:
        data.append([c if not isinstance(c, (str, int, float)) else Paragraph(_esc(c), sty[align[i]])
                     for i, c in enumerate(r)])
    t = Table(data, colWidths=col_w, repeatRows=1)
    s = [("GRID", (0, 0), (-1, -1), 0.5, GRID),
         ("BACKGROUND", (0, 0), (-1, 0), BLUE),
         ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
         ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3)]
    body_end = len(data) - 1 - total_rows
    for i in range(1, body_end + 1):
        if i % 2 == 0:
            s.append(("BACKGROUND", (0, i), (-1, i), colors.HexColor("#F3F8FC")))
    if total_rows:
        s.append(("BACKGROUND", (0, body_end + 1), (-1, -1), LIGHT))
    t.setStyle(TableStyle(s + (extra_styles or [])))
    return t


def _signatures(titles: list[str], st: dict, width: float, names: Optional[list[str]] = None) -> Table:
    names = names or [""] * len(titles)
    row1 = [Paragraph(_esc(t), st["boldc"]) for t in titles]
    row2 = [Paragraph("(Ký, ghi rõ họ tên)", st["italicc"]) for _ in titles]
    row3 = [Spacer(1, 20 * mm) for _ in titles]
    row4 = [Paragraph(_esc(n), st["boldc"]) for n in names]
    t = Table([row1, row2, row3, row4], colWidths=[width / len(titles)] * len(titles))
    t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP")]))
    return KeepTogether([Spacer(1, 6 * mm), t])


def _footer_cb(text: str):
    def cb(canvas, doc):
        f, _ = register_fonts()
        canvas.saveState()
        canvas.setFont(f, 7.5)
        canvas.setFillColor(colors.HexColor("#808080"))
        w = doc.pagesize[0]
        canvas.drawString(doc.leftMargin, 9 * mm, text)
        canvas.drawRightString(w - doc.rightMargin, 9 * mm, f"Trang {doc.page}")
        canvas.restoreState()
    return cb


def _build(path: Any, story: list, title: str, pagesize=A4, footer: str = "") -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = SimpleDocTemplate(str(path), pagesize=pagesize, leftMargin=15 * mm, rightMargin=15 * mm,
                            topMargin=12 * mm, bottomMargin=16 * mm, title=title, author="SMT Jig Manager")
    cb = _footer_cb(footer or f"{title} — in bởi SMT Jig Manager lúc {datetime.now().strftime('%d/%m/%Y %H:%M')}")
    doc.build(story, onFirstPage=cb, onLaterPages=cb)
    return path


def _content_width(pagesize=A4) -> float:
    return pagesize[0] - 30 * mm - 12      # trừ padding 6pt hai bên của Frame


def _vat_rate(db: Any, override: Any = None) -> float:
    if override is not None:
        return float(override)
    try:
        return float(db.get_setting("vat_rate", "0.08") or 0.08)
    except (TypeError, ValueError):
        return 0.08


def _totals_rows(subtotal: float, vat: float, ncols: int, label_span: int, st: dict) -> tuple[list, list]:
    """Các dòng Cộng / VAT / Tổng cộng cho bảng (ô nhãn gộp label_span cột)."""
    vat_amt = round(subtotal * vat)
    rows, styles = [], []
    items = [("Cộng tiền hàng", subtotal), (f"Thuế GTGT ({num(vat * 100)}%)", vat_amt),
             ("TỔNG CỘNG THANH TOÁN", subtotal + vat_amt)]
    for k, (lab, val) in enumerate(items):
        r = [""] * ncols
        r[0] = Paragraph(_esc(lab), st["boldr"])
        r[label_span] = Paragraph(_esc(money(val)), st["boldr"])
        rows.append(r)
    return rows, styles


# =================================================================== PHIẾU GIAO HÀNG
def delivery_note_pdf(db: Any, delivery_id: int, path: Any) -> Path:
    st = _styles()
    d = db.q1("""SELECT d.*, o.code AS order_code, o.jig_type, o.board_name, o.quantity AS order_qty,
                        o.unit_price, c.name AS customer_name, c.address, c.phone, c.contact, c.tax_code
                 FROM deliveries d JOIN orders o ON o.id=d.order_id LEFT JOIN customers c ON c.id=o.customer_id
                 WHERE d.id=?""", (delivery_id,))
    if not d:
        raise KeyError(f"Không tìm thấy phiếu giao hàng id={delivery_id}")
    W = _content_width()
    prev = db.q1("SELECT COALESCE(SUM(qty),0) s FROM deliveries WHERE order_id=? AND id<?",
                 (d["order_id"], delivery_id))["s"]
    story = _header(db, st, W, d["code"], d["delivered_at"])
    story += [Paragraph("PHIẾU GIAO HÀNG", st["title"]),
              Paragraph("(Kiêm biên bản bàn giao hàng hóa)", st["subtitle"]), Spacer(1, 5 * mm)]
    story.append(_info_table([
        ("Khách hàng:", d["customer_name"] or ""),
        ("Địa chỉ:", d["address"] or ""),
        ("Người liên hệ:", " - ".join(x for x in [d["contact"] or "", d["phone"] or ""] if x)),
        ("Mã số thuế:", d["tax_code"] or ""),
        ("Người nhận hàng:", d["receiver"] or ""),
        ("Theo đơn hàng:", d["order_code"]),
    ], st, W, label_w=36 * mm))
    story.append(Spacer(1, 4 * mm))
    name = JIG_TYPES.get(d["jig_type"], d["jig_type"])
    if d["board_name"]:
        name += f" cho bảng mạch {d['board_name']}"
    note = d["note"] or ""
    done = prev + d["qty"]
    if d["order_qty"] and done < d["order_qty"]:
        note = (note + "\n" if note else "") + f"Giao đợt: lũy kế {done}/{d['order_qty']} bộ"
    rows = [[1, name, d["order_code"], "Bộ", num(d["qty"]), note]]
    cw = [12 * mm, 62 * mm, 28 * mm, 13 * mm, 18 * mm]
    cw.append(W - sum(cw))
    rows.append([Paragraph("Tổng cộng", st["boldr"]), "", "", "", Paragraph(num(d["qty"]), st["boldc"]), ""])
    story.append(_grid_table(["STT", "Tên hàng", "Mã đơn", "ĐVT", "Số lượng", "Ghi chú"], rows, cw, st,
                             align=["c", "l", "c", "c", "c", "l"], total_rows=1,
                             extra_styles=[("SPAN", (0, -1), (3, -1))]))
    story.append(Spacer(1, 4 * mm))
    story.append(Paragraph(
        "Bên nhận đã kiểm tra số lượng, ngoại quan hàng hóa và xác nhận nhận đủ hàng như trên. "
        "Mọi khiếu nại về chất lượng vui lòng phản hồi trong vòng 07 ngày kể từ ngày nhận hàng.", st["small"]))
    story.append(_signatures(["NGƯỜI GIAO HÀNG", "NGƯỜI NHẬN HÀNG"], st, W,
                             names=["", d["receiver"] or ""]))
    return _build(path, story, f"Phiếu giao hàng {d['code']}")


# =================================================================== ĐƠN ĐẶT HÀNG NCC
def purchase_order_pdf(db: Any, po_id: int, path: Any, vat_rate: Any = None) -> Path:
    from ..purchasing.service import po_detail
    st = _styles()
    po = po_detail(db, po_id)
    W = _content_width()
    story = _header(db, st, W, po["code"], po["sent_at"] or po["created_at"])
    story += [Paragraph("ĐƠN ĐẶT HÀNG", st["title"]), Paragraph("(Purchase Order)", st["subtitle"]),
              Spacer(1, 5 * mm)]
    story.append(_info_table([
        ("Kính gửi:", po["supplier_name"] or ""),
        ("Địa chỉ:", po["supplier_address"] or ""),
        ("Liên hệ:", " - ".join(x for x in [po["supplier_contact"] or "", po["supplier_phone"] or "",
                                           po["supplier_email"] or ""] if x)),
        ("Ngày cần hàng:", vn_date(po["expected_date"])),
    ], st, W))
    story.append(Spacer(1, 2 * mm))
    story.append(Paragraph("Công ty chúng tôi đề nghị Quý công ty cung cấp các mặt hàng sau:", st["base"]))
    story.append(Spacer(1, 2 * mm))
    rows = []
    for i, ln in enumerate(po["lines"], 1):
        desc = ln["name"] + (f"\nQuy cách: {ln['spec']}" if ln["spec"] and ln["spec"] not in ln["name"] else "")
        rows.append([i, ln["code"], desc, ln["unit"], num(ln["qty"]), money(ln["unit_price"], ""),
                     money(ln["amount"], "")])
    vat = _vat_rate(db, vat_rate)
    cw = [11 * mm, 34 * mm, 0, 13 * mm, 15 * mm, 25 * mm, 28 * mm]
    cw[2] = W - sum(cw)
    tot, _ = _totals_rows(po["subtotal"], vat, 7, 6, st)
    n_tot = len(tot)
    rows += tot
    extra = [("SPAN", (0, -k), (5, -k)) for k in range(1, n_tot + 1)]
    story.append(_grid_table(["STT", "Mã hàng", "Tên hàng / Quy cách", "ĐVT", "SL", "Đơn giá (đ)",
                              "Thành tiền (đ)"], rows, cw, st, align=["c", "l", "l", "c", "r", "r", "r"],
                             total_rows=n_tot, extra_styles=extra))
    total = po["subtotal"] + round(po["subtotal"] * vat)
    story.append(Spacer(1, 2 * mm))
    story.append(Paragraph(f"<b>Số tiền bằng chữ:</b> {_esc(money_words(total))}", st["base"]))
    story.append(Spacer(1, 3 * mm))
    terms = [
        f"Thời gian giao hàng: trước ngày {vn_date(po['expected_date'])}." if po["expected_date"] else "",
        "Địa điểm giao hàng: " + (_company(db)["address"] or "kho của bên mua") + ".",
        "Hàng giao đúng quy cách, kèm phiếu giao hàng/hóa đơn. Bên mua có quyền từ chối hàng không đạt.",
        "Thanh toán: theo thỏa thuận sau khi nhận đủ hàng và hóa đơn hợp lệ.",
    ]
    if po["notes"]:
        terms.append("Ghi chú: " + po["notes"])
    story.append(Paragraph("<b>Điều khoản:</b>", st["base"]))
    for t in terms:
        if t:
            story.append(Paragraph("• " + _esc(t), st["small"]))
    story.append(_signatures(["NGƯỜI LẬP", "PHÊ DUYỆT", "XÁC NHẬN CỦA NCC"], st, W))
    return _build(path, story, f"Đơn đặt hàng {po['code']}")


# =================================================================== BÁO GIÁ
def quotation_pdf(db: Any, order_id: int, path: Any, quote: Optional[dict] = None) -> Path:
    """quote: {code, date, items:[{name, qty, unit, unit_price, note}], delivery_date, valid_days,
    vat_rate, payment_terms, notes:[..], prepared_by}. Thiếu items → lấy từ đơn hàng."""
    from ..orders import get_order
    st = _styles()
    quote = dict(quote or {})
    o = get_order(db, order_id)
    W = _content_width()
    qdate = parse_date(quote.get("date")) or date.today()
    code = quote.get("code") or ("BG-" + o["code"])
    story = _header(db, st, W, code, qdate)
    story += [Paragraph("BẢNG BÁO GIÁ", st["title"]), Spacer(1, 4 * mm)]
    story.append(_info_table([
        ("Kính gửi:", o["customer_name"] or ""),
        ("Địa chỉ:", o["customer_address"] or ""),
        ("Người liên hệ:", " - ".join(x for x in [o["customer_contact"] or "", o["customer_phone"] or ""] if x)),
        ("Tham chiếu:", f"Yêu cầu {o['code']}" + (f" - bảng mạch {o['board_name']}" if o["board_name"] else "")),
    ], st, W))
    story.append(Spacer(1, 2 * mm))
    story.append(Paragraph("Cảm ơn Quý khách đã quan tâm. Chúng tôi trân trọng gửi báo giá như sau:", st["base"]))
    story.append(Spacer(1, 2 * mm))
    items = quote.get("items")
    if not items:
        nm = o["jig_type_name"] + (f" cho bảng mạch {o['board_name']}" if o["board_name"] else "")
        items = [{"name": nm, "qty": o["quantity"], "unit": "Bộ", "unit_price": o["unit_price"] or 0,
                  "note": "Thiết kế + gia công + lắp ráp hoàn chỉnh"}]
    rows = []
    subtotal = 0.0
    for i, it in enumerate(items, 1):
        amt = float(it.get("qty", 1)) * float(it.get("unit_price", 0))
        subtotal += amt
        rows.append([i, it.get("name", ""), it.get("unit", "Bộ"), num(it.get("qty", 1)),
                     money(it.get("unit_price", 0), ""), money(amt, ""), it.get("note", "")])
    vat = _vat_rate(db, quote.get("vat_rate"))
    cw = [11 * mm, 0, 12 * mm, 12 * mm, 26 * mm, 28 * mm, 34 * mm]
    cw[1] = W - sum(cw)
    tot, _ = _totals_rows(subtotal, vat, 7, 5, st)
    rows += tot
    extra = [("SPAN", (0, -k), (4, -k)) for k in range(1, len(tot) + 1)] + \
            [("SPAN", (5, -k), (6, -k)) for k in range(1, len(tot) + 1)]
    story.append(_grid_table(["STT", "Hạng mục", "ĐVT", "SL", "Đơn giá (đ)", "Thành tiền (đ)", "Ghi chú"],
                             rows, cw, st, align=["c", "l", "c", "r", "r", "r", "l"], total_rows=len(tot),
                             extra_styles=extra))
    total = subtotal + round(subtotal * vat)
    story.append(Spacer(1, 2 * mm))
    story.append(Paragraph(f"<b>Số tiền bằng chữ:</b> {_esc(money_words(total))}", st["base"]))
    story.append(Spacer(1, 3 * mm))
    valid_days = int(quote.get("valid_days", 15))
    dd = quote.get("delivery_date")
    terms = []
    if dd:
        terms.append(f"Ngày giao hàng dự kiến: <b>{_esc(vn_date(dd))}</b> (tính từ khi khách xác nhận đơn và "
                     "duyệt bản vẽ" + (f" ngày {vn_date(quote['confirm_by'])}" if quote.get("confirm_by") else "")
                     + ").")
    if quote.get("lead_days"):
        terms.append(f"Thời gian thực hiện: {quote['lead_days']} ngày làm việc.")
    terms.append(f"Hiệu lực báo giá: {valid_days} ngày, đến hết ngày "
                 f"{vn_date(qdate + timedelta(days=valid_days))}.")
    terms.append("Thanh toán: " + _esc(quote.get("payment_terms") or
                                       "Tạm ứng 50% khi xác nhận đơn, 50% còn lại khi giao hàng."))
    terms.append("Giá đã bao gồm thiết kế, bản vẽ 2D gửi duyệt, gia công CNC, lắp ráp và kiểm tra trên bảng mạch mẫu.")
    for n in quote.get("notes", []) or []:
        terms.append(_esc(n))
    story.append(Paragraph("<b>Điều kiện thương mại:</b>", st["base"]))
    for t in terms:
        story.append(Paragraph("• " + t, st["small"]))
    story.append(_signatures(["XÁC NHẬN CỦA KHÁCH HÀNG", "NGƯỜI LẬP BÁO GIÁ"], st, W,
                             names=["", quote.get("prepared_by", "")]))
    return _build(path, story, f"Báo giá {code}")


# =================================================================== BẢNG GIA CÔNG
def work_sheet_pdf(db: Any, path: Any, machine_id: Optional[int] = None) -> Path:
    from ..planning.scheduler import WORK_SHEET_HEADERS, work_sheet_data
    from reportlab.platypus import PageBreak
    st = _styles()
    ps = landscape(A4)
    W = _content_width(ps)
    small = ParagraphStyle("ws", parent=st["cell"], fontSize=7.5, leading=9)
    smallc = ParagraphStyle("wsc", parent=small, alignment=TA_CENTER)
    head = ParagraphStyle("wsh", parent=st["head"], fontSize=7.5, leading=9)
    rel = [7, 19, 14, 22, 12, 20, 22, 10, 31, 38, 15, 18, 18, 16]
    cw = [W * r / sum(rel) for r in rel]
    story: list = []
    data = work_sheet_data(db, machine_id)
    for k, blk in enumerate(data):
        if k:
            story.append(PageBreak())
        story += _header(db, st, W, "", None)
        story.append(Paragraph(f"BẢNG THỨ TỰ GIA CÔNG — {_esc(blk['machine']['name'])}", st["title"]))
        story.append(Paragraph(f"Số công việc: {len(blk['rows'])} • Thứ tự thực hiện từ trên xuống • "
                               "Báo tổ trưởng khi phát hiện sai lệch phôi/chương trình", st["subtitle"]))
        story.append(Spacer(1, 3 * mm))
        rows = [[Paragraph(_esc(h), head) for h in WORK_SHEET_HEADERS]]
        styles = [("GRID", (0, 0), (-1, -1), 0.5, GRID), ("BACKGROUND", (0, 0), (-1, 0), BLUE),
                  ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                  ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
                  ("LEFTPADDING", (0, 0), (-1, -1), 2), ("RIGHTPADDING", (0, 0), (-1, -1), 2)]
        for i, r in enumerate(blk["rows"], 1):
            rows.append([Paragraph(_esc(v), smallc if c in (0, 4, 7) else small) for c, v in enumerate(r)])
            if "[ĐANG CHẠY]" in str(r[3]):
                styles.append(("BACKGROUND", (0, i), (-1, i), colors.HexColor("#FFF2CC")))
            elif i % 2 == 0:
                styles.append(("BACKGROUND", (0, i), (-1, i), colors.HexColor("#F3F8FC")))
        if not blk["rows"]:
            rows.append([Paragraph("Không có công việc", small)] + [""] * (len(WORK_SHEET_HEADERS) - 1))
            styles.append(("SPAN", (0, 1), (-1, 1)))
        t = Table(rows, colWidths=cw, repeatRows=1)
        t.setStyle(TableStyle(styles))
        story.append(t)
        story.append(_signatures(["NGƯỜI LẬP BẢNG", "TỔ TRƯỞNG / QUẢN ĐỐC"], st, W))
    if not story:
        story = [Paragraph("Không có máy nào", st["base"])]
    return _build(path, story, "Bảng thứ tự gia công", pagesize=ps)


# =================================================================== tiện ích
def open_file(path: Any) -> bool:
    """Mở file bằng ứng dụng mặc định. Trả False nếu không mở được (không ném lỗi)."""
    p = str(path)
    try:
        if sys.platform == "win32":
            os.startfile(p)  # type: ignore[attr-defined]
            return True
        import shutil
        opener = "open" if sys.platform == "darwin" else "xdg-open"
        if not shutil.which(opener) or not os.path.exists(p):
            return False
        subprocess.Popen([opener, p], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except Exception:
        return False
