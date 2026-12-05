"""Đồng bộ thư viện dao với bảng bù dao (OFFSET) của máy Fanuc.

Máy -> phần mềm: trên máy vào OFFSET, xuất (PUNCH) bảng bù dao ra thẻ nhớ/RS232. Fanuc xuất dạng G10:
    G10 G90 L10 P1 R123.456   (bộ nhớ C: L10 = H hình học, L11 = H mòn, L12 = D hình học, L13 = D mòn)
    G10 G90 L11 P1 R123.456   (bộ nhớ A: chỉ một giá trị / số bù)
Phần mềm -> máy: sinh chương trình G10 nạp bù dao, chạy 1 lần trên máy (MEM / chạy từng khối).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Iterable

from .fanuc import cmt, fmt
from .tooling import ToolInfo

_G10 = re.compile(r"G10(?!\d)(?P<body>[^(]*)", re.I)
_W = re.compile(r"([LPR])\s*([-+]?(?:\d+\.?\d*|\.\d+))", re.I)


@dataclass
class OffsetTable:
    h: dict[int, float]          # số bù -> chiều dài (hình học)
    d: dict[int, float]          # số bù -> bán kính (hình học)
    h_wear: dict[int, float]
    d_wear: dict[int, float]
    memory: str = "C"

    @property
    def empty(self) -> bool:
        return not (self.h or self.d)


def parse_offsets(text: str, memory: str = "C") -> OffsetTable:
    """Đọc file bù dao Fanuc (dạng G10). Bộ nhớ A: G10 L11 (hoặc không có L) là giá trị H."""
    t = OffsetTable({}, {}, {}, {}, memory.upper())
    for raw in text.splitlines():
        line = re.sub(r"\(.*?\)", "", raw)
        m = _G10.search(line)
        if not m:
            continue
        w = {k.upper(): float(v) for k, v in _W.findall(m.group("body"))}
        if "P" not in w or "R" not in w:
            continue
        p, r = int(w["P"]), w["R"]
        L = int(w.get("L", 11 if t.memory == "A" else 10))
        if t.memory == "A":
            t.h[p] = r
            continue
        {10: t.h, 11: t.h_wear, 12: t.d, 13: t.d_wear}.get(L, {})[p] = r
    return t


@dataclass
class OffsetChange:
    t_no: int
    name: str
    field: str            # h_offset / d_offset
    old: float
    new: float

    def text(self) -> str:
        what = "Bù H" if self.field == "h_offset" else "Bù D"
        return f"T{self.t_no} {self.name}: {what} {self.old:g} → {self.new:g}"


def apply_offsets(db, table: OffsetTable, dry_run: bool = False) -> tuple[list[OffsetChange], list[str]]:
    """Cập nhật h_offset / d_offset các dao đang dùng theo số H/D. Trả về (thay đổi, ghi chú).
    D hình học trên máy là bán kính; nếu D chênh với bán kính danh nghĩa > 0.2 mm thì cảnh báo."""
    changes: list[OffsetChange] = []
    notes: list[str] = []
    rows = db.q("SELECT * FROM tools WHERE active=1 ORDER BY t_no")
    used_h, used_d = set(), set()
    now = datetime.now().isoformat(timespec="seconds")
    for r in rows:
        h_no = int(r["h_no"] or 0) or int(r["t_no"])
        d_no = int(r["d_no"] or 0) or int(r["t_no"])
        upd = {}
        if h_no in table.h:
            used_h.add(h_no)
            new = round(table.h[h_no] + table.h_wear.get(h_no, 0.0), 4)
            if abs(new - float(r["h_offset"] or 0)) > 1e-4:
                changes.append(OffsetChange(r["t_no"], r["name"], "h_offset", float(r["h_offset"] or 0), new))
                upd["h_offset"] = new
            if new <= 0:
                notes.append(f"T{r['t_no']}: bù H{h_no} = {new:g} (chưa đo dao trên máy?).")
        else:
            notes.append(f"T{r['t_no']} {r['name']}: không có H{h_no} trong file bù dao.")
        if d_no in table.d:
            used_d.add(d_no)
            new = round(table.d[d_no] + table.d_wear.get(d_no, 0.0), 4)
            if abs(new - float(r["d_offset"] or 0)) > 1e-4:
                changes.append(OffsetChange(r["t_no"], r["name"], "d_offset", float(r["d_offset"] or 0), new))
                upd["d_offset"] = new
            if new and abs(new - float(r["diameter"]) / 2) > 0.2:
                notes.append(f"T{r['t_no']}: bù D{d_no} = {new:g} khác bán kính danh nghĩa "
                             f"{float(r['diameter']) / 2:g} - kiểm tra dao lắp đúng ổ?")
        if upd and not dry_run:
            upd["synced_at"] = now
            db.update("tools", r["id"], **upd)
        elif not dry_run and (h_no in table.h):
            db.update("tools", r["id"], synced_at=now)
    extra_h = sorted(n for n, v in table.h.items() if n not in used_h and v)
    if extra_h:
        notes.append("Số bù H có giá trị trên máy nhưng không gắn với dao nào trong thư viện: "
                     + ", ".join(f"H{n}" for n in extra_h[:20]))
    return changes, notes


def export_g10(tools: Iterable[ToolInfo], memory: str = "C", program_no: int = 9100,
               with_d: bool = True) -> str:
    """Chương trình G10 nạp bù dao từ thư viện lên máy (dao chưa có giá trị H bị bỏ qua)."""
    lines = ["%", f"O{program_no:04d} {cmt('NAP BU DAO TU SMT JIG MANAGER')}",
             cmt(datetime.now().strftime("%Y-%m-%d %H:%M")),
             cmt("KIEM TRA LAI BANG OFFSET SAU KHI CHAY"), "G90"]
    memory = memory.upper()
    for t in tools:
        lines.append(cmt(f"T{t.t_no} {t.name} D{fmt(t.diameter)}"))
        if t.length > 0:
            lines.append(f"G10 L11 P{t.h_no} R{fmt(t.length, 4)}" if memory == "A"
                         else f"G10 L10 P{t.h_no} R{fmt(t.length, 4)}")
        else:
            lines.append(cmt(f"T{t.t_no} CHUA CO GIA TRI H - BO QUA"))
        if with_d and memory != "A":
            lines.append(f"G10 L12 P{t.d_no} R{fmt(t.radius, 4)}")
    lines += ["M30", "%"]
    return "\n".join(lines) + "\n"
