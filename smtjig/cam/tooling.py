"""Dao cụ & chế độ cắt cho CAM.

- Đọc dao từ bảng `tools`, vật liệu từ bảng `materials` (vc, fz, ap_factor).
- Chọn dao phay cho hốc (dao lớn nhất vừa hốc + vét góc / vét phần dao lớn không tới).
- Chọn phương án gia công lỗ (khoan, khoan mồi + doa, phay nội suy, phay xoắn ốc).
- Tính S, F, F xuống dao, ap.

Mọi kích thước mm, tốc độ mm/phút, vòng/phút.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from typing import Iterable, Optional

from shapely.geometry.base import BaseGeometry

DEFAULT_MAX_RPM = 12000.0
MIN_RPM = 500.0

# Hệ số tốc độ cắt theo loại dao (so với vc của vật liệu cho dao phay carbide)
VC_FACTOR = {"endmill": 1.0, "drill": 0.6, "spot": 0.6, "reamer": 0.3,
             "chamfer": 0.8, "facemill": 1.0}
# Hệ số lượng chạy dao theo loại dao (nhân với fz vật liệu)
FZ_FACTOR = {"endmill": 1.0, "drill": 1.0, "spot": 0.6, "reamer": 1.5,
             "chamfer": 0.8, "facemill": 1.0}


@dataclass(frozen=True)
class ToolInfo:
    t_no: int
    name: str
    kind: str            # endmill / drill / chamfer / spot / reamer / facemill
    diameter: float
    flutes: int = 2
    flute_length: float = 20.0
    tool_material: str = "carbide"
    h_offset_no: int = 0       # số bù H khai báo trong thư viện (0 = theo số T)
    d_offset_no: int = 0       # số bù D (0 = theo số T)
    length: float = 0.0        # giá trị bù H đo trên máy (mm), 0 = chưa đo
    stickout: float = 0.0      # chiều dài nhô khỏi đầu kẹp (mm), 0 = chưa khai báo
    holder_d: float = 0.0      # đường kính đầu kẹp (mm), 0 = chưa khai báo

    @property
    def radius(self) -> float:
        return self.diameter / 2.0

    @property
    def h_no(self) -> int:
        """Số bù chiều dài H (mặc định H = số dao T)."""
        return self.h_offset_no or self.t_no

    @property
    def d_no(self) -> int:
        """Số bù bán kính D (mặc định D = số dao T; chương trình không dùng G41/G42)."""
        return self.d_offset_no or self.t_no

    @property
    def stickout_or_default(self) -> float:
        """Chiều dài nhô dùng kiểm tra va chạm: giá trị khai báo, hoặc ước lượng lưỡi + 10 mm."""
        return self.stickout if self.stickout > 0 else self.flute_length + 10.0

    def describe(self) -> str:
        """Chuỗi mô tả dạng 'T2 Dao phay ngón D6 2 me'."""
        return f"T{self.t_no} {self.name}"


@dataclass(frozen=True)
class MaterialInfo:
    name: str
    vc: float = 200.0
    fz: float = 0.03
    ap_factor: float = 0.5
    found: bool = True


@dataclass(frozen=True)
class CutParams:
    rpm: float          # S
    feed: float         # F cắt (mm/phút)
    plunge: float       # F xuống dao (mm/phút)
    ap: float           # chiều sâu mỗi lớp (mm)
    stepover: float     # bước ngang (mm)


# ------------------------------------------------------------------ đọc DB
def _get(row, key: str):
    try:
        return row[key]
    except (IndexError, KeyError):
        return None


def load_tools(db, kinds: Optional[Iterable[str]] = None) -> list[ToolInfo]:
    """Danh sách dao đang dùng (active=1), sắp theo số T."""
    rows = db.q("SELECT * FROM tools WHERE active=1 ORDER BY t_no")
    out = []
    for r in rows:
        t = ToolInfo(t_no=int(r["t_no"]), name=r["name"], kind=r["kind"],
                     diameter=float(r["diameter"]), flutes=int(r["flutes"] or 2),
                     flute_length=float(r["flute_length"] or 20.0),
                     tool_material=r["tool_material"] or "carbide",
                     h_offset_no=int(_get(r, "h_no") or 0), d_offset_no=int(_get(r, "d_no") or 0),
                     length=float(_get(r, "h_offset") or 0), stickout=float(_get(r, "stickout") or 0),
                     holder_d=float(_get(r, "holder_d") or 0))
        if kinds is None or t.kind in kinds:
            out.append(t)
    return out


def load_material(db, name: str) -> MaterialInfo:
    """Thông số vật liệu theo tên (không phân biệt hoa thường). Không có -> giá trị mặc định, found=False."""
    r = db.q1("SELECT * FROM materials WHERE lower(name)=lower(?)", (name or "",))
    if r is None:
        return MaterialInfo(name=name or "?", found=False)
    return MaterialInfo(name=r["name"], vc=float(r["vc"]), fz=float(r["fz"]),
                        ap_factor=float(r["ap_factor"]))


def load_machine(db, machine_id: Optional[int] = None) -> dict:
    """Máy phay CNC (dict). Mặc định: máy cnc_mill đang hoạt động đầu tiên."""
    if machine_id is not None:
        r = db.q1("SELECT * FROM machines WHERE id=?", (machine_id,))
    else:
        r = db.q1("SELECT * FROM machines WHERE kind='cnc_mill' AND active=1 ORDER BY id LIMIT 1")
    if r is None:
        return {"name": "CNC", "travel_x": 800.0, "travel_y": 500.0, "travel_z": 400.0,
                "max_rpm": DEFAULT_MAX_RPM, "tool_slots": 20, "controller": "Fanuc"}
    return dict(r)


# ------------------------------------------------------------------ chế độ cắt
def cutting_params(tool: ToolInfo, material: MaterialInfo, max_rpm: Optional[float] = None,
                   overrides: Optional[dict] = None, stepover_ratio: float = 0.45) -> CutParams:
    """Tính S/F/ap cho dao + vật liệu.

    S = vc*1000/(pi*D) (vc nhân hệ số theo loại dao), kẹp trong [500, max_rpm].
    F = fz * (D/6, kẹp 0.3..2) * z * S.  F xuống dao = 40% F.  ap = ap_factor * D
    (không quá chiều dài lưỡi cắt). `overrides` có thể chứa rpm/feed/plunge/ap/stepover.
    """
    max_rpm = float(max_rpm or DEFAULT_MAX_RPM)
    d = max(tool.diameter, 0.1)
    vc = material.vc * VC_FACTOR.get(tool.kind, 1.0)
    rpm = vc * 1000.0 / (math.pi * d)
    rpm = min(max(rpm, MIN_RPM), max_rpm)
    scale = min(max(d / 6.0, 0.3), 2.0)
    fz = material.fz * FZ_FACTOR.get(tool.kind, 1.0) * scale
    feed = fz * max(tool.flutes, 1) * rpm
    if tool.kind in ("drill", "spot", "reamer"):
        plunge = feed            # khoan/doa: F chính là F xuống dao
    else:
        plunge = 0.4 * feed
    ap = material.ap_factor * d
    ap = max(0.1, min(ap, tool.flute_length * 0.9))
    p = CutParams(rpm=round(rpm), feed=round(feed), plunge=round(max(plunge, 10.0)),
                  ap=round(ap, 3), stepover=round(stepover_ratio * d, 3))
    if overrides:
        valid = {k: v for k, v in overrides.items() if k in CutParams.__dataclass_fields__ and v}
        if "rpm" in valid:
            valid["rpm"] = min(float(valid["rpm"]), max_rpm)
        p = replace(p, **valid)
    return p


def overrides_for(tool: ToolInfo, overrides: Optional[dict]) -> Optional[dict]:
    """overrides có thể theo số T (int), theo loại dao ('endmill') hoặc chung ('*')."""
    if not overrides:
        return None
    out: dict = {}
    for key in ("*", tool.kind, tool.t_no, f"T{tool.t_no}"):
        if key in overrides and isinstance(overrides[key], dict):
            out.update(overrides[key])
    # dạng phẳng {'feed': 500}
    out.update({k: v for k, v in overrides.items() if k in CutParams.__dataclass_fields__})
    return out or None


# ------------------------------------------------------------------ chọn dao phay
def _endmills(tools: Iterable[ToolInfo], depth: float) -> list[ToolInfo]:
    """Dao phay ngón đủ dài lưỡi cho chiều sâu, sắp từ lớn đến nhỏ."""
    ms = [t for t in tools if t.kind == "endmill" and t.flute_length >= depth - 1e-6]
    return sorted(ms, key=lambda t: -t.diameter)


def tool_fits(geom: BaseGeometry, tool: ToolInfo, allowance: float = 0.0) -> bool:
    """Dao có vào được hốc không (offset âm bán kính dao còn diện tích)."""
    return not geom.buffer(-(tool.radius + allowance)).is_empty


def machined_area(geom: BaseGeometry, radius: float) -> BaseGeometry:
    """Vùng dao bán kính r quét tới được trong hốc (phép 'opening')."""
    return geom.buffer(-radius).buffer(radius)


def coverage(geom: BaseGeometry, tool: ToolInfo) -> float:
    a = geom.area
    return machined_area(geom, tool.radius).area / a if a > 0 else 0.0


def largest_fitting_tool(geom: BaseGeometry, tools: Iterable[ToolInfo], depth: float = 0.0,
                         max_d: Optional[float] = None, min_coverage: float = 0.85) -> Optional[ToolInfo]:
    """Dao phay lớn nhất vừa hốc và quét được >= min_coverage diện tích.

    Không dao nào đạt độ phủ -> dao có độ phủ cao nhất (ưu tiên dao lớn)."""
    cands = [t for t in _endmills(tools, depth) if max_d is None or t.diameter <= max_d + 1e-9]
    cands = [t for t in cands if tool_fits(geom, t)]
    if not cands:
        return None
    for t in cands:
        if coverage(geom, t) >= min_coverage:
            return t
    return max(cands, key=lambda t: (round(coverage(geom, t), 3), t.diameter))


@dataclass
class MillPlan:
    """Kế hoạch phay một vùng: danh sách (dao, vùng cần phay). Vùng đầu = cả hốc."""
    steps: list[tuple[ToolInfo, BaseGeometry]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    corner_radius: float = 0.0        # bán kính góc trong còn lại


def _clean(g: BaseGeometry, eps: float = 0.01) -> BaseGeometry:
    return g.buffer(-eps).buffer(eps)


def plan_milling_tools(geom: BaseGeometry, tools: Iterable[ToolInfo], depth: float,
                       max_d: Optional[float] = None, corner_clean: bool = True,
                       min_corner_d: float = 3.0, min_coverage: float = 0.85) -> MillPlan:
    """Phá thô dao lớn + vét phần còn lại bằng dao nhỏ hơn (rest machining đơn giản).

    - Phần còn lại dạng "kênh hẹp" (dao trước không vào được) -> bắt buộc vét bằng dao nhỏ hơn
      lớn nhất có ích.
    - Phần còn lại chỉ là "góc lượn" (cusp) -> vét 1 lần bằng dao nhỏ nhất >= min_corner_d
      (nếu corner_clean). Góc trong luôn còn bán kính = bán kính dao cuối.
    """
    tools = list(tools)
    plan = MillPlan()
    first = largest_fitting_tool(geom, tools, depth, max_d, min_coverage)
    if first is None:
        plan.warnings.append("Không có dao phay nào vừa hốc / đủ chiều dài lưỡi cắt "
                             f"(sâu {depth:.2f} mm) - bỏ qua.")
        return plan
    plan.steps.append((first, geom))
    r_prev = first.radius
    rest = _clean(geom.difference(machined_area(geom, r_prev)))
    corner_done = False
    smaller = [t for t in _endmills(tools, depth) if t.diameter < first.diameter - 1e-9]
    while not rest.is_empty and rest.area > 0.05:
        parts = list(getattr(rest, "geoms", [rest]))
        channel = [p for p in parts if not p.buffer(-0.2 * r_prev).is_empty]
        if channel:
            cand = [t for t in smaller if t.diameter < 2 * r_prev - 1e-9]
            chosen = None
            for t in cand:   # lớn -> nhỏ: dao lớn nhất bóc được phần kênh
                removed = rest.intersection(machined_area(geom, t.radius))
                if removed.area > 0.05 and any(not removed.intersection(c).buffer(-0.1 * r_prev).is_empty
                                               for c in channel):
                    chosen = t
                    break
            if chosen is None:
                plan.warnings.append(
                    f"Có vùng hẹp dao nhỏ nhất không vào được (diện tích còn {rest.area:.1f} mm2) "
                    "- cần sửa bản vẽ hoặc bổ sung dao nhỏ hơn.")
                break
        else:
            if not corner_clean or corner_done:
                break
            cand = [t for t in smaller if t.diameter >= min_corner_d - 1e-9 and t.diameter < 2 * r_prev - 1e-9]
            if not cand:
                break
            chosen = cand[-1]      # dao nhỏ nhất cho phép để vét góc
            corner_done = True
        region = rest.buffer(chosen.diameter + 0.5).intersection(geom)
        plan.steps.append((chosen, region))
        rest = _clean(rest.difference(machined_area(geom, chosen.radius)))
        r_prev = chosen.radius
        smaller = [t for t in smaller if t.diameter < chosen.diameter - 1e-9]
    plan.corner_radius = r_prev
    return plan


# ------------------------------------------------------------------ chọn phương án lỗ
@dataclass
class HolePlan:
    """method: drill / drill_ream / interp / helical / none."""
    method: str
    drill: Optional[ToolInfo] = None       # mũi khoan (hoặc mũi khoan mồi)
    reamer: Optional[ToolInfo] = None
    endmill: Optional[ToolInfo] = None     # dao phay cho nội suy / xoắn ốc
    warnings: list[str] = field(default_factory=list)


def choose_circle_endmill(d: float, tools: Iterable[ToolInfo], depth: float) -> Optional[ToolInfo]:
    """Dao phay cho lỗ/hốc tròn đường kính d: ưu tiên dao lớn nhất có D <= 0.75d,
    tối thiểu phải nhỏ hơn d ít nhất 0.2 mm."""
    ms = _endmills(tools, depth)
    pref = [t for t in ms if t.diameter <= 0.75 * d + 1e-9]
    if pref:
        return pref[0]
    ok = [t for t in ms if t.diameter <= d - 0.2 + 1e-9]
    return ok[0] if ok else None


def plan_hole(d: float, tolerance: str, depth: float, tools: Iterable[ToolInfo],
              drill_tol: float = 0.1) -> HolePlan:
    """Chọn phương án gia công lỗ đường kính d."""
    tools = list(tools)
    drills = sorted([t for t in tools if t.kind == "drill" and t.flute_length >= depth - 1e-6],
                    key=lambda t: t.diameter)
    reamers = [t for t in tools if t.kind == "reamer" and t.flute_length >= depth - 1e-6]
    precise = bool(tolerance and tolerance.strip().upper().startswith("H"))
    if precise:
        reamer = next((t for t in reamers if abs(t.diameter - d) <= 0.005), None)
        if reamer is not None:
            pilots = [t for t in drills if d - 0.4 - 1e-9 <= t.diameter <= d - 0.05 + 1e-9]
            if pilots:
                return HolePlan("drill_ream", drill=pilots[-1], reamer=reamer)
            em = choose_circle_endmill(d - 0.15, tools, depth)
            if em is not None:
                hp = HolePlan("interp", endmill=em, reamer=reamer)
                hp.warnings.append(f"Lỗ D{d:g} {tolerance}: không có mũi khoan mồi phù hợp, "
                                   "phay mồi rồi doa.")
                return hp
        em = choose_circle_endmill(d, tools, depth)
        if em is not None:
            hp = HolePlan("interp", endmill=em)
            hp.warnings.append(f"Lỗ D{d:g} {tolerance}: không có mũi doa D{d:g} - phay nội suy tròn, "
                               "cần đo kiểm dung sai (có thể phải chỉnh bù dao).")
            return hp
        return HolePlan("none", warnings=[f"Lỗ D{d:g} {tolerance}: không có dao phù hợp - bỏ qua."])
    exact = [t for t in drills if d - drill_tol - 1e-9 <= t.diameter <= d + 0.02 + 1e-9]
    if exact:
        t = min(exact, key=lambda t: abs(t.diameter - d))
        hp = HolePlan("drill", drill=t)
        if abs(t.diameter - d) > 0.021:
            hp.warnings.append(f"Lỗ D{d:g} khoan bằng mũi D{t.diameter:g} (lệch {t.diameter - d:+.2f} mm).")
        return hp
    em = choose_circle_endmill(d, tools, depth)
    if em is not None:
        return HolePlan("helical", endmill=em)
    return HolePlan("none", warnings=[f"Lỗ D{d:g}: không có mũi khoan / dao phay phù hợp - bỏ qua."])
