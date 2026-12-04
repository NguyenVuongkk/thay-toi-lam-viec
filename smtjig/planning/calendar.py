"""Lịch làm việc của xưởng (đọc từ bảng settings).

Mô hình: mỗi ngày làm việc có MỘT khung giờ liên tục bắt đầu lúc `work_start_hour`,
dài `work_hours_per_day × shifts_per_day` giờ (tối đa đến 24:00). Ngày làm việc lấy từ
`work_days` (0=Thứ 2 … 6=Chủ nhật), trừ các ngày nghỉ lễ trong `holidays`
(YYYY-MM-DD, cách nhau dấu phẩy/xuống dòng).

Mọi hàm nhận `db` có thể là `Database` hoặc `WorkCalendar` đã dựng sẵn (nhanh hơn khi
gọi nhiều lần trong bộ lập lịch).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Any


@dataclass
class WorkCalendar:
    start_minute: int = 8 * 60          # phút trong ngày bắt đầu làm việc
    minutes_per_day: int = 8 * 60       # số phút làm việc / ngày
    work_days: frozenset = frozenset({0, 1, 2, 3, 4, 5})
    holidays: frozenset = field(default_factory=frozenset)

    # ---------------------------------------------------------- dựng từ DB
    @staticmethod
    def from_db(db: Any) -> "WorkCalendar":
        def f(key: str, default: float) -> float:
            try:
                return float(str(db.get_setting(key, str(default))).replace(",", "."))
            except (TypeError, ValueError):
                return default

        hours = max(0.5, f("work_hours_per_day", 8))
        shifts = max(1, int(f("shifts_per_day", 1)))
        start_h = min(23.0, max(0.0, f("work_start_hour", 8)))
        start_min = int(round(start_h * 60))
        per_day = int(round(min(hours * shifts * 60, 24 * 60 - start_min)))
        wd_raw = str(db.get_setting("work_days", "0,1,2,3,4,5"))
        wd = {int(t) for t in re.findall(r"\d", wd_raw) if 0 <= int(t) <= 6} or {0, 1, 2, 3, 4}
        hol = set()
        for tok in re.split(r"[,;\s]+", str(db.get_setting("holidays", "") or "")):
            tok = tok.strip()
            if not tok:
                continue
            try:
                hol.add(date.fromisoformat(tok[:10]))
            except ValueError:
                pass
        return WorkCalendar(start_min, max(1, per_day), frozenset(wd), frozenset(hol))

    # ---------------------------------------------------------- cơ bản
    def is_work_day(self, d: date) -> bool:
        if isinstance(d, datetime):
            d = d.date()
        return d.weekday() in self.work_days and d not in self.holidays

    def day_start(self, d: date) -> datetime:
        return datetime.combine(d, time()) + timedelta(minutes=self.start_minute)

    def day_end(self, d: date) -> datetime:
        return self.day_start(d) + timedelta(minutes=self.minutes_per_day)

    def _next_work_day(self, d: date) -> date:
        for _ in range(3700):
            d = d + timedelta(days=1)
            if self.is_work_day(d):
                return d
        raise ValueError("Lịch làm việc không có ngày làm việc nào")

    def _prev_work_day(self, d: date) -> date:
        for _ in range(3700):
            d = d - timedelta(days=1)
            if self.is_work_day(d):
                return d
        raise ValueError("Lịch làm việc không có ngày làm việc nào")

    def next_work_moment(self, dt: datetime) -> datetime:
        """Thời điểm làm việc gần nhất ≥ dt (chính dt nếu đang trong giờ làm)."""
        d = dt.date()
        if self.is_work_day(d):
            if dt < self.day_start(d):
                return self.day_start(d)
            if dt < self.day_end(d):
                return dt
        return self.day_start(self._next_work_day(d))

    def add_work_minutes(self, start: datetime, minutes: float) -> datetime:
        t = self.next_work_moment(start)
        remaining = max(0.0, float(minutes))
        while True:
            left = (self.day_end(t.date()) - t).total_seconds() / 60.0
            if remaining <= left + 1e-9:
                return t + timedelta(minutes=remaining)
            remaining -= left
            t = self.day_start(self._next_work_day(t.date()))

    def work_minutes_between(self, a: datetime, b: datetime) -> float:
        """Số phút làm việc trong khoảng [a, b)."""
        if b <= a:
            return 0.0
        total = 0.0
        d = a.date()
        while d <= b.date():
            if self.is_work_day(d):
                s = max(a, self.day_start(d))
                e = min(b, self.day_end(d))
                if e > s:
                    total += (e - s).total_seconds() / 60.0
            d += timedelta(days=1)
        return total

    def add_work_days(self, d: date, n: int) -> date:
        """Ngày làm việc thứ n sau d (n<0: trước d). n=0 trả về d."""
        if isinstance(d, datetime):
            d = d.date()
        step = self._next_work_day if n > 0 else self._prev_work_day
        for _ in range(abs(int(n))):
            d = step(d)
        return d

    def work_days_between(self, d1: date, d2: date) -> int:
        """Số ngày làm việc d với d1 < d ≤ d2 (âm nếu d2 < d1)."""
        if isinstance(d1, datetime):
            d1 = d1.date()
        if isinstance(d2, datetime):
            d2 = d2.date()
        sign = 1
        if d2 < d1:
            d1, d2, sign = d2, d1, -1
        n = 0
        d = d1 + timedelta(days=1)
        while d <= d2:
            if self.is_work_day(d):
                n += 1
            d += timedelta(days=1)
        return sign * n

    def is_work_time(self, dt: datetime, end: bool = False) -> bool:
        """dt có nằm trong khung giờ làm (end=True cho phép đúng giờ tan ca)."""
        d = dt.date()
        if not self.is_work_day(d):
            return False
        return self.day_start(d) <= dt <= self.day_end(d) if end else self.day_start(d) <= dt < self.day_end(d)


def get_calendar(db: Any) -> WorkCalendar:
    return db if isinstance(db, WorkCalendar) else WorkCalendar.from_db(db)


# ------------------------------------------------------------------ API hàm
def next_work_moment(dt: datetime, db: Any) -> datetime:
    return get_calendar(db).next_work_moment(dt)


def add_work_minutes(start: datetime, minutes: float, db: Any) -> datetime:
    return get_calendar(db).add_work_minutes(start, minutes)


def work_minutes_between(a: datetime, b: datetime, db: Any) -> float:
    return get_calendar(db).work_minutes_between(a, b)


def work_days_between(d1: date, d2: date, db: Any) -> int:
    return get_calendar(db).work_days_between(d1, d2)


def add_work_days(d: date, n: int, db: Any) -> date:
    return get_calendar(db).add_work_days(d, n)


def is_work_day(d: date, db: Any) -> bool:
    return get_calendar(db).is_work_day(d)
