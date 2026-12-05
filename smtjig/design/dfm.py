"""Kiểm tra quy tắc thiết kế (DFM) cho chi tiết jig CNC.

Quy tắc (ngưỡng đọc từ Cài đặt, khóa `dfm_*`, xem `DFM_DEFAULTS`):
1. THÀNH MỎNG  — vách vật liệu giữa 2 hốc/lỗ/cửa sổ cùng mặt < dfm_min_wall.
2. ĐÁY MỎNG    — đáy hốc còn lại (dày − sâu, hoặc dày − sâu trên − sâu dưới khi 2 mặt chồng nhau) < dfm_min_floor.
3. CÁCH MÉP    — hốc né / cửa sổ / lỗ cách biên ngoài chi tiết < dfm_min_edge (hốc hở cạnh cố ý của jig đỡ in
                 được bỏ qua).
4. LỖ CHỐT     — lỗ chốt định vị: phải có cấp dung sai (mặc định H7); khe hở chốt ↔ lỗ PCB trong
                 [dfm_pin_clear_min, dfm_pin_clear_max]; thân chốt thuộc dãy có mũi doa; chiều dài ép
                 ≥ dfm_pin_engage_factor × Ø; vách từ lỗ chốt tới mép ≥ dfm_pin_edge_factor × Ø.

Mức độ: "LỖI" khi giá trị < 50% ngưỡng (hoặc sai quy cách lỗ chốt), còn lại "CẢNH BÁO".
"""
from __future__ import annotations

import math
import re
from dataclasses import asdict, dataclass

from shapely.geometry import LineString, Point, Polygon as SPoly

from ..models import JigDesign, JigPart
from .rules import COMMON_RULES, fmt

DFM_DEFAULTS: dict[str, str] = {
    "dfm_enabled": "1",
    "dfm_min_wall": "1.0",            # mm — vách giữa 2 hốc
    "dfm_min_floor": "1.0",           # mm — đáy hốc còn lại
    "dfm_min_edge": "3.0",            # mm — hốc/lỗ tới mép ngoài
    "dfm_pin_tolerance": "H7",        # cấp dung sai bắt buộc cho lỗ chốt
    "dfm_pin_clear_min": "0.02",      # mm — khe hở đường kính chốt ↔ lỗ PCB
    "dfm_pin_clear_max": "0.10",
    "dfm_pin_engage_factor": "1.5",   # chiều dài ép chốt ≥ hệ số × Ø thân
    "dfm_pin_edge_factor": "0.5",     # vách lỗ chốt/bạc → mép ≥ hệ số × Ø
}

RULE_NAMES = {
    "thin_wall": "Thành mỏng giữa hốc",
    "thin_floor": "Đáy hốc mỏng",
    "edge": "Hốc/lỗ sát mép",
    "pin_tol": "Dung sai lỗ chốt",
    "pin_clear": "Khe hở chốt – lỗ PCB",
    "pin_std": "Cỡ chốt không tiêu chuẩn",
    "pin_engage": "Chiều dài ép chốt",
    "pin_edge": "Lỗ chốt sát mép",
}


@dataclass
class DfmIssue:
    part_no: str
    rule: str
    severity: str          # "LỖI" / "CẢNH BÁO"
    message: str
    x: float = 0.0
    y: float = 0.0
    value: float = 0.0
    limit: float = 0.0

    def as_note(self) -> str:
        return f"{self.severity} DFM [{RULE_NAMES.get(self.rule, self.rule)}] {self.part_no}: {self.message}"


def dfm_settings(db=None, overrides: dict | None = None) -> dict:
    s: dict = {}
    for k, v in DFM_DEFAULTS.items():
        val = v
        if db is not None:
            try:
                val = db.get_setting(k, v) or v
            except Exception:  # noqa: BLE001
                val = v
        s[k] = val
    if overrides:
        s.update({k: str(v) for k, v in overrides.items() if k in DFM_DEFAULTS})
    out = {}
    for k, v in s.items():
        try:
            out[k] = float(v)
        except (TypeError, ValueError):
            out[k] = str(v).strip()
    return out


def _sev(value: float, limit: float) -> str:
    return "LỖI" if value < 0.5 * limit else "CẢNH BÁO"


def _geom(f):
    if f.kind in ("hole", "counterbore"):
        return Point(f.x, f.y).buffer(f.d / 2, 32)
    if f.kind == "slot":
        return LineString(f.polygon).buffer(f.width / 2)
    if len(f.polygon) >= 3:
        g = SPoly(f.polygon)
        return g if g.is_valid else g.buffer(0)
    return None


def _label(f) -> str:
    if f.kind == "hole":
        return f"lỗ Ø{fmt(f.d)}" + (f" {f.tolerance}" if f.tolerance else "")
    if f.kind == "counterbore":
        return f"khoét bậc Ø{fmt(f.d)}"
    if f.kind == "through_cut":
        return "cửa sổ/khoét thủng"
    if f.kind == "slot":
        return "rãnh"
    return f"hốc sâu {fmt(f.depth)}"


