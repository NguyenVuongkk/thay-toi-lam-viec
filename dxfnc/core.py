"""Lõi DXF → NC (Fanuc, kiểu Mastercam như file mẫu của xưởng). Không phụ thuộc giao diện.

Quy tắc rút ra từ 2 cặp file mẫu (KTD001655-mika-S, KTD001589-06 — mika 3 mm):
- Gốc G54 = góc dưới-trái biên chi tiết + lệch (off_x, off_y). Z0 = mặt trên phôi.
- Lỗ tròn (layer "6"): dao phay đầu bằng nhỏ hơn lỗ, khoan xoắn G3 bước 0.3 mm/vòng tới đáy, chạy thêm 1 vòng ở đáy.
- Khắc chữ/đường (layer "刻字", "0"...): dao vát T9, chạy đúng theo nét, cắm Z-0.1..0.15 F600, chạy F1500,
  rút G1 Z1. F1200.
- Biên ngoài (layer "91", màu đỏ): bù dao ra ngoài, chạy thuận (CW), vào dao xoắn theo biên 0.3 mm/vòng từ Z0.2,
  sâu = dày phôi − da chừa 0.3 mm (giữ chi tiết dính tấm), thêm 1 vòng ở đáy. Làm cuối cùng.
- Đổi dao: M5 / G91 G0 G28 Z0. M9 / A0. / M01. Kết thúc: G28 X0. Y0. A0. / M30.
"""
from __future__ import annotations

import datetime as _dt
import json
import math
import os
import re
import unicodedata
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from .geom import (Pt, Seg, arc_from_bulge, bbox, chain_segments, circle_segs, dist, loop_area, loop_polygon,
                   offset_loop, reverse_loop, rotate_loop_start)

# Thao tác gán cho từng layer
OP_CUT, OP_DRILL, OP_ENGRAVE, OP_IGNORE = "cut", "drill", "engrave", "ignore"
OP_NAMES = {OP_CUT: "Cắt biên (xuyên)", OP_DRILL: "Lỗ tròn (khoan xoắn)", OP_ENGRAVE: "Khắc theo nét",
            OP_IGNORE: "Bỏ qua"}


# ====================================================================== tham số
@dataclass
class Tool:
    no: int
    kind: str = "flat"          # flat | chamfer
    dia: float = 3.0
    rpm: int = 10000
    feed: float = 2000.0        # F chạy dao
    plunge: float = 2000.0      # F cắm Z

    @property
    def label(self) -> str:
        return f"{self.dia:g} {'CHAMFER MILL' if self.kind == 'chamfer' else 'FLAT ENDMILL'}"


def default_tools() -> List[Tool]:
    return [Tool(1, "flat", 6.0, 9500, 3000, 2000), Tool(3, "flat", 3.0, 10000, 2000, 2000),
            Tool(9, "chamfer", 3.0, 9500, 1500, 600)]


@dataclass
class Params:
    material: str = "ACRYLIC"
    thickness: float = 3.0
    skin: float = 0.3               # da chừa lại dưới biên/lỗ (âm = cắt lố xuống)
    engrave_depth: float = 0.1
    chamfer_outline: bool = False   # vát mép biên bằng dao vát
    chamfer_depth: float = 0.1
    helix_pitch: float = 0.3
    ramp_pitch: float = 0.3
    safe_z: float = 1.0
    approach_z: float = 0.2
    retract_feed: float = 1200.0
    off_x: float = 10.0
    off_y: float = 10.0
    cut_tool: int = 1
    engrave_tool: int = 9
    drill_ratio: float = 0.6        # dao khoan xoắn ≤ 0.6 × Ø lỗ
    auto_tool: bool = True          # tự hạ dao cắt biên khi góc lõm nhỏ
    line_numbers: bool = True
    a_axis: bool = True
    coolant: bool = True
    tools: List[Tool] = field(default_factory=default_tools)
    layer_ops: Dict[str, str] = field(default_factory=dict)   # nhớ thao tác theo tên layer

    @property
    def cut_depth(self) -> float:
        return round(self.thickness - self.skin, 4)

    def tool(self, no: int) -> Optional[Tool]:
        return next((t for t in self.tools if t.no == no), None)

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False, indent=1)

    @classmethod
    def from_dict(cls, d: dict) -> "Params":
        p = cls()
        for k, v in (d or {}).items():
            if k == "tools":
                p.tools = [Tool(**t) for t in v]
            elif hasattr(p, k):
                setattr(p, k, v)
        return p


