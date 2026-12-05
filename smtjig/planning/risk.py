"""Cảnh báo đơn có nguy cơ trễ hạn giao.

Mô phỏng lại lịch máy trong bộ nhớ (đã nhân hệ số giờ thực tế, không ghi DB) để lấy ngày
xong dự kiến của từng đơn, rồi so với hạn giao (ngày hứa giao, nếu chưa có thì ngày khách yêu cầu).

Mức cảnh báo:
  late   — đã quá hạn giao mà chưa giao
  high   — ngày giao dự kiến sau hạn giao
  medium — còn ít ngày dự phòng (≤ late_warn_days ngày làm việc), vật tư về muộn,
           việc đang chạy vượt giờ dự kiến, hoặc đơn chưa duyệt mà sắp tới hạn
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Optional

from ..db import Database
from ..documents.fmt import parse_date

LEVELS = {"late": "ĐÃ TRỄ HẠN", "high": "SẼ TRỄ", "medium": "SÁT HẠN"}
_RANK = {"late": 0, "high": 1, "medium": 2}
OVERRUN = 1.2   # việc đang chạy vượt 120% thời gian dự kiến (đã nhân hệ số) thì cảnh báo


def _sf(db: Database, key: str, default: float) -> float:
    try:
        return float(db.get_setting(key, str(default)))
    except (TypeError, ValueError):
        return default


def late_risks(db: Database, now: Optional[datetime] = None) -> list[dict]:
    from ..orders import OPEN_STATUSES, ORDER_STATUSES
    from .scheduler import _Planner

    now = now or datetime.now()
    today = now.date()
    pl = _Planner(db, now)
    pl.run()
    cal = pl.cal
    buffer_days = int(_sf(db, "qc_buffer_days", 1))
    warn_days = int(_sf(db, "late_warn_days", 2))
    lead_days = int(_sf(db, "plate_lead_days", 3))

    ends: dict[int, datetime] = {}
    overrun: dict[int, list[str]] = {}
    for j in pl.jobs.values():
        if j.id <= 0 or j.status == "done" or j.end is None:
            continue
        if j.order_id not in ends or j.end > ends[j.order_id]:
            ends[j.order_id] = j.end
        if j.status == "running" and j.start and j.est > 0:
            spent = cal.work_minutes_between(j.start, pl.now)
            if spent > j.est * OVERRUN:
                overrun.setdefault(j.order_id, []).append(
                    f"«{j.title}» đã chạy {spent / 60:.1f} giờ, dự kiến {j.est / 60:.1f} giờ")

    rows = db.q(f"""SELECT o.*, c.name AS customer_name FROM orders o LEFT JOIN customers c ON c.id=o.customer_id
                    WHERE o.status IN ({','.join('?' * len(OPEN_STATUSES))})""", OPEN_STATUSES)
    out: list[dict] = []
    for o in rows:
        due = parse_date(o["promised_date"] or o["requested_date"])
        if not due:
            continue
        end = ends.get(o["id"])
        est = cal.add_work_days(end.date(), buffer_days) if end else None
        reasons: list[str] = []
        level: Optional[str] = None
        slack = cal.work_days_between(est or today, due)
        if due < today:
            level = "late"
            reasons.append(f"Quá hạn {(today - due).days} ngày, đang: {ORDER_STATUSES.get(o['status'], o['status'])}")
        if est and est > due:
            level = level or "high"
            reasons.append(f"Dự kiến giao {est:%d/%m/%Y}, trễ {-slack} ngày làm việc so với hạn")
        elif est and slack <= warn_days:
            level = level or "medium"
            reasons.append(f"Chỉ còn {slack} ngày làm việc dự phòng (dự kiến giao {est:%d/%m/%Y})")
        if o["status"] in ("quoting", "design_review") and not end:
            left = cal.work_days_between(today, due)
            if left <= lead_days + buffer_days + warn_days:
                level = level or "medium"
                what = "chưa chốt đơn" if o["status"] == "quoting" else "khách chưa duyệt bản vẽ"
                reasons.append(f"{what.capitalize()}, còn {left} ngày làm việc tới hạn "
                               f"(mua phôi {lead_days} ngày + kiểm tra {buffer_days} ngày)")
        try:
            from ..purchasing.service import material_ready_date
            mr = material_ready_date(db, o["id"])
            if mr and mr > today and cal.work_days_between(mr, due) <= buffer_days:
                level = level or "medium"
                reasons.append(f"Vật tư dự kiến về {mr:%d/%m/%Y}, quá sát hạn giao")
        except Exception:  # noqa: BLE001  (đơn chưa lập vật tư)
            pass
        if overrun.get(o["id"]):
            level = level or "medium"
            reasons += ["Vượt giờ: " + s for s in overrun[o["id"]]]
        if not level:
            continue
        out.append({"id": o["id"], "code": o["code"], "customer_name": o["customer_name"] or "",
                    "status": o["status"], "status_name": ORDER_STATUSES.get(o["status"], o["status"]),
                    "due_date": due, "est_delivery": est, "slack_days": slack if est else None,
                    "level": level, "level_name": LEVELS[level], "reasons": reasons})
    out.sort(key=lambda r: (_RANK[r["level"]], r["due_date"]))
    return out