def _cavities(part: JigPart):
    out = []
    for f in part.features:
        if f.kind in ("profile", "chamfer"):
            continue
        g = _geom(f)
        if g is None or g.is_empty:
            continue
        through = f.kind == "through_cut" or (f.kind == "hole" and f.depth >= part.thickness - 1e-6)
        out.append((f, g, through))
    return out


def check_part(part: JigPart, s: dict, jig_type: str = "") -> list[DfmIssue]:
    if part.make != "cnc" or len(part.outline) < 3:
        return []
    issues: list[DfmIssue] = []
    outline = SPoly(part.outline)
    edge = outline.exterior
    cav = _cavities(part)

    # 1. thành mỏng: cặp hốc rời nhau, cùng mặt (hoặc 1 trong 2 xuyên thủng)
    wmin = s["dfm_min_wall"]
    seen = set()
    for i in range(len(cav)):
        fa, ga, ta = cav[i]
        for j in range(i + 1, len(cav)):
            fb, gb, tb = cav[j]
            if fa.side != fb.side and not (ta or tb):
                continue
            if ga.intersects(gb):
                continue          # chồng nhau / lồng nhau = cùng một khoang, không có vách
            d = ga.distance(gb)
            if d >= wmin - 1e-6:
                continue
            p1, p2 = _nearest(ga, gb)
            key = (round(p1[0], 1), round(p1[1], 1))
            if key in seen:
                continue
            seen.add(key)
            issues.append(DfmIssue(part.part_no, "thin_wall", _sev(d, wmin),
                                   f"vách {fmt(d)} mm giữa {_label(fa)} và {_label(fb)} tại "
                                   f"({fmt(p1[0])}, {fmt(p1[1])}) < {fmt(wmin)} mm",
                                   p1[0], p1[1], round(d, 3), wmin))

    # 2. đáy mỏng
    fmin = s["dfm_min_floor"]
    pockets = [(f, g) for f, g, t in cav if f.kind == "pocket"]
    for f, g in pockets:
        rest = part.thickness - f.depth
        if 0 < rest < fmin - 1e-6:
            c = g.representative_point()
            issues.append(DfmIssue(part.part_no, "thin_floor", _sev(rest, fmin),
                                   f"{_label(f)} mặt {'dưới' if f.side == 'bottom' else 'trên'} còn đáy "
                                   f"{fmt(rest)} mm < {fmt(fmin)} mm", c.x, c.y, round(rest, 3), fmin))
    tops = [(f, g) for f, g in pockets if f.side == "top"]
    bots = [(f, g) for f, g in pockets if f.side == "bottom"]
    for ft, gt in tops:
        for fb, gb in bots:
            inter = gt.intersection(gb)
            if inter.is_empty or inter.area < 0.5:
                continue
            rest = part.thickness - ft.depth - fb.depth
            if 0 < rest < fmin - 1e-6:
                c = inter.representative_point()
                issues.append(DfmIssue(part.part_no, "thin_floor", _sev(rest, fmin),
                                       f"hốc mặt trên sâu {fmt(ft.depth)} chồng hốc mặt dưới sâu {fmt(fb.depth)}: "
                                       f"còn {fmt(rest)} mm < {fmt(fmin)} mm", c.x, c.y, round(rest, 3), fmin))

    # 3. cách mép (không áp cho lỗ chốt — có quy tắc riêng)
    emin = s["dfm_min_edge"]
    open_ok = jig_type == "print_support"
    for f, g, _ in cav:
        if f.kind == "hole" and (f.tolerance or "ép chốt" in f.note.lower()):
            continue
        if getattr(f, "role", "") == "rail":     # bậc ray carrier SMT: cố ý mở ra mép jig
            continue
        d = g.distance(edge) if outline.contains(g) else 0.0
        if d < 0.05 and open_ok:
            continue
        if d < emin - 1e-6:
            p1, _ = _nearest(g, edge)
            issues.append(DfmIssue(part.part_no, "edge", _sev(d, emin),
                                   f"{_label(f)} cách mép ngoài {fmt(d)} mm < {fmt(emin)} mm tại "
                                   f"({fmt(p1[0])}, {fmt(p1[1])})", p1[0], p1[1], round(d, 3), emin))

    # 4. lỗ chốt định vị
    shank_std = COMMON_RULES["pin_shank_std"]
    tol_req = str(s["dfm_pin_tolerance"]).upper()
    for f in part.features:
        nl = f.note.lower()
        if f.kind != "hole" or "thoát" in nl or not (f.tolerance or "lỗ chốt" in nl or "ép chốt" in nl
                                                     or "ép bạc" in nl):
            continue
        is_bushing = "bạc" in f.note.lower()
        is_locating = "định vị" in f.note.lower() or "PCB" in f.note
        where = f"lỗ chốt Ø{fmt(f.d)} tại ({fmt(f.x)}, {fmt(f.y)})"
        if tol_req and (f.tolerance or "").upper() != tol_req:
            issues.append(DfmIssue(part.part_no, "pin_tol", "LỖI",
                                   f"{where} có dung sai '{f.tolerance or 'không ghi'}' — yêu cầu {tol_req}",
                                   f.x, f.y))
        if is_locating and not any(abs(f.d - x) < 1e-6 for x in shank_std):
            issues.append(DfmIssue(part.part_no, "pin_std", "CẢNH BÁO",
                                   f"{where}: Ø{fmt(f.d)} không thuộc dãy có mũi doa "
                                   f"({', '.join(fmt(x) for x in shank_std)})", f.x, f.y, f.d))
        m = re.search(r"lỗ PCB Ø([\d.]+)", f.note)
        if m:
            pcb_d = float(m.group(1))
            tip = math.floor((pcb_d - COMMON_RULES["pin_clearance"]) * 20 + 1e-6) / 20
            tip = _tip_from_note(f.note) or tip
            clr = round(pcb_d - tip, 3)
            lo, hi = s["dfm_pin_clear_min"], s["dfm_pin_clear_max"]
            if not (lo - 1e-6 <= clr <= hi + 1e-6):
                issues.append(DfmIssue(part.part_no, "pin_clear", "CẢNH BÁO" if clr > 0 else "LỖI",
                                       f"{where}: đầu chốt Ø{fmt(tip)} trong lỗ PCB Ø{fmt(pcb_d)} → khe hở "
                                       f"{fmt(clr)} mm ngoài khoảng {fmt(lo)}–{fmt(hi)} mm",
                                       f.x, f.y, clr, lo))
        engage = min(f.depth, part.thickness)
        need = s["dfm_pin_engage_factor"] * f.d
        if not is_bushing and engage < need - 1e-6:
            issues.append(DfmIssue(part.part_no, "pin_engage", _sev(engage, need),
                                   f"{where}: chiều dài ép {fmt(engage)} mm < {fmt(s['dfm_pin_engage_factor'])}×Ø "
                                   f"= {fmt(need)} mm (chốt dễ lỏng/nghiêng)", f.x, f.y, engage, need))
        g = Point(f.x, f.y).buffer(f.d / 2, 32)
        d = g.distance(edge) if outline.contains(g) else 0.0
        need_e = s["dfm_pin_edge_factor"] * f.d
        if d < need_e - 1e-6:
            issues.append(DfmIssue(part.part_no, "pin_edge", _sev(d, need_e),
                                   f"{where}: vách tới mép {fmt(d)} mm < {fmt(need_e)} mm (dễ nứt khi ép chốt)",
                                   f.x, f.y, round(d, 3), need_e))
    return issues


