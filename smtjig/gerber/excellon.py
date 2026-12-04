"""Bộ đọc file khoan Excellon (NC drill).

Hỗ trợ METRIC/INCH (M71/M72), LZ/TZ, số thập phân hoặc định dạng ngầm định
(FMAT / "000.000"), bảng dao T-code, rãnh G85 và rãnh phay G00/M15/G01/M16
(rãnh được quy đổi thành chuỗi lỗ tròn + cảnh báo), phân biệt lỗ mạ / không mạ
theo tên file, thuộc tính X2 (`; #@! TA.AperFunction,NonPlated`, `TF.FileFunction`)
hoặc chú thích Altium `;TYPE=NON_PLATED`.
"""
from __future__ import annotations

import math
import re
from pathlib import Path
from typing import Optional

from smtjig.models import Hole

_NUM = r"[+-]?[\d.]+"


def plated_from_name(name: str) -> Optional[bool]:
    """Đoán lỗ mạ/không mạ từ tên file; None nếu không rõ."""
    n = name.lower().replace(" ", "").replace("-", "").replace("_", "")
    if any(k in n for k in ("npth", "nonplated", "nonplate", "unplated", "notplated")):
        return False
    if re.search(r"(^|[^a-z])np([^a-z]|$)", name.lower()):
        return False
    if "pth" in n or "plated" in n:
        return True
    return None


def looks_like_excellon(text: str) -> bool:
    """Nhận biết nhanh nội dung file khoan."""
    head = text[:20000]
    if "%FS" in head or "%MO" in head:
        return False
    if re.search(r"^\s*M48\s*$", head, re.M):
        return True
    return bool(re.search(r"^\s*T\d+\s*(?:[FSBH][\d.]*)*C[\d.]+", head, re.M)) and \
        bool(re.search(r"^\s*X" + _NUM, head, re.M) or re.search(r"^\s*Y" + _NUM, head, re.M))


class _ExcState:
    def __init__(self, default_plated: bool):
        self.metric = True
        self.zero = ""            # "LZ" (giữ số 0 đầu) / "TZ" (giữ số 0 cuối) / ""
        self.int_d: Optional[int] = None
        self.dec_d: Optional[int] = None
        self.tools: dict[int, tuple[float, bool]] = {}
        self.cur_tool: Optional[int] = None
        self.default_plated = default_plated
        self.pending_plated: Optional[bool] = None
        self.x = 0.0
        self.y = 0.0
        self.incremental = False
        self.route_mode = False
        self.route_down = False
        self.route_pts: list[tuple[float, float]] = []

    def digits(self) -> tuple[int, int]:
        if self.int_d is not None and self.dec_d is not None:
            return self.int_d, self.dec_d
        return (3, 3) if self.metric else (2, 4)

    def num(self, s: str) -> float:
        if "." in s:
            v = float(s)
        else:
            neg = s.startswith("-")
            d = s.lstrip("+-")
            ints, decs = self.digits()
            if self.zero == "LZ":               # có số 0 đầu => bỏ số 0 cuối
                d = d.ljust(ints + decs, "0")
            v = int(d or "0") / 10 ** decs
            if neg:
                v = -v
        return v * (1.0 if self.metric else 25.4)


def _attr_plated(comment: str) -> Optional[bool]:
    c = comment.replace(" ", "").lower()
    if "nonplated" in c or "non_plated" in c or "npth" in c:
        return False
    if "plated" in c or "pth" in c:
        return True
    return None


