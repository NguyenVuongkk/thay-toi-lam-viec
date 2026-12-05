"""Hậu xử lý G-code Fanuc (tương thích Mitsubishi) + ước lượng thời gian + backplot.

Định dạng chương trình (1 chương trình / 1 lần gá):
    %
    O1000 (PARTNO TOP)
    (... header: vật liệu, phôi, gốc phôi, dao T/H/D ...)
    G21 G17 G40 G49 G80 G90
    T1 M06 / G54 G90 G00 X.. Y.. S.. M03 / G43 H1 Z50. / M07|M08 / ... / G80 / M09 / G91 G28 Z0. / G90
    M05 / G91 G28 Y0. / M30
    %
Comment trong ngoặc chỉ dùng ASCII in hoa (Fanuc không đọc được tiếng Việt có dấu).
"""
from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Optional

from ..models import CamProgram, Feature, JigPart
from .toolpath import (Arc, CamContext, CamOptions, Comment, Cycle, Feed, Rapid, SafetyError,
                       Segment, mirror_feature, order_segments, plan_feature)
from .tooling import ToolInfo, load_machine, load_material, load_tools

RAPID_FEED = 10000.0           # mm/phút, dùng cho ước lượng thời gian
TOOL_CHANGE_MIN = 0.15         # phút / lần thay dao
REAL_FACTOR = 1.15             # hệ số thực tế
SETUP_MIN = 15.0               # phút / lần gá
NEW_TOOL_MIN = 5.0             # phút / dao mới (đo dao, kiểm tra)
AIR_BLAST_MATERIALS = ("durostone", "fr4", "bakelite")