def _tip_from_note(note: str) -> float | None:
    m = re.search(r"đầu Ø([\d.]+)", note)
    return float(m.group(1)) if m else None


def _nearest(a, b) -> tuple[tuple[float, float], tuple[float, float]]:
    from shapely.ops import nearest_points
    p, q = nearest_points(a, b)
    return (p.x, p.y), (q.x, q.y)


def check_design(design: JigDesign, db=None, overrides: dict | None = None) -> list[DfmIssue]:
    """Kiểm tra mọi chi tiết CNC. Trả danh sách vấn đề (rỗng = đạt)."""
    s = dfm_settings(db, overrides)
    if str(s.get("dfm_enabled", 1)) in ("0", "0.0"):
        return []
    out: list[DfmIssue] = []
    for p in design.parts:
        out += check_part(p, s, design.jig_type)
    return out


def apply_to_design(design: JigDesign, db=None, overrides: dict | None = None) -> list[DfmIssue]:
    """Chạy kiểm tra, ghi kết quả vào design.params['dfm'] và thêm ghi chú cảnh báo (in lên bản vẽ)."""
    issues = check_design(design, db, overrides)
    design.notes = [n for n in design.notes if " DFM " not in n and not n.startswith("Kiểm tra DFM")]
    design.params["dfm"] = [asdict(i) for i in issues]
    if issues:
        n_err = sum(1 for i in issues if i.severity == "LỖI")
        design.notes.append(f"CẢNH BÁO: Kiểm tra DFM: {len(issues)} vấn đề ({n_err} lỗi) — xem tab "
                            "'Kiểm tra thiết kế'.")
        design.notes += [i.as_note() for i in issues[:30]]
    else:
        design.notes.append("Kiểm tra DFM: đạt (thành, đáy, cách mép, lỗ chốt).")
    return issues


def issues_from_params(design: JigDesign) -> list[DfmIssue]:
    return [DfmIssue(**d) for d in design.params.get("dfm", [])]