def parse_excellon_text(text: str, name: str = "", warnings: Optional[list[str]] = None,
                        default_plated: Optional[bool] = None) -> list[Hole]:
    """Phân tích nội dung Excellon. `default_plated`: ép trạng thái mạ mặc định
    (ví dụ theo vai trò file đã nhận diện); None = tự đoán."""
    warns = warnings if warnings is not None else []
    if default_plated is None:
        default_plated = plated_from_name(name)
    file_default = True if default_plated is None else default_plated
    # thuộc tính cấp file
    m = re.search(r"TF\.FileFunction,([^\r\n]*)", text)
    if m and default_plated is None:
        a = _attr_plated(m.group(1))
        if a is not None:
            file_default = a
    st = _ExcState(file_default)
    holes: list[Hole] = []
    slot_count = 0
    warned: set[str] = set()

    def warn(msg: str) -> None:
        if msg not in warned:
            warned.add(msg)
            warns.append(msg)

    def tool_d() -> tuple[float, bool]:
        if st.cur_tool is None or st.cur_tool not in st.tools:
            if st.cur_tool is not None:
                warn(f"{name}: dao T{st.cur_tool} không có đường kính, mặc định 1.0 mm")
            return 1.0, st.default_plated
        return st.tools[st.cur_tool]

    def add_slot(x0, y0, x1, y1) -> None:
        nonlocal slot_count
        d, pl = tool_d()
        L = math.hypot(x1 - x0, y1 - y0)
        n = max(1, int(math.ceil(L / max(d * 0.5, 0.05))))
        for k in range(n + 1):
            holes.append(Hole(x0 + (x1 - x0) * k / n, y0 + (y1 - y0) * k / n, d, pl))
        slot_count += 1

    def read_xy(s: str) -> bool:
        mx = re.search(r"X(" + _NUM + ")", s)
        my = re.search(r"Y(" + _NUM + ")", s)
        if not mx and not my:
            return False
        if mx:
            v = st.num(mx.group(1))
            st.x = st.x + v if st.incremental else v
        if my:
            v = st.num(my.group(1))
            st.y = st.y + v if st.incremental else v
        return True

    in_header = False
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith(";"):
            c = line[1:]
            if "TA.AperFunction" in c:
                st.pending_plated = _attr_plated(c.split("AperFunction", 1)[1])
            elif "TYPE=" in c.upper().replace(" ", ""):
                a = _attr_plated(c.upper().split("TYPE=", 1)[1])
                if a is not None:
                    st.default_plated = a
            # định dạng trong chú thích: ";FILE_FORMAT=2:4" (Altium)
            mf = re.search(r"FILE_FORMAT\s*=\s*(\d)\s*:\s*(\d)", c, re.I)
            if mf:
                st.int_d, st.dec_d = int(mf.group(1)), int(mf.group(2))
            continue
        u = line.upper()
        try:
            if u.startswith(("METRIC", "INCH")):
                st.metric = u.startswith("METRIC")
                if ",LZ" in u:
                    st.zero = "LZ"
                elif ",TZ" in u:
                    st.zero = "TZ"
                mf = re.search(r"(0+)\.(0+)", u)
                if mf:
                    st.int_d, st.dec_d = len(mf.group(1)), len(mf.group(2))
                continue
            if u in ("M71",) or u.startswith("M71"):
                st.metric = True
                continue
            if u in ("M72",) or u.startswith("M72"):
                st.metric = False
                continue
            if u.startswith("FMAT"):
                continue
            if u.startswith("M48"):
                in_header = True
                continue
            if u == "%" or u.startswith("M95"):
                in_header = False
                continue
            if u.startswith(("M48", "M95", "M30", "M00", "M02", "%", "VER", "ICI", "DETECT",
                             "ATC", "FMAT", "G93", "M47")):
                if u.startswith("M30") or u.startswith("M00"):
                    break
                continue
            if u.startswith("G90"):
                st.incremental = False
                continue
            if u.startswith("G91"):
                st.incremental = True
                continue
            # định nghĩa / chọn dao
            mt = re.match(r"^T(\d+)(.*)$", u)
            if mt:
                tno = int(mt.group(1))
                rest = mt.group(2)
                mc = re.search(r"C([\d.]+)", rest)
                if mc:
                    d = float(mc.group(1)) * (1.0 if st.metric else 25.4)
                    pl = st.pending_plated if st.pending_plated is not None else st.default_plated
                    st.tools[tno] = (d, pl)
                    st.pending_plated = None
                    # định nghĩa dao trong thân chương trình cũng chọn dao luôn
                    if not in_header:
                        st.cur_tool = tno
                else:
                    st.cur_tool = tno if tno != 0 else None
                xy = re.search(r"[XY]", rest)
                if xy and st.cur_tool is not None and not mc:
                    if read_xy(rest):
                        d, pl = tool_d()
                        holes.append(Hole(st.x, st.y, d, pl))
                continue
            if u.startswith("G00") or u.startswith("G0X") or u.startswith("G0Y"):
                st.route_mode = True
                read_xy(u[3:] if u.startswith("G00") else u[2:])
                st.route_pts = [(st.x, st.y)]
                continue
            if u.startswith("M15"):
                st.route_down = True
                st.route_pts = [(st.x, st.y)]
                continue
            if u.startswith("M16") or u.startswith("M17"):
                if st.route_down and len(st.route_pts) >= 2:
                    pts = st.route_pts
                    for a, b in zip(pts, pts[1:]):
                        add_slot(a[0], a[1], b[0], b[1])
                st.route_down = False
                st.route_pts = []
                continue
            if st.route_mode and (u.startswith("G01") or u.startswith("G02") or u.startswith("G03")):
                read_xy(u[3:])
                if st.route_down:
                    st.route_pts.append((st.x, st.y))
                continue
            if u.startswith("G05") or u.startswith("G81"):
                st.route_mode = False
                continue
            if "G85" in u:
                a, b = u.split("G85", 1)
                read_xy(a)
                x0, y0 = st.x, st.y
                read_xy(b)
                add_slot(x0, y0, st.x, st.y)
                continue
            if u.startswith(("X", "Y")):
                if read_xy(u):
                    if st.route_mode:
                        if st.route_down:
                            st.route_pts.append((st.x, st.y))
                        else:
                            st.route_pts = [(st.x, st.y)]
                    else:
                        if st.cur_tool is None and not st.tools:
                            warn(f"{name}: tọa độ khoan trước khi chọn dao")
                        d, pl = tool_d()
                        holes.append(Hole(st.x, st.y, d, pl))
                continue
            if u.startswith("R") and re.match(r"^R\d+", u):
                warn(f"{name}: lệnh lặp R chưa hỗ trợ, bỏ qua")
                continue
        except Exception as e:  # noqa: BLE001
            warn(f"{name}: lỗi dòng '{line[:30]}': {e}")
    if slot_count:
        warn(f"{name}: có {slot_count} rãnh (slot) — đã quy đổi thành chuỗi lỗ tròn, cần kiểm tra lại")
    if not holes and text.strip():
        warn(f"{name}: không tìm thấy lỗ khoan nào")
    return holes


def parse_excellon(path: Path | str, warnings: Optional[list[str]] = None,
                   default_plated: Optional[bool] = None) -> list[Hole]:
    """Đọc file Excellon từ đĩa, trả list[Hole] (mm, gốc tọa độ của file)."""
    path = Path(path)
    try:
        text = path.read_bytes().decode("utf-8", errors="replace")
    except OSError as e:
        if warnings is not None:
            warnings.append(f"Không đọc được {path.name}: {e}")
        return []
    return parse_excellon_text(text, path.name, warnings, default_plated)