# ------------------------------------------------------------------ định dạng
def ascii_text(s: str, max_len: int = 70) -> str:
    """Chuỗi -> ASCII in hoa không dấu, bỏ ký tự cấm trong comment Fanuc ( ) % ; #."""
    s = (s or "").replace("đ", "d").replace("Đ", "D").replace("°", " DEG").replace("Ø", "D").replace("ø", "D")
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = s.encode("ascii", "ignore").decode("ascii").upper()
    s = re.sub(r"[^A-Z0-9 .,:_/+\-*=]", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s[:max_len].rstrip()


def cmt(s: str) -> str:
    return f"({ascii_text(s)})"


def fmt(v: float, digits: int = 3) -> str:
    """Số Fanuc có dấu chấm thập phân: 10 -> '10.', 10.1254 -> '10.125', -0.0001 -> '0.'."""
    v = round(float(v), digits)
    if abs(v) < 0.5 * 10 ** -digits:
        v = 0.0
    s = f"{v:.{digits}f}"
    s = s.rstrip("0") if "." in s else s + "."
    if s.startswith("-") and float(s) == 0:
        s = s[1:]
    return s


@dataclass
class PostConfig:
    """Tùy chọn hậu xử lý Fanuc. Chỉnh trong Cài đặt > Post Fanuc theo kết quả chạy thử máy thật."""
    line_numbers: bool = False
    n_step: int = 10
    decimal: str = "point"            # point: Z50.  / full: Z50.0
    home: str = "G28"                 # G28 / G53
    m01: bool = True
    preselect: bool = False
    end_y_home: bool = True
    end_code: str = "M30"
    safe_line: str = "G21 G17 G40 G49 G80 G90"
    version: str = "1"

    @classmethod
    def from_db(cls, db) -> "PostConfig":
        if db is None:
            return cls()

        def g(k: str, d: str) -> str:
            return (db.get_setting(k, d) or d).strip()

        def b(k: str, d: str) -> bool:
            return g(k, d) in ("1", "true", "True", "yes")
        try:
            n_step = max(1, int(float(g("post_n_step", "10"))))
        except ValueError:
            n_step = 10
        return cls(line_numbers=b("post_line_numbers", "0"), n_step=n_step,
                   decimal=g("post_decimal", "point"), home=g("post_home", "G28").upper(),
                   m01=b("post_m01", "1"), preselect=b("post_preselect", "0"),
                   end_y_home=b("post_end_y_home", "1"), end_code=g("post_end_code", "M30").upper(),
                   safe_line=g("post_safe_line", "G21 G17 G40 G49 G80 G90").upper(),
                   version=g("post_version", "1"))

    def home_z(self) -> list[str]:
        return ["G53 G00 Z0."] if self.home == "G53" else ["G91 G28 Z0.", "G90"]

    def home_y(self) -> list[str]:
        return ["G53 G00 Y0."] if self.home == "G53" else ["G91 G28 Y0.", "G90"]


_DEC_POINT = re.compile(r"(?<=[XYZRIJKQF])(-?\d+)\.(?!\d)")


def apply_post_format(gcode: str, post: PostConfig) -> str:
    """Định dạng cuối: kiểu số thập phân, đánh số dòng N (bỏ qua %, O, dòng chỉ có comment)."""
    out = []
    n = 0
    for line in gcode.splitlines():
        if post.decimal == "full" and not line.startswith("("):
            head, sep, tail = line.partition("(")
            line = _DEC_POINT.sub(r"\1.0", head) + sep + tail
        if post.line_numbers and line and line[0] not in "%O(":
            n += post.n_step
            if n > 99999:
                n = post.n_step
            line = f"N{n} {line}"
        out.append(line)
    return "\n".join(out) + ("\n" if gcode.endswith("\n") else "")


def coolant_code(material: str, opts: CamOptions) -> str:
    if opts.coolant:
        return opts.coolant
    return "M07" if (material or "").strip().lower() in AIR_BLAST_MATERIALS else "M08"


def safe_name(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "_", ascii_text(s, 40)).strip("_") or "PART"


# ------------------------------------------------------------------ bộ ghi G-code
class _Writer:
    def __init__(self, opts: CamOptions):
        self.o = opts
        self.lines: list[str] = []
        self.x: Optional[float] = None
        self.y: Optional[float] = None
        self.z: Optional[float] = None
        self.motion: Optional[str] = None
        self.feed: Optional[float] = None
        self.cycle_key: Optional[tuple] = None
        self.minutes = 0.0
        self.min_z = 0.0

    def emit(self, s: str) -> None:
        self.lines.append(s)

    def reset_modal(self) -> None:
        self.motion = None
        self.feed = None

    def _t(self, dist: float, f: float) -> None:
        if f > 0:
            self.minutes += dist / f

    def _dist(self, x, y, z) -> float:
        x0 = self.x if self.x is not None else x
        y0 = self.y if self.y is not None else y
        z0 = self.z if self.z is not None else z
        return math.sqrt((x - x0) ** 2 + (y - y0) ** 2 + (z - z0) ** 2)

    def end_cycle(self) -> None:
        if self.cycle_key is not None:
            self.emit("G80")
            self.cycle_key = None
            self.reset_modal()

    def _words(self, x, y, z) -> str:
        w = []
        if x is not None and (self.x is None or abs(x - self.x) > 5e-4):
            w.append("X" + fmt(x))
        if y is not None and (self.y is None or abs(y - self.y) > 5e-4):
            w.append("Y" + fmt(y))
        if z is not None and (self.z is None or abs(z - self.z) > 5e-4):
            w.append("Z" + fmt(z))
        return " ".join(w)

    def rapid(self, m: Rapid) -> None:
        self.end_cycle()
        x = self.x if m.x is None else m.x
        y = self.y if m.y is None else m.y
        z = self.z if m.z is None else m.z
        xy_change = (m.x is not None and (self.x is None or abs(m.x - self.x) > 5e-4)) or \
                    (m.y is not None and (self.y is None or abs(m.y - self.y) > 5e-4))
        if xy_change and self.z is not None and self.z < self.o.clear_z - 1e-6:
            raise SafetyError(f"Chạy nhanh XY khi Z{self.z:.3f} thấp hơn Z an toàn")
        if self.z is not None and z < self.z - 1e-9 and z < self.o.r_plane - 1e-6:
            raise SafetyError(f"Chạy nhanh xuống Z{z:.3f} dưới mặt R")
        words = self._words(x, y, z)
        if not words:
            return
        self._t(self._dist(x, y, z), RAPID_FEED)
        self.emit(("G00 " if self.motion != "G00" else "") + words)
        self.motion = "G00"
        self.x, self.y, self.z = x, y, z

    def linear(self, m: Feed) -> None:
        self.end_cycle()
        x = self.x if m.x is None else m.x
        y = self.y if m.y is None else m.y
        z = self.z if m.z is None else m.z
        words = self._words(x, y, z)
        if not words:
            return
        self._t(self._dist(x, y, z), m.f)
        line = ("G01 " if self.motion != "G01" else "") + words
        if self.feed is None or abs(self.feed - m.f) > 0.5:
            line += " F" + fmt(m.f, 0)
            self.feed = m.f
        self.emit(line)
        self.motion = "G01"
        self.x, self.y, self.z = x, y, z
        self.min_z = min(self.min_z, z)

    def arc(self, m: Arc) -> None:
        self.end_cycle()
        g = "G02" if m.cw else "G03"
        R = math.hypot(m.i, m.j)
        cx, cy = self.x + m.i, self.y + m.j
        a0 = math.atan2(self.y - cy, self.x - cx)
        a1 = math.atan2(m.y - cy, m.x - cx)
        sweep = (a0 - a1) if m.cw else (a1 - a0)
        sweep %= 2 * math.pi
        if sweep < 1e-9:
            sweep = 2 * math.pi
        L = math.hypot(R * sweep, (m.z - self.z))
        self._t(L, m.f)
        words = ["X" + fmt(m.x), "Y" + fmt(m.y)]
        if abs(m.z - self.z) > 5e-4:
            words.append("Z" + fmt(m.z))
        words += ["I" + fmt(m.i), "J" + fmt(m.j)]
        line = (g + " " if self.motion != g else "") + " ".join(words)
        if self.feed is None or abs(self.feed - m.f) > 0.5:
            line += " F" + fmt(m.f, 0)
            self.feed = m.f
        self.emit(line)
        self.motion = g
        self.x, self.y, self.z = m.x, m.y, m.z
        self.min_z = min(self.min_z, m.z)

    def cycle(self, c: Cycle) -> None:
        init = self.o.clear_z
        if self.z is None or abs(self.z - init) > 1e-6:
            if self.cycle_key is not None:
                self.end_cycle()
            self.rapid(Rapid(z=init))
        if self.cycle_key is not None and self.cycle_key != c.key:
            self.end_cycle()
        # thời gian: chạy nhanh XY + xuống R + cắt + rút
        self._t(math.hypot(c.x - (self.x or c.x), c.y - (self.y or c.y)), RAPID_FEED)
        depth = c.r - c.z
        self._t(init - c.r, RAPID_FEED)
        if c.code == 83 and c.q:
            n = max(1, math.ceil(depth / c.q))
            self._t(depth + n * 0.5, c.f)
            self._t(sum(2 * k * c.q for k in range(1, n)) + (init - c.z), RAPID_FEED)
        elif c.code == 85:
            self._t(2 * depth, c.f)
            self._t(init - c.r, RAPID_FEED)
        else:
            self._t(depth, c.f)
            self._t(init - c.z, RAPID_FEED)
        if self.cycle_key == c.key:
            self.emit(self._words(c.x, c.y, None) or f"X{fmt(c.x)} Y{fmt(c.y)}")
        else:
            line = f"G98 G{c.code} X{fmt(c.x)} Y{fmt(c.y)} Z{fmt(c.z)} R{fmt(c.r)}"
            if c.code == 83 and c.q:
                line += f" Q{fmt(c.q)}"
            line += " F" + fmt(c.f, 0)
            self.emit(line)
            self.cycle_key = c.key
            self.motion = None
        self.x, self.y = c.x, c.y
        self.z = init                     # G98: về mặt khởi đầu
        self.min_z = min(self.min_z, c.z)


# ------------------------------------------------------------------ sinh chương trình
def _program_start(db, program_no_start: Optional[int]) -> int:
    if program_no_start is not None:
        return int(program_no_start)
    try:
        start = int(db.get_setting("fanuc_program_start", "1000"))
    except (TypeError, ValueError):
        start = 1000
    r = db.q1("SELECT MAX(program_no) AS m FROM cam_programs")
    if r is not None and r["m"] is not None and int(r["m"]) >= start:
        start = int(r["m"]) + 1
    return start


def _split_setups(part: JigPart) -> list[tuple[str, list[Feature]]]:
    """Chia feature theo lần gá. Profile luôn ở lần gá cuối."""
    top = [f for f in part.features if f.side != "bottom" and f.kind != "profile"]
    bot = [f for f in part.features if f.side == "bottom" and f.kind != "profile"]
    prof = [f for f in part.features if f.kind == "profile"]
    last = "bottom" if (bot or any(f.side == "bottom" for f in prof)) else "top"
    setups = []
    if top or (prof and last == "top"):
        setups.append(("top", top + (prof if last == "top" else [])))
    if last == "bottom":
        setups.append(("bottom", bot + prof))
    return setups


def generate_programs(part: JigPart, db, program_no_start: int | None = None,
                      machine: dict | None = None, options: CamOptions | None = None) -> list[CamProgram]:
    """Sinh chương trình Fanuc cho chi tiết: 1 chương trình / mặt có feature (top trước)."""
    if part.make != "cnc":
        return []
    machine = machine or load_machine(db)
    if options is None:
        options = CamOptions()
        try:
            options.clear_z = float(db.get_setting("cam_clear_z", "10") or 10)
            options.start_z = max(options.clear_z + 5, float(db.get_setting("cam_start_z", "50") or 50))
        except (TypeError, ValueError):
            pass
    opts = replace(options)
    post = PostConfig.from_db(db)
    opts.max_rpm = float(machine.get("max_rpm") or opts.max_rpm)
    material = load_material(db, part.material)
    tools = load_tools(db)
    setups = _split_setups(part)
    prog_no = _program_start(db, program_no_start)
    programs: list[CamProgram] = []
    used_tools: set[int] = set()
    for k, (side, feats) in enumerate(setups):
        warns: list[str] = []
        if not material.found:
            warns.append(f"Vật liệu '{part.material}' không có trong danh mục - dùng chế độ cắt mặc định.")
        if part.stock_x > float(machine.get("travel_x") or 1e9) or \
                part.stock_y > float(machine.get("travel_y") or 1e9):
            warns.append(f"Phôi {part.stock_x:g}x{part.stock_y:g} lớn hơn hành trình máy "
                         f"{machine.get('travel_x')}x{machine.get('travel_y')} - kiểm tra lại!")
        if part.thickness + opts.start_z > float(machine.get("travel_z") or 1e9):
            warns.append("Hành trình Z máy không đủ cho phôi + Z an toàn.")
        if side == "bottom":
            feats = [mirror_feature(f, part.stock_y) for f in feats]
        ctx = CamContext(part, tools, material, opts, warns)
        segs: list[Segment] = []
        for i, f in enumerate(feats, 1):
            segs.extend(plan_feature(f, i, ctx))
        blocks = order_segments(segs)
        if len(blocks) > int(machine.get("tool_slots") or 99):
            warns.append(f"Số dao ({len(blocks)}) vượt số ổ dao của máy.")
        n = prog_no + len(programs)
        if n > 9999:
            warns.append(f"Số chương trình O{n} > 9999 - kiểm tra tùy chọn 8 chữ số của máy.")
        gcode, minutes, min_z = _render(part, side, k + 1, len(setups), n, blocks, opts, material.name, post)
        gcode = apply_post_format(gcode, post)
        mill_limit = -(part.thickness + 0.5)
        if min_z < mill_limit - 0.3 * max([b[0].tool.diameter for b in blocks] or [0]) - 0.31:
            warns.append(f"Z thấp nhất {min_z:.2f} - kiểm tra tấm lót hy sinh!")
        from .verify import verify_program
        rep = verify_program(gcode, part.stock_x, part.stock_y, part.thickness, tools, machine, db=db,
                             clear_z=opts.clear_z)
        warns.extend(i.text() for i in rep.issues if i.level == "error")
        new = {b[0].tool.t_no for b in blocks} - used_tools
        used_tools |= new
        fname = f"O{n:04d}_{safe_name(part.part_no)}_{side.upper()}.NC"
        programs.append(CamProgram(
            part_no=part.part_no, side=side, program_no=n, filename=fname, gcode=gcode,
            tools=_tool_list(blocks), cut_minutes=round(minutes * REAL_FACTOR, 2),
            setup_minutes=SETUP_MIN + NEW_TOOL_MIN * len(new), warnings=warns))
    return programs


def _tool_list(blocks: list[list[Segment]]) -> list[str]:
    out: list[str] = []
    for b in blocks:
        d = b[0].tool.describe()
        if d not in out:
            out.append(d)
    return out


def _render(part: JigPart, side: str, setup_idx: int, n_setups: int, prog_no: int,
            blocks: list[list[Segment]], o: CamOptions, material: str,
            post: Optional[PostConfig] = None) -> tuple[str, float, float]:
    post = post or PostConfig()
    w = _Writer(o)
    w.emit(post.safe_line)
    cool = coolant_code(material, o)
    for bi, block in enumerate(blocks):
        tool: ToolInfo = block[0].tool
        p = block[0].params
        first = next(m for m in block[0].moves if isinstance(m, (Rapid, Cycle)) and m.x is not None)
        w.minutes += TOOL_CHANGE_MIN
        w.emit(cmt(f"{tool.describe()} D{fmt(tool.diameter)} S{int(p.rpm)} F{int(p.feed)}"))
        w.emit(f"T{tool.t_no} M06")
        if post.preselect and bi < len(blocks) - 1 and blocks[bi + 1][0].tool.t_no != tool.t_no:
            w.emit(f"T{blocks[bi + 1][0].tool.t_no}")
        w.emit(f"G54 G90 G00 X{fmt(first.x)} Y{fmt(first.y)} S{int(round(p.rpm))} M03")
        w.x, w.y, w.z = first.x, first.y, None
        w.emit(f"G43 H{tool.h_no} Z{fmt(o.start_z)}")
        w.z = o.start_z
        w.motion = "G00"
        w.emit(cool)
        for seg in block:
            for m in seg.moves:
                if isinstance(m, Comment):
                    w.emit(cmt(m.text))      # khối chỉ có comment: hợp lệ cả khi đang chu trình khoan
                elif isinstance(m, Rapid):
                    w.rapid(m)
                elif isinstance(m, Feed):
                    w.linear(m)
                elif isinstance(m, Arc):
                    w.arc(m)
                elif isinstance(m, Cycle):
                    w.cycle(m)
        if w.z is not None and w.z < o.clear_z - 1e-6:
            w.rapid(Rapid(z=o.clear_z))
        w.cycle_key = None
        w.emit("G80")
        w.emit("M09")
        for ln in post.home_z():
            w.emit(ln)
        w.minutes += o.start_z / RAPID_FEED
        if bi < len(blocks) - 1 and post.m01:
            w.emit("M01")
        w.reset_modal()
        w.z = None
    w.emit("M05")
    if post.end_y_home:
        for ln in post.home_y():
            w.emit(ln)
    w.emit(post.end_code)
    header = _header(part, side, setup_idx, n_setups, prog_no, blocks, o, material, w.minutes)
    header.append(cmt(f"POST FANUC V{post.version}"))
    lines = ["%"] + header + w.lines + ["%"]
    return "\n".join(lines) + "\n", w.minutes, w.min_z


def _header(part: JigPart, side: str, setup_idx: int, n_setups: int, prog_no: int,
            blocks: list[list[Segment]], o: CamOptions, material: str, minutes: float) -> list[str]:
    sy = fmt(part.stock_y)
    h = [f"O{prog_no:04d} {cmt(f'{part.part_no} {side}')}",
         cmt(f"PART: {part.part_no} - {part.name}"),
         cmt(f"MATERIAL: {material} T{fmt(part.thickness)}"),
         cmt(f"STOCK: X{fmt(part.stock_x)} Y{sy} Z{fmt(part.thickness)}"),
         cmt(f"SETUP {setup_idx}/{n_setups}: MAT {'TREN TOP' if side == 'top' else 'DUOI BOTTOM'}"),
         cmt("G54: X0 Y0 GOC DUOI-TRAI PHOI, Z0 MAT TREN PHOI DANG GIA CONG")]
    if side == "bottom":
        h += [cmt("LAT PHOI QUANH TRUC X: MAT DUOI LEN TREN"),
              cmt(f"CANH Y{sy} CU THANH CANH Y0 MOI - Y MOI = {sy} - Y CU"),
              cmt("G54 VAN LA GOC DUOI-TRAI CUA MAT DANG GIA CONG"),
              cmt("RA LAI X0 Y0 Z0 SAU KHI LAT")]
    h += [cmt(f"Z AN TOAN {fmt(o.clear_z)} - KEP PHOI NGOAI DUONG CHAY DAO"),
          cmt(f"DAT TAM LOT HY SINH - CAT THUNG QUA DAY {fmt(o.through_extra)}")]
    seen = set()
    for b in blocks:
        t = b[0].tool
        if t.t_no in seen:
            continue
        seen.add(t.t_no)
        h.append(cmt(f"T{t.t_no} H{t.h_no} D{t.d_no} - {t.name} - D{fmt(t.diameter)}"))
    h.append(cmt(f"THOI GIAN CAT UOC TINH {minutes * REAL_FACTOR:.1f} PHUT"))
    return h


# ------------------------------------------------------------------ tiện ích công khai
def estimate_part_minutes(part: JigPart, db) -> float:
    """Tổng thời gian (phút) gia công 1 chi tiết: cắt + gá đặt mọi lần gá."""
    return round(sum(p.total_minutes for p in generate_programs(part, db, program_no_start=1)), 2)


def write_programs(programs: list[CamProgram], out_dir: Path) -> list[Path]:
    """Ghi file .NC (ASCII, xuống dòng CRLF cho Windows)."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    for p in programs:
        path = out_dir / p.filename
        text = p.gcode.replace("\r\n", "\n").replace("\n", "\r\n")
        path.write_bytes(text.encode("ascii"))
        paths.append(path)
    return paths


_WORD = re.compile(r"([A-Z])\s*([-+]?(?:\d+\.?\d*|\.\d+))")


def parse_gcode_path(gcode: str, arc_step_deg: float = 10.0) -> list[tuple[float, float, float, bool]]:
    """Mô phỏng đơn giản G-code -> danh sách điểm (x, y, z, is_rapid)."""
    return [p[:4] for p in parse_gcode_points(gcode, arc_step_deg)]


def parse_gcode_points(gcode: str, arc_step_deg: float = 10.0) -> list[tuple[float, float, float, bool, int, int]]:
    """Mô phỏng G-code -> danh sách điểm (x, y, z, is_rapid, số dao T, chỉ số dòng 0-based).
    Hỗ trợ G00/G01/G02/G03 (I J), G81/G83/G85 (G98/G99), G80, G43 Z, T.. M06, bỏ qua G28/G53."""
    tool = 0
    x: Optional[float] = None
    y: Optional[float] = None
    z = 50.0
    pts: list[tuple[float, float, float, bool]] = []
    motion = 0
    cycle: Optional[dict] = None
    absolute = True
    for li, raw in enumerate(gcode.splitlines()):
        line = re.sub(r"\(.*?\)", "", raw).strip().upper()
        if not line or line.startswith("%") or line.startswith("O"):
            continue
        words = [(a, float(b)) for a, b in _WORD.findall(line)]
        gs = [int(v) for a, v in words if a == "G"]
        vals = {a: v for a, v in words if a != "G"}
        if "T" in vals and 6 in [int(v) for a, v in words if a == "M"]:
            tool = int(vals["T"])
        if 53 in gs:
            if "Z" in vals:
                z = 100.0
            continue
        if 91 in gs:
            absolute = False
        if 90 in gs:
            absolute = True
        if 28 in gs or not absolute:
            if "Z" in vals:
                z = 100.0
            continue
        if 80 in gs:
            cycle = None
        for g in gs:
            if g in (0, 1, 2, 3):
                motion = g
                cycle = None
            if g in (81, 83, 85):
                cycle = {"code": g, "ret98": 99 not in gs}
        if cycle is not None:
            for key in ("Z", "R", "Q", "F"):
                if key in vals:
                    cycle[key] = vals[key]
            if "X" in vals or "Y" in vals:
                nx, ny = vals.get("X", x if x is not None else 0.0), vals.get("Y", y if y is not None else 0.0)
                init = z if "init" not in cycle else cycle["init"]
                cycle.setdefault("init", init)
                pts.append((nx, ny, cycle["init"], True, tool, li))
                pts.append((nx, ny, cycle.get("R", cycle["init"]), True, tool, li))
                pts.append((nx, ny, cycle.get("Z", 0.0), False, tool, li))
                back = cycle["init"] if cycle["ret98"] else cycle.get("R", cycle["init"])
                pts.append((nx, ny, back, cycle["code"] != 85, tool, li))
                x, y, z = nx, ny, back
            continue
        if not any(k in vals for k in "XYZ"):
            continue
        nx, ny, nz = vals.get("X", x), vals.get("Y", y), vals.get("Z", z)
        if nx is None or ny is None:          # chưa biết vị trí XY (sau thay dao)
            z = nz
            continue
        if motion in (2, 3) and ("I" in vals or "J" in vals):
            cx, cy = x + vals.get("I", 0.0), y + vals.get("J", 0.0)
            R = math.hypot(x - cx, y - cy)
            a0 = math.atan2(y - cy, x - cx)
            a1 = math.atan2(ny - cy, nx - cx)
            if motion == 2:
                sweep = -((a0 - a1) % (2 * math.pi) or 2 * math.pi)
            else:
                sweep = (a1 - a0) % (2 * math.pi) or 2 * math.pi
            n = max(2, int(abs(math.degrees(sweep)) / arc_step_deg))
            for k in range(1, n + 1):
                a = a0 + sweep * k / n
                pts.append((cx + R * math.cos(a), cy + R * math.sin(a), z + (nz - z) * k / n, False, tool, li))
        else:
            if x is None or y is None:
                pts.append((nx, ny, nz, True, tool, li))
            elif not pts:
                pts.append((x, y, z, True, tool, li))
            pts.append((nx, ny, nz, motion == 0, tool, li))
        x, y, z = nx, ny, nz
    return pts


def render_backplot(gcode: str, out_png, stock_x: float, stock_y: float, title: str = "") -> Path:
    """Vẽ đường chạy dao nhìn từ trên: chạy nhanh nét đứt đỏ, cắt nét liền xanh."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.collections import LineCollection

    pts = parse_gcode_path(gcode)
    rapid, cut = [], []
    for a, b in zip(pts, pts[1:]):
        if (a[0], a[1]) == (b[0], b[1]):
            continue
        (rapid if b[3] else cut).append([(a[0], a[1]), (b[0], b[1])])
    w = 10.0
    h = max(3.0, w * stock_y / max(stock_x, 1.0))
    fig, ax = plt.subplots(figsize=(w, h))
    ax.add_patch(plt.Rectangle((0, 0), stock_x, stock_y, fill=False, ec="black", lw=1.2))
    if cut:
        ax.add_collection(LineCollection(cut, colors="tab:blue", linewidths=0.6))
    if rapid:
        ax.add_collection(LineCollection(rapid, colors="red", linewidths=0.6, linestyles="--"))
    ax.set_xlim(-10, stock_x + 10)
    ax.set_ylim(-10, stock_y + 10)
    ax.set_aspect("equal")
    ax.grid(True, lw=0.3, alpha=0.5)
    ax.set_title(title or "Backplot")
    ax.set_xlabel("X (mm)")
    ax.set_ylabel("Y (mm)")
    out = Path(out_png)
    out.parent.mkdir(parents=True, exist_ok=True)
    fig.tight_layout()
    fig.savefig(out, dpi=130)
    plt.close(fig)
    return out