def config_path() -> Path:
    base = os.environ.get("DXFNC_DATA") or os.path.join(os.environ.get("APPDATA") or str(Path.home() / ".config"),
                                                        "DXFtoNC")
    return Path(base) / "settings.json"


def load_params() -> Params:
    try:
        return Params.from_dict(json.loads(config_path().read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError):
        return Params()


def save_params(p: Params) -> None:
    f = config_path()
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(p.to_json(), encoding="utf-8")


# ====================================================================== đọc DXF
@dataclass
class Item:
    layer: str
    segs: List[Seg]
    circle: Optional[Tuple[Pt, float]] = None   # (tâm, bán kính) nếu là CIRCLE


@dataclass
class LayerInfo:
    name: str
    color: int
    count: int = 0
    circles: int = 0
    texts: int = 0
    dims: int = 0
    op: str = OP_ENGRAVE


@dataclass
class DxfData:
    path: str
    items: List[Item]
    layers: Dict[str, LayerInfo]


def _wcs(ocs, p) -> Pt:
    v = ocs.to_wcs((p[0], p[1], 0.0)) if ocs is not None else p
    return (float(v[0]), float(v[1]))


def _entity_items(e, layer: str, out: List[Item], info: LayerInfo) -> None:
    t = e.dxftype()
    flip = False
    ocs = None
    try:
        ext = e.dxf.get("extrusion", (0, 0, 1))
        if ext is not None and abs(ext[2] - 1) > 1e-9:
            ocs = e.ocs()
            flip = ext[2] < 0
    except Exception:  # noqa: BLE001
        pass
    if t == "LINE":
        p0, p1 = (e.dxf.start.x, e.dxf.start.y), (e.dxf.end.x, e.dxf.end.y)
        if dist(p0, p1) > 1e-6:
            out.append(Item(layer, [Seg("L", p0, p1)]))
    elif t == "CIRCLE":
        c = _wcs(ocs, e.dxf.center)
        r = float(e.dxf.radius)
        if r > 1e-6:
            out.append(Item(layer, circle_segs(c, r), (c, r)))
            info.circles += 1
    elif t == "ARC":
        c = _wcs(ocs, e.dxf.center)
        r = float(e.dxf.radius)
        a0, a1 = math.radians(e.dxf.start_angle), math.radians(e.dxf.end_angle)
        p0 = _wcs(ocs, (e.dxf.center.x + r * math.cos(a0), e.dxf.center.y + r * math.sin(a0)))
        p1 = _wcs(ocs, (e.dxf.center.x + r * math.cos(a1), e.dxf.center.y + r * math.sin(a1)))
        if r > 1e-6:
            out.append(Item(layer, [Seg("A", p0, p1, c, not flip)]))
    elif t == "LWPOLYLINE":
        pts = list(e.get_points("xyb"))
        if e.closed and len(pts) > 1:
            pts.append(pts[0])
        segs = []
        for (x0, y0, b), (x1, y1, _) in zip(pts, pts[1:]):
            p0, p1 = _wcs(ocs, (x0, y0)), _wcs(ocs, (x1, y1))
            if dist(p0, p1) > 1e-6:
                s = arc_from_bulge(p0, p1, -b if flip else b)
                segs.append(s)
        if segs:
            out.append(Item(layer, segs))
    elif t in ("POLYLINE", "SPLINE", "ELLIPSE"):
        try:
            if t == "POLYLINE" and e.is_2d_polyline:
                vs = list(e.vertices)
                pts = [(v.dxf.location.x, v.dxf.location.y, v.dxf.get("bulge", 0.0)) for v in vs]
                if e.is_closed and pts:
                    pts.append(pts[0])
                segs = [arc_from_bulge(_wcs(ocs, a[:2]), _wcs(ocs, b[:2]), -a[2] if flip else a[2])
                        for a, b in zip(pts, pts[1:]) if dist(a[:2], b[:2]) > 1e-6]
            else:
                pts = [(p.x, p.y) for p in e.flattening(0.01)] if t != "POLYLINE" else \
                    [(p.x, p.y) for p in e.points()]
                segs = [Seg("L", a, b) for a, b in zip(pts, pts[1:]) if dist(a, b) > 1e-6]
            if segs:
                out.append(Item(layer, segs))
        except Exception:  # noqa: BLE001
            pass
    elif t in ("TEXT", "MTEXT", "ATTRIB"):
        info.texts += 1
        return
    elif t in ("DIMENSION", "LEADER", "MLEADER", "HATCH", "SOLID"):
        info.dims += 1
        return
    else:
        return
    info.count += 1


def _guess_op(li: LayerInfo) -> str:
    n = li.name.lower()
    if li.count == 0 or li.dims >= li.count:
        return OP_IGNORE
    if any(k in n for k in ("khung", "frame", "border", "title", "defpoints", "dim", "kich thuoc", "kích thước")):
        return OP_IGNORE
    if any(k in n for k in ("刻字", "khac", "khắc", "engrave", "text", "chu")):
        return OP_ENGRAVE
    if n in ("91", "cut", "bien", "biên", "outline", "contour") or li.color == 1:
        return OP_CUT
    if n == "6" or li.color == 6 or (li.circles and li.circles == li.count and n not in ("0",)):
        return OP_DRILL
    return OP_ENGRAVE


def read_dxf(path, remembered: Optional[Dict[str, str]] = None) -> DxfData:
    import ezdxf
    try:
        doc = ezdxf.readfile(str(path))
    except ezdxf.DXFStructureError:
        from ezdxf import recover
        doc, _ = recover.readfile(str(path))
    msp = doc.modelspace()
    layers: Dict[str, LayerInfo] = {}

    def info(name: str) -> LayerInfo:
        if name not in layers:
            col = 7
            try:
                col = abs(int(doc.layers.get(name).color))
            except Exception:  # noqa: BLE001
                pass
            layers[name] = LayerInfo(name, col)
        return layers[name]

    items: List[Item] = []

    def walk(entities, parent_layer: Optional[str], depth: int) -> None:
        for e in entities:
            layer = e.dxf.get("layer", "0")
            if parent_layer is not None and layer == "0":
                layer = parent_layer
            if e.dxftype() == "INSERT":
                if depth < 8:
                    try:
                        walk(e.virtual_entities(), layer, depth + 1)
                    except Exception:  # noqa: BLE001
                        pass
                continue
            _entity_items(e, layer, items, info(layer))

    walk(msp, None, 0)
    for li in layers.values():
        li.op = (remembered or {}).get(li.name) or _guess_op(li)
    return DxfData(str(path), items, layers)


# ====================================================================== đường dao
@dataclass
class Move:
    g: int                       # 0,1,2,3
    x: Optional[float] = None
    y: Optional[float] = None
    z: Optional[float] = None
    i: Optional[float] = None
    j: Optional[float] = None
    f: Optional[float] = None


@dataclass
class Operation:
    name: str
    tool: Tool
    kind: str                     # drill | engrave | cut
    moves: List[Move] = field(default_factory=list)
    count: int = 0


@dataclass
class Program:
    ops: List[Operation]
    warnings: List[str]
    origin: Pt                    # điểm DXF ứng với X0 Y0
    size: Tuple[float, float]     # kích thước biên chi tiết
    source: str = ""

    def stats(self) -> dict:
        """Chiều dài cắt / chạy nhanh và thời gian ước tính (phút, chạy nhanh 10 m/ph)."""
        cut = rapid = minutes = 0.0
        pos = [0.0, 0.0, 1.0]
        f = 1000.0
        for op in self.ops:
            for m in op.moves:
                nx = pos[0] if m.x is None else m.x
                ny = pos[1] if m.y is None else m.y
                nz = pos[2] if m.z is None else m.z
                if m.f:
                    f = m.f
                if m.g in (2, 3) and m.i is not None:
                    c = (pos[0] + m.i, pos[1] + (m.j or 0))
                    r = math.hypot(m.i, m.j or 0)
                    s = Seg("A", (pos[0], pos[1]), (nx, ny), c, m.g == 3)
                    L = math.hypot(abs(s.sweep) * r, nz - pos[2])
                else:
                    L = math.dist(pos, (nx, ny, nz))
                if m.g == 0:
                    rapid += L
                    minutes += L / 10000
                else:
                    cut += L
                    minutes += L / max(f, 1)
                pos = [nx, ny, nz]
        return {"cut_m": cut / 1000, "rapid_m": rapid / 1000, "minutes": minutes * 1.1 + 0.3 * len(self.ops)}


def _seg_moves(s: Seg, f: Optional[float], z: Optional[float] = None) -> Move:
    if s.kind == "L":
        return Move(1, s.p1[0], s.p1[1], z, f=f)
    return Move(3 if s.ccw else 2, s.p1[0], s.p1[1], z, s.c[0] - s.p0[0], s.c[1] - s.p0[1], f)


def _helix_hole(c: Pt, d_hole: float, tool: Tool, depth: float, p: Params) -> List[Move]:
    r = (d_hole - tool.dia) / 2
    mv = [Move(0, c[0] + r, c[1])] if r > 0.02 else [Move(0, c[0], c[1])]
    if r <= 0.02:   # dao bằng lỗ: cắm thẳng
        mv += [Move(1, z=p.approach_z, f=tool.plunge), Move(1, z=-depth, f=tool.plunge / 3),
               Move(1, z=p.safe_z, f=p.retract_feed)]
        return mv
    mv.append(Move(1, z=p.approach_z, f=tool.feed))
    z = p.approach_z
    q = [(c[0], c[1] + r), (c[0] - r, c[1]), (c[0], c[1] - r), (c[0] + r, c[1])]
    k = 0
    cur = (c[0] + r, c[1])
    dz = max(p.helix_pitch, 0.02) / 4
    while z > -depth + 1e-9:
        z = max(z - dz, -depth)
        nxt = q[k % 4]
        mv.append(Move(3, nxt[0], nxt[1], round(z, 4), c[0] - cur[0], c[1] - cur[1]))
        cur = nxt
        k += 1
    for _ in range(4):   # 1 vòng sạch đáy
        nxt = q[k % 4]
        mv.append(Move(3, nxt[0], nxt[1], None, c[0] - cur[0], c[1] - cur[1]))
        cur = nxt
        k += 1
    mv.append(Move(1, z=p.safe_z, f=p.retract_feed))
    return mv


def _contour(loop: List[Seg], tool: Tool, depth: float, p: Params) -> List[Move]:
    """Vào dao xoắn theo biên (ramp) rồi chạy 1 vòng ở đáy."""
    loop = rotate_loop_start(loop)
    perim = sum(s.length for s in loop)
    start = loop[0].p0
    mv = [Move(0, start[0], start[1]), Move(1, z=p.approach_z, f=tool.plunge)]
    first_f: Optional[float] = tool.feed
    slope = max(p.ramp_pitch, 0.02) / max(perim, 1e-6)
    z = p.approach_z
    n = len(loop)
    k = 0
    while True:
        s = loop[k % n]
        dz = slope * s.length
        if z - dz <= -depth + 1e-9:
            t = (z + depth) / dz if dz > 0 else 1.0
            t = min(max(t, 0.0), 1.0)
            if t > 1e-6:
                a, b = s.split(t) if t < 1 - 1e-6 else (s, None)
                mv.append(_seg_moves(a, first_f, -depth))
                first_f = None
            else:
                a, b = None, s
            i = k % n
            lap = ([b] if b is not None else []) + loop[i + 1:] + loop[:i] + ([a] if a is not None else [])
            if a is None:
                lap = [s] + loop[i + 1:] + loop[:i]
            for seg in lap:
                if seg.length > 1e-6:
                    mv.append(_seg_moves(seg, first_f, None))
                    first_f = None
            break
        z -= dz
        mv.append(_seg_moves(s, first_f, round(z, 4)))
        first_f = None
        k += 1
        if k > n * 1000:
            break
    mv.append(Move(1, z=p.safe_z, f=p.retract_feed))
    return mv


def _engrave_moves(chains: List[List[Seg]], tool: Tool, depth: float, p: Params) -> List[Move]:
    mv: List[Move] = []
    for ch in chains:
        mv.append(Move(0, ch[0].p0[0], ch[0].p0[1]))
        mv.append(Move(1, z=-depth, f=tool.plunge))
        f: Optional[float] = tool.feed
        for s in ch:
            mv.append(_seg_moves(s, f))
            f = None
        mv.append(Move(1, z=p.safe_z, f=p.retract_feed))
    return mv


def _order_chains(chains: List[Tuple[List[Seg], bool]], start: Pt = (0.0, 0.0)) -> List[List[Seg]]:
    """Sắp các nét khắc theo láng giềng gần nhất (giảm chạy không), được đảo chiều nét hở."""
    import numpy as np
    if not chains:
        return []
    P0 = np.array([c[0][0].p0 for c in chains], float)
    P1 = np.array([c[0][-1].p1 for c in chains], float)
    closed = np.array([c[1] for c in chains])
    left = np.ones(len(chains), bool)
    cur = np.array(start, float)
    out = []
    for _ in range(len(chains)):
        d0 = np.hypot(*(P0 - cur).T)
        d1 = np.where(closed, np.inf, np.hypot(*(P1 - cur).T))
        d0[~left] = np.inf
        d1[~left] = np.inf
        i0, i1 = int(d0.argmin()), int(d1.argmin())
        if d1[i1] < d0[i0]:
            ch = reverse_loop(chains[i1][0])
            left[i1] = False
        else:
            ch = chains[i0][0]
            left[i0] = False
        out.append(ch)
        cur = np.array(ch[-1].p1)
    return out


def _inside_mask(points: Sequence[Pt], polys: List[List[Pt]]):
    import numpy as np
    from matplotlib.path import Path as MPath
    pts = np.asarray(points, float).reshape(-1, 2)
    m = np.zeros(len(pts), bool)
    for poly in polys:
        m |= MPath(np.asarray(poly)).contains_points(pts, radius=1e-6) | \
            MPath(np.asarray(poly)).contains_points(pts, radius=-1e-6)
    return m


def plan(data: DxfData, p: Params, layer_ops: Optional[Dict[str, str]] = None) -> Program:
    ops_of = {n: (layer_ops or {}).get(n, li.op) for n, li in data.layers.items()}
    warns: List[str] = []
    cut_segs: List[Seg] = []
    drill_items: List[Item] = []
    eng_segs: List[Seg] = []
    for it in data.items:
        op = ops_of.get(it.layer, OP_IGNORE)
        if op == OP_CUT:
            cut_segs.extend(it.segs)
        elif op == OP_DRILL:
            if it.circle:
                drill_items.append(it)
            else:
                cut_segs.extend(it.segs)
        elif op == OP_ENGRAVE:
            eng_segs.extend(it.segs)

    # --- vòng biên
    loops = []
    for ch, closed in chain_segments(cut_segs, 0.02):
        if closed:
            loops.append(ch)
        elif sum(s.length for s in ch) > 0.5:
            a = ch[0].p0
            warns.append(f"Biên cắt bị hở tại X{a[0]:.2f} Y{a[1]:.2f} (dài {sum(s.length for s in ch):.1f} mm) "
                         "-> bỏ qua, hãy nối kín trong CAD")
    polys = [loop_polygon(lp) for lp in loops]
    areas = [abs(loop_area(lp)) for lp in loops]
    nest = []
    for i, lp in enumerate(loops):
        probe = lp[0].point_at(0.5)
        nest.append(sum(1 for j, pg in enumerate(polys) if j != i and areas[j] > areas[i]
                        and _inside_mask([probe], [pg])[0]))
    outer = [i for i in range(len(loops)) if nest[i] % 2 == 0]
    inner = [i for i in range(len(loops)) if nest[i] % 2 == 1]
    region = [polys[i] for i in outer]
    if not loops:
        warns.append("Không có biên cắt kín (layer 'Cắt biên') -> chỉ khoan/khắc, gốc theo khung bao hình")

    # lỗ tròn nằm trên layer cắt biên (vòng trong là đường tròn) -> khoan xoắn như lỗ
    for i in list(inner):
        lp = loops[i]
        if all(s.kind == "A" for s in lp) and len({(round(s.c[0], 3), round(s.c[1], 3)) for s in lp}) == 1 \
                and abs(sum(s.sweep for s in lp)) > 6.2:
            drill_items.append(Item("", lp, (lp[0].c, lp[0].r)))
            inner.remove(i)

    # --- gốc tọa độ
    if region:
        bb = bbox([pt for pg in region for pt in pg])
    else:
        pts = [s.p0 for s in eng_segs + cut_segs] + [it.circle[0] for it in drill_items]
        if not pts:
            return Program([], warns + ["Không có hình nào để gia công (kiểm tra gán layer)"], (0, 0), (0, 0),
                           data.path)
        bb = bbox(pts)
    ox, oy = bb[0] - p.off_x, bb[1] - p.off_y
    size = (bb[2] - bb[0], bb[3] - bb[1])
    tr = lambda s: s.translated(-ox, -oy)  # noqa: E731

    # lọc theo vùng chi tiết (khung bản vẽ, chữ ngoài chi tiết... tự bỏ)
    if region:
        if eng_segs:
            mids = [s.point_at(0.5) for s in eng_segs]
            mask = _inside_mask(mids, region)
            dropped = len(eng_segs) - int(mask.sum())
            eng_segs = [s for s, m in zip(eng_segs, mask) if m]
            if dropped:
                warns.append(f"Bỏ {dropped} nét khắc nằm ngoài biên chi tiết (khung bản vẽ, ghi chú...)")
        if drill_items:
            mask = _inside_mask([it.circle[0] for it in drill_items], region)
            dropped = len(drill_items) - int(mask.sum())
            drill_items = [it for it, m in zip(drill_items, mask) if m]
            if dropped:
                warns.append(f"Bỏ {dropped} lỗ nằm ngoài biên chi tiết")

    # bỏ nét khắc trùng nhau
    seen = set()
    uniq = []
    for s in eng_segs:
        m = s.point_at(0.5)
        k = tuple(sorted([(round(s.p0[0], 3), round(s.p0[1], 3)), (round(s.p1[0], 3), round(s.p1[1], 3))])) + \
            (round(m[0], 3), round(m[1], 3))
        if k not in seen:
            seen.add(k)
            uniq.append(s)
    if len(uniq) < len(eng_segs):
        warns.append(f"Bỏ {len(eng_segs) - len(uniq)} nét khắc trùng lặp")
    eng_segs = [tr(s) for s in uniq]

    depth = p.cut_depth
    if depth <= 0:
        warns.append("Chiều sâu cắt ≤ 0 (da chừa ≥ dày phôi) -> kiểm tra tham số")
    ops: List[Operation] = []
    flats = sorted([t for t in p.tools if t.kind == "flat"], key=lambda t: -t.dia)

    # --- 1. lỗ tròn
    by_tool: Dict[int, List[Move]] = {}
    cnt: Dict[int, int] = {}
    holes = sorted(drill_items, key=lambda it: (round(-it.circle[0][1], 1), it.circle[0][0]))
    for it in holes:
        (cx, cy), r = it.circle
        d = 2 * r
        t = next((t for t in flats if t.dia <= d * p.drill_ratio + 1e-9), None)
        if t is None:   # lỗ nhỏ: dao nhỏ hơn lỗ ≥ 0.3 mm vẫn khoan xoắn được
            t = next((t for t in flats if t.dia <= d - 0.3 + 1e-9), None)
        if t is None:   # dao bằng lỗ: cắm thẳng
            t = next((t for t in flats if abs(t.dia - d) <= 0.05), None)
        if t is None:
            warns.append(f"Lỗ Ø{d:.2f} tại X{cx - ox:.2f} Y{cy - oy:.2f}: không có dao phù hợp -> bỏ qua")
            continue
        by_tool.setdefault(t.no, []).extend(_helix_hole((cx - ox, cy - oy), d, t, depth, p))
        cnt[t.no] = cnt.get(t.no, 0) + 1
    for no, mv in by_tool.items():
        ops.append(Operation(f"LO TRON {cnt[no]} LO", p.tool(no), "drill", mv, cnt[no]))

    # --- 2. khắc
    et = p.tool(p.engrave_tool)
    chamfer_segs = []
    if p.chamfer_outline and loops:
        for i in outer + inner:
            chamfer_segs.extend(tr(s) for s in loops[i])
    if (eng_segs or chamfer_segs) and et is None:
        warns.append(f"Không có dao khắc T{p.engrave_tool} trong danh sách dao -> bỏ khắc")
    elif eng_segs or chamfer_segs:
        mv: List[Move] = []
        n = 0
        if eng_segs:
            chains = _order_chains(chain_segments(eng_segs, 0.005))
            mv += _engrave_moves(chains, et, p.engrave_depth, p)
            n += len(chains)
        if chamfer_segs:
            chains = [c for c, _ in chain_segments(chamfer_segs, 0.02)]
            mv += _engrave_moves(chains, et, p.chamfer_depth, p)
            n += len(chains)
        ops.append(Operation(f"KHAC {n} NET", et, "engrave", mv, n))

    # --- 3. cắt biên: vòng trong trước, vòng ngoài sau
    if loops:
        ct = p.tool(p.cut_tool) or (flats[0] if flats else None)
        if ct is None:
            warns.append("Không có dao phay đầu bằng để cắt biên")
        else:
            oriented = []
            for i in inner + outer:
                lp = [tr(s) for s in loops[i]]
                a = loop_area(lp)
                want_ccw = i in inner
                if (a > 0) != want_ccw:
                    lp = reverse_loop(lp)
                oriented.append((i in inner, lp))
            min_conc = min([s.r for _, lp in oriented for s in lp if s.kind == "A" and s.ccw] or [math.inf])
            if p.auto_tool and ct.dia / 2 > min_conc + 1e-6:
                smaller = next((t for t in flats if t.dia / 2 <= min_conc + 1e-6), None)
                if smaller and smaller.no != ct.no:
                    warns.append(f"Góc lõm nhỏ nhất R{min_conc:.2f} < bán kính dao T{ct.no} Ø{ct.dia:g} "
                                 f"-> tự đổi sang T{smaller.no} Ø{smaller.dia:g}")
                    ct = smaller
            mv = []
            n_in = n_out = 0
            for is_in, lp in oriented:
                path, w = offset_loop(lp, ct.dia / 2)
                for x in w:
                    warns.append(f"Biên {'trong' if is_in else 'ngoài'}: {x}")
                if not path:
                    continue
                mv += _contour(path, ct, depth, p)
                n_in += is_in
                n_out += not is_in
            name = f"CAT BIEN NGOAI {n_out}" + (f" + HOC TRONG {n_in}" if n_in else "")
            ops.append(Operation(name, ct, "cut", mv, n_in + n_out))

    return Program(ops, warns, (ox, oy), size, data.path)


# ====================================================================== xuất NC
def fmt(v: float) -> str:
    """Kiểu Mastercam: 1. / .2 / -.15 / 403.5 / 0."""
    v = round(v, 3)
    if v == 0:
        return "0."
    s = f"{v:.3f}".rstrip("0")
    if s.startswith("0."):
        s = s[1:]
    elif s.startswith("-0."):
        s = "-" + s[2:]
    return s


def ascii_upper(text: str) -> str:
    t = unicodedata.normalize("NFKD", str(text)).replace("đ", "d").replace("Đ", "D")
    t = "".join(ch for ch in t if not unicodedata.combining(ch))
    t = re.sub(r"[^A-Za-z0-9 .,_:/+\-=]", "_", t).upper()
    return t


def write_nc(prog: Program, p: Params, name: str = "", now: Optional[_dt.datetime] = None) -> str:
    now = now or _dt.datetime.now()
    lines: List[str] = ["%",
                        f"(DATE=DD-MM-YY - {now:%d-%m-%y} TIME=HH:MM - {now:%H:%M})",
                        f"(DXF FILE - {ascii_upper(name or Path(prog.source).name)})",
                        f"(MATERIAL - {ascii_upper(p.material)} {p.thickness:g}MM)",
                        f"(SIZE - {prog.size[0]:.2f} X {prog.size[1]:.2f}  G54 = GOC DUOI TRAI "
                        f"- {fmt(p.off_x)} / {fmt(p.off_y)})"]
    seen = []
    for op in prog.ops:
        if op.tool.no not in seen:
            seen.append(op.tool.no)
            lines.append(f"( T{op.tool.no} | {op.tool.label} | H{op.tool.no} )")
    n = [100]

    def L(s: str) -> None:
        if p.line_numbers:
            lines.append(f"N{n[0]} {s}")
            n[0] += 10
            if n[0] > 99990:
                n[0] = 10
        else:
            lines.append(s)

    a = " A0." if p.a_axis else ""
    L("G21")
    L("G0 G17 G40 G49 G80 G90")
    for k, op in enumerate(prog.ops):
        t = op.tool
        first = next((m for m in op.moves if m.g == 0), Move(0, 0.0, 0.0))
        lines.append(f"( {ascii_upper(op.name)} )")
        L(f"T{t.no} M6")
        L(f"G0 G90 {'G17 ' if k else ''}G54 X{fmt(first.x)} Y{fmt(first.y)}{a} S{t.rpm} M3")
        L(f"G43 H{t.no} Z{fmt(p.safe_z)}{' M8' if p.coolant else ''}")
        st = {"g": 0, "x": first.x, "y": first.y, "z": p.safe_z, "f": None}
        for m in op.moves[1:] if op.moves and op.moves[0] is first else op.moves:
            w = []
            if m.g != st["g"]:
                w.append(f"G{m.g}")
            for ax in ("x", "y", "z"):
                v = getattr(m, ax)
                if v is not None and (st[ax] is None or round(v, 3) != round(st[ax], 3)):
                    w.append(f"{ax.upper()}{fmt(v)}")
                    st[ax] = v
            if m.g in (2, 3):
                w.append(f"I{fmt(m.i or 0)}")
                w.append(f"J{fmt(m.j or 0)}")
            if m.f is not None and m.g != 0 and m.f != st["f"]:
                w.append(f"F{fmt(m.f)}")
                st["f"] = m.f
            if not w or (len(w) == 1 and w[0].startswith("G")):
                continue
            st["g"] = m.g
            L(" ".join(w))
        L("M5")
        L(f"G91 G0 G28 Z0.{' M9' if p.coolant else ''}")
        if k < len(prog.ops) - 1:
            if p.a_axis:
                L("A0.")
            L("M01")
    L(f"G28 X0. Y0.{a}")
    L("M30")
    lines.append("%")
    return "\n".join(lines) + "\n"


def nc_name(dxf_path) -> str:
    return f"TOP-{Path(dxf_path).stem}.NC"


def convert(dxf_path, out_path=None, p: Optional[Params] = None) -> Tuple[Path, Program]:
    """Dùng từ dòng lệnh: DXF → file NC bên cạnh (TOP-<tên>.NC)."""
    p = p or load_params()
    data = read_dxf(dxf_path, p.layer_ops)
    prog = plan(data, p)
    out = Path(out_path) if out_path else Path(dxf_path).with_name(nc_name(dxf_path))
    out.write_text(write_nc(prog, p, Path(dxf_path).name), encoding="ascii", errors="replace", newline="\r\n")
    return out, prog
