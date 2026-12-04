"""Định dạng số tiền / ngày / số lượng / đọc số bằng chữ (tiếng Việt)."""
from __future__ import annotations

from datetime import date, datetime
from typing import Any, Optional


def money(v: Any, suffix: str = " đ") -> str:
    """1234567 -> '1.234.567 đ'."""
    try:
        n = int(round(float(v or 0)))
    except (TypeError, ValueError):
        n = 0
    s = f"{abs(n):,}".replace(",", ".")
    return ("-" if n < 0 else "") + s + suffix


def num(v: Any, decimals: int = 2) -> str:
    """Số lượng: bỏ phần thập phân thừa, dấu thập phân là ','."""
    try:
        f = float(v or 0)
    except (TypeError, ValueError):
        return str(v)
    if abs(f - round(f)) < 1e-9:
        return f"{int(round(f)):,}".replace(",", ".")
    s = f"{f:,.{decimals}f}".rstrip("0").rstrip(".")
    return s.replace(",", "X").replace(".", ",").replace("X", ".")


def parse_dt(v: Any) -> Optional[datetime]:
    if v is None or v == "":
        return None
    if isinstance(v, datetime):
        return v
    if isinstance(v, date):
        return datetime(v.year, v.month, v.day)
    s = str(v).strip()
    try:
        return datetime.fromisoformat(s)
    except ValueError:
        pass
    for fmt in ("%d/%m/%Y %H:%M", "%d/%m/%Y"):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue
    return None


def parse_date(v: Any) -> Optional[date]:
    dt = parse_dt(v)
    return dt.date() if dt else None


def vn_date(v: Any) -> str:
    d = parse_dt(v)
    return d.strftime("%d/%m/%Y") if d else ""


def vn_datetime(v: Any) -> str:
    d = parse_dt(v)
    return d.strftime("%d/%m/%Y %H:%M") if d else ""


def vn_date_long(v: Any) -> str:
    d = parse_dt(v) or datetime.now()
    return f"Ngày {d.day:02d} tháng {d.month:02d} năm {d.year}"


def minutes_text(m: Any) -> str:
    try:
        m = int(round(float(m or 0)))
    except (TypeError, ValueError):
        return ""
    h, mm = divmod(m, 60)
    if h and mm:
        return f"{h} giờ {mm} phút"
    if h:
        return f"{h} giờ"
    return f"{mm} phút"


# ------------------------------------------------------------ đọc số bằng chữ
_DIGITS = ["không", "một", "hai", "ba", "bốn", "năm", "sáu", "bảy", "tám", "chín"]


def _read_triple(n: int, full: bool) -> str:
    h, t, u = n // 100, (n // 10) % 10, n % 10
    words = []
    if full or h:
        words += [_DIGITS[h], "trăm"]
    if t == 0:
        if u and (full or h):
            words.append("linh")
    elif t == 1:
        words.append("mười")
    else:
        words += [_DIGITS[t], "mươi"]
    if u:
        if u == 1 and t >= 2:
            words.append("mốt")
        elif u == 5 and t >= 1:
            words.append("lăm")
        elif u == 4 and t >= 2:
            words.append("tư")
        else:
            words.append(_DIGITS[u])
    return " ".join(words)


def number_to_words(n: Any) -> str:
    """Đọc số nguyên ra chữ tiếng Việt: 1250000 -> 'Một triệu hai trăm năm mươi nghìn'."""
    n = int(round(float(n or 0)))
    if n == 0:
        return "Không"
    neg = n < 0
    n = abs(n)
    units = ["", "nghìn", "triệu", "tỷ"]
    groups = []
    while n:
        groups.append(n % 1000)
        n //= 1000
    parts = []
    for i in range(len(groups) - 1, -1, -1):
        g = groups[i]
        if g == 0:
            continue
        full = i < len(groups) - 1
        # các nhóm ≥ 1 tỷ lặp lại đơn vị "tỷ"
        unit = units[i % 3] if i < 3 else (units[i % 3] + " " + " ".join(["tỷ"] * (i // 3))).strip()
        if i >= 3 and i % 3 == 0:
            unit = " ".join(["tỷ"] * (i // 3))
        parts.append((_read_triple(g, full) + (" " + unit if unit else "")).strip())
    s = " ".join(parts)
    s = s[0].upper() + s[1:]
    return ("Âm " + s[0].lower() + s[1:]) if neg else s


def money_words(v: Any) -> str:
    return number_to_words(v) + " đồng chẵn."
