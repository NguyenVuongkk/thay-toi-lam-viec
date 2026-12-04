"""Thống kê: đơn hàng theo trạng thái, doanh thu/chi phí/lợi nhuận theo tháng, khách hàng, máy."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from ..db import Database
from ..models import ORDER_STATUSES, JIG_TYPES
from ..documents.fmt import parse_date, parse_dt
from ..planning.calendar import get_calendar

MONTHS = [f"T{m}" for m in range(1, 13)]
COST_CATEGORIES = {
    "material": "Vật liệu", "purchase": "Mua hàng", "labor": "Nhân công", "electricity": "Điện",
    "tooling": "Dao cụ", "rent": "Mặt bằng", "other": "Khác",
}
OPEN_STATUSES = ("quoting", "design_review", "machining", "assembly", "waiting_delivery")


def _year_rows(db: Database, sql: str, year: int) -> list:
    return db.q(sql, (f"{int(year):04d}",))


def order_counts_by_status(db: Database) -> dict:
    """{status: count} cho mọi trạng thái (0 nếu không có)."""
    res = {k: 0 for k in ORDER_STATUSES}
    for r in db.q("SELECT status, COUNT(*) n FROM orders GROUP BY status"):
        res[r["status"]] = r["n"]
    return res


def monthly_revenue(db: Database, year: int) -> list[float]:
    """Doanh thu ghi nhận khi giao hàng: qty giao × đơn giá, theo tháng giao."""
    out = [0.0] * 12
    for r in _year_rows(db, """SELECT CAST(substr(d.delivered_at,6,2) AS INTEGER) m,
                                      SUM(d.qty * COALESCE(o.unit_price,0)) v
                               FROM deliveries d JOIN orders o ON o.id=d.order_id
                               WHERE substr(d.delivered_at,1,4)=? GROUP BY m""", year):
        if r["m"] and 1 <= r["m"] <= 12:
            out[r["m"] - 1] = float(r["v"] or 0)
    return out


def monthly_payments(db: Database, year: int) -> list[float]:
    out = [0.0] * 12
    for r in _year_rows(db, """SELECT CAST(substr(paid_at,6,2) AS INTEGER) m, SUM(amount) v FROM payments
                               WHERE substr(paid_at,1,4)=? GROUP BY m""", year):
        if r["m"] and 1 <= r["m"] <= 12:
            out[r["m"] - 1] = float(r["v"] or 0)
    return out


def monthly_costs(db: Database, year: int) -> dict[str, list[float]]:
    out: dict[str, list[float]] = {}
    for r in _year_rows(db, """SELECT category, CAST(substr(spent_at,6,2) AS INTEGER) m, SUM(amount) v
                               FROM expenses WHERE substr(spent_at,1,4)=? GROUP BY category, m""", year):
        if r["m"] and 1 <= r["m"] <= 12:
            out.setdefault(r["category"], [0.0] * 12)[r["m"] - 1] = float(r["v"] or 0)
    return out


def monthly_total_costs(db: Database, year: int) -> list[float]:
    tot = [0.0] * 12
    for vals in monthly_costs(db, year).values():
        tot = [a + b for a, b in zip(tot, vals)]
    return tot


def monthly_profit(db: Database, year: int) -> list[float]:
    rev = monthly_revenue(db, year)
    cost = monthly_total_costs(db, year)
    return [r - c for r, c in zip(rev, cost)]


def top_customers(db: Database, year: int, n: int = 5) -> list[dict]:
    rows = _year_rows(db, """SELECT c.id, c.name, SUM(d.qty * COALESCE(o.unit_price,0)) revenue,
                                    COUNT(DISTINCT o.id) orders, SUM(d.qty) qty
                             FROM deliveries d JOIN orders o ON o.id=d.order_id
                             JOIN customers c ON c.id=o.customer_id
                             WHERE substr(d.delivered_at,1,4)=?
                             GROUP BY c.id ORDER BY revenue DESC, c.name LIMIT """ + str(int(n)), year)
    return [{"customer_id": r["id"], "name": r["name"], "revenue": float(r["revenue"] or 0),
             "orders": r["orders"], "qty": r["qty"]} for r in rows]


def orders_overdue(db: Database, today: date | None = None) -> list[dict]:
    """Đơn chưa giao (chưa hủy) đã quá hạn hứa giao (hoặc ngày khách yêu cầu nếu chưa hứa)."""
    today = today or date.today()
    rows = db.q(f"""SELECT o.*, c.name AS customer_name FROM orders o LEFT JOIN customers c ON c.id=o.customer_id
                    WHERE o.status IN ({','.join('?' * len(OPEN_STATUSES))})""", OPEN_STATUSES)
    out = []
    for r in rows:
        due = parse_date(r["promised_date"] or r["requested_date"])
        if due and due < today:
            out.append({"id": r["id"], "code": r["code"], "customer_name": r["customer_name"],
                        "status": r["status"], "status_name": ORDER_STATUSES.get(r["status"], r["status"]),
                        "jig_type_name": JIG_TYPES.get(r["jig_type"], r["jig_type"]),
                        "due_date": due, "days_late": (today - due).days})
    out.sort(key=lambda d: -d["days_late"])
    return out


def machine_utilization(db: Database, days: int = 30, now: datetime | None = None) -> list[dict]:
    """Tỷ lệ sử dụng máy trong `days` ngày gần nhất = phút chạy thực tế / phút làm việc khả dụng."""
    cal = get_calendar(db)
    now = now or datetime.now()
    start = now - timedelta(days=days)
    avail = cal.work_minutes_between(start, now)
    out = []
    for m in db.q("SELECT * FROM machines WHERE active=1 ORDER BY id"):
        busy = 0.0
        n = 0
        for j in db.q("""SELECT * FROM production_jobs WHERE machine_id=? AND status IN ('done','running')
                         AND started_at IS NOT NULL""", (m["id"],)):
            s = parse_dt(j["started_at"])
            e = parse_dt(j["finished_at"]) if j["status"] == "done" else now
            if not s or not e:
                continue
            s, e = max(s, start), min(e, now)
            if e > s:
                busy += cal.work_minutes_between(s, e)
                n += 1
        out.append({"machine_id": m["id"], "name": m["name"], "kind": m["kind"], "busy_minutes": round(busy, 1),
                    "available_minutes": round(avail, 1), "jobs": n,
                    "utilization": round(100.0 * busy / avail, 1) if avail else 0.0})
    return out


def year_summary(db: Database, year: int) -> dict:
    rev, pay, cost = monthly_revenue(db, year), monthly_payments(db, year), monthly_total_costs(db, year)
    return {"revenue": sum(rev), "payments": sum(pay), "costs": sum(cost), "profit": sum(rev) - sum(cost)}


# ------------------------------------------------------------------ biểu đồ
def _setup_mpl():
    import matplotlib
    matplotlib.use("Agg", force=False)
    import matplotlib.pyplot as plt
    from matplotlib import font_manager
    names = {f.name for f in font_manager.fontManager.ttflist}
    fam = [n for n in ("Arial", "Tahoma", "Segoe UI", "DejaVu Sans") if n in names] or ["DejaVu Sans"]
    plt.rcParams["font.family"] = fam
    plt.rcParams["axes.unicode_minus"] = False
    return plt


def _short_money(v: float, _pos: Any = None) -> str:
    a = abs(v)
    if a >= 1e9:
        return f"{v / 1e9:.1f} tỷ".replace(".", ",")
    if a >= 1e6:
        return f"{v / 1e6:.0f} tr"
    if a >= 1e3:
        return f"{v / 1e3:.0f} k"
    return f"{v:.0f}"


def chart_png(db: Database, year: int, path: Any) -> Path:
    """Biểu đồ cột doanh thu vs chi phí + đường lợi nhuận theo tháng."""
    plt = _setup_mpl()
    from matplotlib.ticker import FuncFormatter
    import numpy as np
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    rev = monthly_revenue(db, year)
    cost = monthly_total_costs(db, year)
    prof = [r - c for r, c in zip(rev, cost)]
    x = np.arange(12)
    w = 0.38
    fig, ax = plt.subplots(figsize=(10, 5), dpi=120)
    ax.bar(x - w / 2, rev, w, label="Doanh thu", color="#2E75B6")
    ax.bar(x + w / 2, cost, w, label="Chi phí", color="#ED7D31")
    ax.plot(x, prof, marker="o", color="#2F9E44", linewidth=2, label="Lợi nhuận")
    ax.axhline(0, color="#999999", linewidth=0.8)
    ax.set_xticks(x)
    ax.set_xticklabels([f"Tháng {m}" for m in range(1, 13)], rotation=0, fontsize=8)
    ax.yaxis.set_major_formatter(FuncFormatter(_short_money))
    ax.set_ylabel("VND")
    ax.set_title(f"Doanh thu – Chi phí – Lợi nhuận năm {year}", fontsize=13, fontweight="bold")
    ax.grid(axis="y", alpha=0.3)
    ax.spines[["top", "right"]].set_visible(False)
    ax.legend(loc="upper left", frameon=False)
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)
    return path


# ------------------------------------------------------------------ Excel
def export_report_xlsx(db: Database, year: int, path: Any, include_chart: bool = True) -> Path:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    wb = Workbook()
    thin = Side(style="thin", color="A0A0A0")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    hfill = PatternFill("solid", fgColor="1F4E78")
    tfill = PatternFill("solid", fgColor="DDEBF7")
    money_fmt = '#,##0" đ"'

    def table(ws, top: int, headers: list[str], rows: list[list], money_cols: set[int] = frozenset(),
              total: bool = False, widths: list[int] | None = None):
        for c, h in enumerate(headers, 1):
            cell = ws.cell(row=top, column=c, value=h)
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = hfill
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            cell.border = border
        for i, r in enumerate(rows, top + 1):
            for c, v in enumerate(r, 1):
                cell = ws.cell(row=i, column=c, value=v)
                cell.border = border
                if c in money_cols:
                    cell.number_format = money_fmt
                if total and i == top + len(rows):
                    cell.font = Font(bold=True)
                    cell.fill = tfill
        for c, wdt in enumerate(widths or [], 1):
            ws.column_dimensions[get_column_letter(c)].width = wdt

    def title(ws, text: str):
        ws["A1"] = db.get_setting("company_name")
        ws["A1"].font = Font(bold=True, color="1F4E78")
        ws["A2"] = text
        ws["A2"].font = Font(bold=True, size=14)

    # --- Tổng hợp theo tháng
    ws = wb.active
    ws.title = "Tổng hợp"
    title(ws, f"BÁO CÁO KẾT QUẢ KINH DOANH NĂM {year}")
    rev, pay = monthly_revenue(db, year), monthly_payments(db, year)
    costs = monthly_costs(db, year)
    cats = sorted(costs, key=lambda k: list(COST_CATEGORIES).index(k) if k in COST_CATEGORIES else 99)
    tot_cost = monthly_total_costs(db, year)
    headers = ["Tháng", "Doanh thu", "Thu tiền"] + [f"CP {COST_CATEGORIES.get(c, c)}" for c in cats] + \
              ["Tổng chi phí", "Lợi nhuận"]
    rows = []
    for m in range(12):
        rows.append([f"Tháng {m + 1}", rev[m], pay[m]] + [costs[c][m] for c in cats] +
                    [tot_cost[m], rev[m] - tot_cost[m]])
    rows.append(["Cả năm", sum(rev), sum(pay)] + [sum(costs[c]) for c in cats] +
                [sum(tot_cost), sum(rev) - sum(tot_cost)])
    table(ws, 4, headers, rows, money_cols=set(range(2, len(headers) + 1)), total=True,
          widths=[12] + [16] * (len(headers) - 1))
    if include_chart:
        try:
            from openpyxl.drawing.image import Image as XLImage
            png = path.with_suffix(".chart.png")
            chart_png(db, year, png)
            img = XLImage(str(png))
            img.width, img.height = 800, 400
            ws.add_image(img, f"A{4 + len(rows) + 3}")
        except Exception:
            pass

    # --- Trạng thái đơn
    ws2 = wb.create_sheet("Trạng thái đơn")
    title(ws2, "SỐ ĐƠN HÀNG THEO TRẠNG THÁI")
    cnt = order_counts_by_status(db)
    rows2 = [[ORDER_STATUSES[k], v] for k, v in cnt.items()] + [["Tổng", sum(cnt.values())]]
    table(ws2, 4, ["Trạng thái", "Số đơn"], rows2, total=True, widths=[24, 12])

    # --- Khách hàng
    ws3 = wb.create_sheet("Khách hàng")
    title(ws3, f"KHÁCH HÀNG DOANH THU CAO NHẤT NĂM {year}")
    tc = top_customers(db, year, 20)
    table(ws3, 4, ["STT", "Khách hàng", "Số đơn", "Số bộ giao", "Doanh thu"],
          [[i, c["name"], c["orders"], c["qty"], c["revenue"]] for i, c in enumerate(tc, 1)],
          money_cols={5}, widths=[6, 36, 10, 12, 18])

    # --- Đơn trễ hạn
    ws4 = wb.create_sheet("Đơn trễ hạn")
    title(ws4, "ĐƠN HÀNG ĐANG TRỄ HẠN")
    od = orders_overdue(db)
    table(ws4, 4, ["Mã đơn", "Khách hàng", "Loại jig", "Trạng thái", "Hạn giao", "Số ngày trễ"],
          [[o["code"], o["customer_name"], o["jig_type_name"], o["status_name"], o["due_date"].strftime("%d/%m/%Y"),
            o["days_late"]] for o in od], widths=[16, 30, 26, 18, 12, 12])

    # --- Máy
    ws5 = wb.create_sheet("Hiệu suất máy")
    title(ws5, "HIỆU SUẤT SỬ DỤNG MÁY 30 NGÀY GẦN NHẤT")
    mu = machine_utilization(db, 30)
    table(ws5, 4, ["Máy", "Loại", "Số job", "Phút chạy", "Phút khả dụng", "Tỷ lệ (%)"],
          [[m["name"], m["kind"], m["jobs"], m["busy_minutes"], m["available_minutes"], m["utilization"]]
           for m in mu], widths=[18, 12, 10, 12, 14, 10])

    for w in wb.worksheets:
        w.page_setup.orientation = "landscape"
        w.page_setup.paperSize = w.PAPERSIZE_A4
        w.sheet_properties.pageSetUpPr.fitToPage = True
        w.page_setup.fitToHeight = 0
    wb.save(path)
    if include_chart:
        try:
            path.with_suffix(".chart.png").unlink()
        except OSError:
            pass
    return path
