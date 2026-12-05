"""Giờ máy thực tế so với dự kiến + tự chỉnh hệ số thời gian cho báo giá và lịch máy.

- `est_minutes` của production_jobs luôn là số GỐC từ CAM/thiết kế (không nhân hệ số),
  nên tỉ lệ thực tế/dự kiến không bị vòng lặp tự khuếch đại.
- Hệ số = tổng phút thực tế / tổng phút dự kiến của N việc gần nhất (có số thực tế),
  giới hạn 0.5..3, chỉ áp dụng khi đủ số mẫu tối thiểu.
- Hệ số được dùng ở: báo giá (chi phí gia công/lắp ráp) và xếp lịch máy (thời lượng việc).
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from ..db import Database, now_str
from ..documents.fmt import parse_dt
from .calendar import get_calendar

KINDS = {"machining": "Gia công CNC", "assembly": "Lắp ráp"}
FACTOR_MIN, FACTOR_MAX = 0.5, 3.0


def _f(db: Database, key: str, default: float) -> float:
    try:
        return float(db.get_setting(key, str(default)))
    except (TypeError, ValueError):
        return default


def time_factor(db: Database, kind: str) -> float:
    """Hệ số đang áp dụng cho loại việc (machining/assembly). Loại khác (qc) = 1."""
    if kind not in KINDS:
        return 1.0
    return min(FACTOR_MAX, max(FACTOR_MIN, _f(db, f"time_factor_{kind}", 1.0)))


def measured_minutes(db: Database, started_at: Optional[str], finished_at: Optional[str]) -> Optional[float]:
    """Phút làm việc (theo lịch xưởng) giữa lúc bấm Bắt đầu và Hoàn thành."""
    a, b = parse_dt(started_at), parse_dt(finished_at)
    if not a or not b or b <= a:
        return None
    return round(get_calendar(db).work_minutes_between(a, b), 1)


def record_actual(db: Database, job_id: int, minutes: float) -> None:
    """Ghi/sửa giờ thực tế (phút, cho cả việc) rồi tự chỉnh hệ số nếu bật."""
    if minutes is None or minutes <= 0:
        raise ValueError("Thời gian thực tế phải lớn hơn 0")
    j = db.q1("SELECT kind, title, order_id FROM production_jobs WHERE id=?", (job_id,))
    if not j:
        raise KeyError(f"Không tìm thấy công việc id={job_id}")
    db.update("production_jobs", job_id, actual_minutes=round(float(minutes), 1))
    db.insert("order_history", order_id=j["order_id"], at=now_str(),
              event=f"Giờ thực tế «{j['title']}»: {minutes / 60:.2f} giờ")
    if db.get_setting("auto_calibrate", "1") == "1":
        calibrate(db)


def samples(db: Database, kind: str, limit: Optional[int] = None) -> list[dict]:
    limit = limit or int(_f(db, "calibrate_window", 30))
    rows = db.q("""SELECT j.id, j.title, j.qty, j.est_minutes, j.actual_minutes, j.finished_at, j.material,
                          o.code AS order_code, m.name AS machine
                   FROM production_jobs j JOIN orders o ON o.id=j.order_id
                   LEFT JOIN machines m ON m.id=j.machine_id
                   WHERE j.kind=? AND j.status='done' AND j.actual_minutes > 0 AND j.est_minutes > 0
                   ORDER BY j.finished_at DESC, j.id DESC LIMIT ?""", (kind, limit))
    out = []
    for r in rows:
        d = dict(r)
        d["ratio"] = round(d["actual_minutes"] / d["est_minutes"], 2)
        d["diff_minutes"] = round(d["actual_minutes"] - d["est_minutes"], 1)
        out.append(d)
    return out


def accuracy(db: Database) -> dict[str, dict]:
    """Thống kê theo loại việc: số mẫu, tổng dự kiến/thực tế, tỉ lệ đo được, hệ số đang dùng."""
    res = {}
    for kind, name in KINDS.items():
        s = samples(db, kind)
        est = sum(x["est_minutes"] for x in s)
        act = sum(x["actual_minutes"] for x in s)
        res[kind] = {"name": name, "count": len(s), "est_minutes": round(est, 1), "actual_minutes": round(act, 1),
                     "ratio": round(act / est, 3) if est else None, "factor": time_factor(db, kind),
                     "min_samples": int(_f(db, "calibrate_min_samples", 3))}
    return res


def calibrate(db: Database) -> dict[str, float]:
    """Tính lại hệ số từ số liệu thực tế. Chỉ đổi khi đủ mẫu. Trả về {kind: hệ số mới}."""
    changed: dict[str, float] = {}
    for kind, st in accuracy(db).items():
        if st["ratio"] is None or st["count"] < st["min_samples"]:
            continue
        new = round(min(FACTOR_MAX, max(FACTOR_MIN, st["ratio"])), 3)
        if abs(new - st["factor"]) >= 0.001:
            db.set_setting(f"time_factor_{kind}", f"{new:g}")
            db.set_setting(f"time_factor_{kind}_at", datetime.now().strftime("%Y-%m-%d %H:%M"))
            changed[kind] = new
    return changed


def order_actuals(db: Database, order_id: int) -> list[dict]:
    """Bảng so sánh dự kiến / thực tế từng việc của một đơn."""
    rows = db.q("""SELECT id, kind, title, qty, status, est_minutes, actual_minutes, started_at, finished_at
                   FROM production_jobs WHERE order_id=? ORDER BY id""", (order_id,))
    out = []
    for r in rows:
        d = dict(r)
        d["ratio"] = (round(d["actual_minutes"] / d["est_minutes"], 2)
                      if d["actual_minutes"] and d["est_minutes"] else None)
        out.append(d)
    return out
