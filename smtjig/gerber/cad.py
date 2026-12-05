"""Đọc dữ liệu CAD thông minh: ODB++ (thư mục / .tgz) và IPC-2581 (.xml / .cvg).

Khác Gerber, hai định dạng này mang sẵn tọa độ linh kiện, kích thước gói (package) và
chiều cao thân (nếu bên thiết kế có nhập), nên không cần dò gốc tọa độ PnP.

Kết quả trả về ``CadResult`` (tọa độ mm, gốc theo file); ``board.analyze_board`` sẽ dời
gốc về góc dưới-trái bảng mạch và tra thư viện linh kiện như với Gerber.

Hỗ trợ:
- ODB++: matrix/matrix, steps/*/profile, layers/*/features (pad P, surface S), lớp khoan,
  components (CMP), eda/data (PKG), stephdr (STEP-REPEAT — panel), file nén .Z.
- IPC-2581 rev A/B/C: Content/Dictionary*, CadHeader units, Layer, Step/Profile,
  Package (Outline + height), Component, LayerFeature (Pad/Features/Hole), StepRepeat, Bom.
"""
from __future__ import annotations

import math
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Optional

from smtjig.models import Component, Hole, Pad, Point, Polygon

from .gerber import StepRepeat

ARC_STEP_DEG = 5.0
MAX_PAD = 30.0                       # vùng lớn hơn (mm) coi là phủ đồng, không phải pad


@dataclass
class CadResult:
    name: str = ""
    outline: Polygon = field(default_factory=list)
    holes: list[Hole] = field(default_factory=list)
    pads: list[Pad] = field(default_factory=list)
    components: list[Component] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    thickness: Optional[float] = None
    panel: Optional[StepRepeat] = None
    fmt: str = ""

    def transformed(self, x: float, y: float, angle: float = 0.0, mirror: bool = False,
                    suffix: str = "") -> "CadResult":
        """Bản sao đã xoay (độ, ngược chiều kim đồng hồ) + dời — dùng khi trải panel."""
        a = math.radians(angle)
        ca, sa = math.cos(a), math.sin(a)

        def tp(px: float, py: float) -> Point:
            if mirror:
                px = -px
            return x + px * ca - py * sa, y + px * sa + py * ca

        out = CadResult(name=self.name)
        out.outline = [tp(*p) for p in self.outline]
        out.holes = [Hole(*tp(h.x, h.y), h.d, h.plated) for h in self.holes]
        for p in self.pads:
            nx, ny = tp(p.x, p.y)
            w, h = _rot_box(p.w, p.h, angle)
            side = p.side if not mirror else ("bottom" if p.side == "top" else "top")
            out.pads.append(Pad(nx, ny, w, h, side, p.shape))
        for c in self.components:
            n = Component(**{k: getattr(c, k) for k in c.__dataclass_fields__})
            n.x, n.y = tp(c.x, c.y)
            n.rotation = (c.rotation + angle) % 360
            if suffix:
                n.ref = c.ref + suffix
            if mirror:
                n.side = "bottom" if c.side == "top" else "top"
            out.components.append(n)
        return out

    def extend(self, other: "CadResult") -> None:
        self.holes += other.holes
        self.pads += other.pads
        self.components += other.components


# ---------------------------------------------------------------- tiện ích chung
def _rot_box(w: float, h: float, deg: float) -> tuple[float, float]:
    """Khung bao của hình chữ nhật w×h sau khi xoay deg độ."""
    d = deg % 180
    if abs(d) < 1e-6:
        return w, h
    if abs(d - 90) < 1e-6:
        return h, w
    a = math.radians(deg)
    c, s = abs(math.cos(a)), abs(math.sin(a))
    return w * c + h * s, w * s + h * c


def _arc(x0, y0, x1, y1, cx, cy, cw: bool) -> list[Point]:
    """Rời rạc cung từ (x0,y0) đến (x1,y1) quanh tâm (cx,cy); không gồm điểm đầu."""
    r = math.hypot(x0 - cx, y0 - cy)
    if r < 1e-9:
        return [(x1, y1)]
    a0 = math.atan2(y0 - cy, x0 - cx)
    a1 = math.atan2(y1 - cy, x1 - cx)
    d = a1 - a0
    full = abs(x0 - x1) < 1e-9 and abs(y0 - y1) < 1e-9
    if full:
        d = -2 * math.pi if cw else 2 * math.pi
    elif cw:
        while d >= 0:
            d -= 2 * math.pi
    else:
        while d <= 0:
            d += 2 * math.pi
    n = max(2, int(math.ceil(abs(math.degrees(d)) / ARC_STEP_DEG)))
    pts = [(cx + r * math.cos(a0 + d * k / n), cy + r * math.sin(a0 + d * k / n)) for k in range(1, n)]
    pts.append((x1, y1))
    return pts


def _bbox(pts: Iterable[Point]) -> Optional[tuple[float, float, float, float]]:
    pts = list(pts)
    if not pts:
        return None
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return min(xs), min(ys), max(xs), max(ys)


def _area(poly: Polygon) -> float:
    s = 0.0
    for i in range(len(poly)):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % len(poly)]
        s += x1 * y2 - x2 * y1
    return abs(s) / 2


def _drop_via_pads(pads: list[Pad], holes: list[Hole]) -> list[Pad]:
    """Bỏ pad trùng tâm lỗ via (khi lấy pad từ lớp đồng)."""
    cells: dict[tuple[int, int], list[Hole]] = {}
    for h in holes:
        cells.setdefault((round(h.x), round(h.y)), []).append(h)
    out = []
    for p in pads:
        hit = False
        for i in (-1, 0, 1):
            for j in (-1, 0, 1):
                for h in cells.get((round(p.x) + i, round(p.y) + j), ()):
                    if abs(h.x - p.x) < 0.05 and abs(h.y - p.y) < 0.05:
                        hit = True
        if not hit:
            out.append(p)
    return out


# ================================================================ nhận diện
def is_ipc2581(p: Path) -> bool:
    try:
        with open(p, "rb") as f:
            head = f.read(4096).decode("utf-8", errors="replace")
    except OSError:
        return False
    return "<IPC-2581" in head or "webstds.ipc.org/2581" in head


def is_odb_file(p: Path) -> bool:
    """File thuộc một cây thư mục ODB++ (nằm dưới thư mục có matrix/matrix)."""
    return _odb_root(p) is not None


def _odb_root(p: Path) -> Optional[Path]:
    p = Path(p)
    for d in list(p.parents)[:8]:
        if (d / "matrix" / "matrix").is_file() or (d / "matrix" / "matrix.Z").is_file():
            return d
    return None


def find_cad_source(files: Iterable[Path]) -> Optional[Path]:
    """Trả thư mục gốc ODB++ hoặc file IPC-2581 nếu có trong bộ file, ngược lại None."""
    files = [Path(f) for f in files]
    for f in files:
        if f.is_dir() and ((f / "matrix" / "matrix").is_file() or (f / "matrix" / "matrix.Z").is_file()):
            return f
        r = _odb_root(f) if f.is_file() else None
        if r is not None:
            return r
    for f in files:
        if f.is_file() and f.suffix.lower() in (".xml", ".cvg", ".ipc") and is_ipc2581(f):
            return f
    return None


def load_cad(src: Path) -> CadResult:
    src = Path(src)
    try:
        if src.is_dir():
            return load_odb(src)
        return load_ipc2581(src)
    except Exception as e:  # noqa: BLE001
        return CadResult(warnings=[f"Lỗi đọc file CAD {src.name}: {e}"])


# ================================================================ IPC-2581
_UNIT = {"MILLIMETER": 1.0, "MM": 1.0, "INCH": 25.4, "MICRON": 0.001, "MIL": 0.0254}


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _kids(e: ET.Element, name: str) -> list[ET.Element]:
    return [c for c in e if _local(c.tag) == name]


def _kid(e: ET.Element, name: str) -> Optional[ET.Element]:
    for c in e:
        if _local(c.tag) == name:
            return c
    return None


def _f(e: Optional[ET.Element], attr: str, default: float = 0.0) -> float:
    if e is None:
        return default
    v = e.get(attr)
    try:
        return float(v) if v not in (None, "") else default
    except ValueError:
        return default


def _ipc_poly(e: ET.Element, k: float) -> Polygon:
    """Polygon IPC-2581 (PolyBegin / PolyStepSegment / PolyStepCurve) -> danh sách điểm (mm)."""
    pts: Polygon = []
    for c in e:
        t = _local(c.tag)
        x, y = _f(c, "x") * k, _f(c, "y") * k
        if t == "PolyBegin":
            pts = [(x, y)]
        elif t == "PolyStepSegment":
            pts.append((x, y))
        elif t == "PolyStepCurve" and pts:
            cx, cy = _f(c, "centerX") * k, _f(c, "centerY") * k
            cw = (c.get("clockwise") or "false").lower() == "true"
            pts.extend(_arc(pts[-1][0], pts[-1][1], x, y, cx, cy, cw))
    if len(pts) > 1 and math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) < 1e-6:
        pts = pts[:-1]
    return pts


def _ipc_prim_size(e: ET.Element, k: float) -> tuple[float, float, str]:
    """Kích thước (w, h, shape) của primitive chuẩn IPC-2581."""
    t = _local(e.tag)
    if t in ("Circle", "Donut", "Thermal", "Butterfly"):
        d = _f(e, "diameter") or _f(e, "outerDiameter")
        return d * k, d * k, "circle"
    if t in ("RectCenter", "RectRound", "RectCham", "RectCorner"):
        w, h = _f(e, "width"), _f(e, "height")
        if t == "RectCorner":
            w = abs(_f(e, "upperRightX") - _f(e, "lowerLeftX"))
            h = abs(_f(e, "upperRightY") - _f(e, "lowerLeftY"))
        return w * k, h * k, "rect"
    if t in ("Oval", "Ellipse"):
        return _f(e, "width") * k, _f(e, "height") * k, "obround"
    if t in ("Diamond", "Octagon", "Hexagon", "Triangle", "Moire"):
        w = _f(e, "width") or _f(e, "base") or _f(e, "diameter")
        h = _f(e, "height") or w
        return w * k, h * k, "poly"
    # Contour / Polygon / UserSpecial: khung bao mọi tọa độ con
    pts = [(_f(c, "x") * k, _f(c, "y") * k) for c in e.iter() if c.get("x") is not None]
    b = _bbox(pts)
    if b:
        return b[2] - b[0], b[3] - b[1], "poly"
    return 0.0, 0.0, "poly"


def load_ipc2581(path: Path) -> CadResult:
    res = CadResult(name=path.stem, fmt="IPC-2581")
    root = ET.parse(path).getroot()
    ecad = next((e for e in root.iter() if _local(e.tag) == "Ecad"), None)
    if ecad is None:
        res.warnings.append("File IPC-2581 không có phần Ecad (dữ liệu thiết kế)")
        return res
    hdr = next((e for e in ecad.iter() if _local(e.tag) == "CadHeader"), None)
    k = _UNIT.get((hdr.get("units") if hdr is not None else "MILLIMETER") or "MILLIMETER", 1.0)

    # ---- từ điển primitive
    prims: dict[str, tuple[float, float, str]] = {}
    for dic in root.iter():
        tn = _local(dic.tag)
        if not tn.startswith("Dictionary"):
            continue
        dk = _UNIT.get(dic.get("units") or "", k)
        for ent in dic:
            pid = ent.get("id")
            if not pid:
                continue
            body = list(ent)
            if body:
                prims[pid] = _ipc_prim_size(body[0], dk) if len(body) == 1 else _ipc_prim_size(ent, dk)

    def prim_of(e: ET.Element) -> tuple[float, float, str]:
        for c in e.iter():
            t = _local(c.tag)
            if t in ("StandardPrimitiveRef", "UserPrimitiveRef"):
                return prims.get(c.get("id") or "", (0.0, 0.0, "poly"))
            if t in ("Circle", "RectCenter", "RectRound", "RectCham", "Oval", "Contour", "Octagon"):
                return _ipc_prim_size(c, k)
        return 0.0, 0.0, "poly"

    # ---- lớp
    cad = next((e for e in ecad.iter() if _local(e.tag) == "CadData"), ecad)
    layers: dict[str, dict] = {}
    cond_order: list[str] = []
    for L in _kids(cad, "Layer"):
        nm = L.get("name") or ""
        fn = (L.get("layerFunction") or "").upper()
        side = (L.get("side") or "").upper()
        layers[nm] = {"func": fn, "side": side}
        if fn in ("CONDUCTOR", "SIGNAL", "PLANE", "MIXED", "CONDFILM", "CONDFOIL"):
            cond_order.append(nm)
    for i, nm in enumerate(cond_order):
        if layers[nm]["side"] not in ("TOP", "BOTTOM"):
            layers[nm]["side"] = "TOP" if i == 0 else "BOTTOM" if i == len(cond_order) - 1 else "INTERNAL"

    def side_of(nm: str) -> str:
        info = layers.get(nm, {})
        s = info.get("side", "")
        if s == "BOTTOM" or (not s and re.search(r"bot|bottom|_b$|^b_", nm, re.I)):
            return "bottom"
        if s in ("TOP", ""):
            return "top"
        return ""

    st = next((e for e in cad.iter() if _local(e.tag) == "Stackup"), None)
    if st is not None and _f(st, "overallThickness") > 0:
        res.thickness = round(_f(st, "overallThickness") * k, 3)

    # ---- bước (step) và panel
    steps = {s.get("name") or "": s for s in _kids(cad, "Step")}
    if not steps:
        res.warnings.append("File IPC-2581 không có Step")
        return res
    content = next((e for e in root.iter() if _local(e.tag) == "Content"), None)
    want = None
    if content is not None:
        refs = [e.get("name") for e in content if _local(e.tag) == "StepRef"]
        want = next((r for r in refs if r in steps), None)
    if want is None:   # ưu tiên step panel (có StepRepeat)
        want = next((n for n, s in steps.items() if _kids(s, "StepRepeat")), next(iter(steps)))

    parts_by_ref: dict[str, str] = {}
    for bi in root.iter():
        if _local(bi.tag) != "BomItem":
            continue
        pn = bi.get("OEMDesignNumberRef") or ""
        for rd in _kids(bi, "RefDes"):
            if rd.get("name"):
                parts_by_ref[rd.get("name")] = pn

    def load_step(name: str, depth: int = 0) -> CadResult:
        s = steps[name]
        r = CadResult(name=name)
        prof = _kid(s, "Profile")
        if prof is not None:
            polys = [_ipc_poly(p, k) for p in prof.iter() if _local(p.tag) == "Polygon"]
            polys = [p for p in polys if len(p) >= 3]
            if polys:
                r.outline = max(polys, key=_area)
        # package
        pkgs: dict[str, tuple[Optional[float], Optional[float], Optional[float]]] = {}
        for pk in _kids(s, "Package"):
            ol = _kid(pk, "Outline")
            L = W = None
            if ol is not None:
                pts = [(_f(c, "x") * k, _f(c, "y") * k) for c in ol.iter() if c.get("x") is not None]
                b = _bbox(pts)
                if b and b[2] - b[0] > 0 and b[3] - b[1] > 0:
                    L, W = round(b[2] - b[0], 3), round(b[3] - b[1], 3)
            H = _f(pk, "height") * k or None
            pkgs[pk.get("name") or ""] = (L, W, round(H, 3) if H else None)
        for c in _kids(s, "Component"):
            loc = _kid(c, "Location")
            xf = _kid(c, "Xform")
            ref = c.get("refDes") or "?"
            pkg = c.get("packageRef") or ""
            L, W, H = pkgs.get(pkg, (None, None, None))
            comp = Component(ref=ref, package=pkg, x=_f(loc, "x") * k, y=_f(loc, "y") * k,
                             rotation=_f(xf, "rotation") % 360,
                             side=side_of(c.get("layerRef") or "") or "top",
                             length=L, width=W, height=H,
                             is_tht=(c.get("mountType") or "").upper() in ("THMT", "THT", "PRESSFIT"),
                             part_number=c.get("part") or parts_by_ref.get(ref, ""))
            if L and W and H:
                comp.dims_source, comp.dims_confidence = "cad", 0.85
            r.components.append(comp)
        # pad / lỗ
        paste_pads: dict[str, list[Pad]] = {"top": [], "bottom": []}
        cu_pads: dict[str, list[Pad]] = {"top": [], "bottom": []}
        for lf in _kids(s, "LayerFeature"):
            lname = lf.get("layerRef") or ""
            info = layers.get(lname, {})
            fn = info.get("func", "")
            for hole in lf.iter():
                if _local(hole.tag) == "Hole":
                    plated = (hole.get("platingStatus") or "PLATED").upper() != "NONPLATED"
                    r.holes.append(Hole(_f(hole, "x") * k, _f(hole, "y") * k,
                                        _f(hole, "diameter") * k, plated))
            if fn == "DRILL" or fn.startswith("DRILL"):
                continue
            sd = side_of(lname)
            if fn in ("SOLDERPASTE", "PASTEMASK"):
                bucket = paste_pads
            elif lname in cond_order and sd in ("top", "bottom") and layers[lname]["side"] != "INTERNAL":
                bucket = cu_pads
            else:
                continue
            if sd not in bucket:
                continue
            for st_ in lf.iter():
                if _local(st_.tag) != "Set":
                    continue
                for pe in st_:
                    if _local(pe.tag) not in ("Pad", "Features"):
                        continue
                    loc = _kid(pe, "Location")
                    if loc is None:
                        continue
                    w, h, shape = prim_of(pe)
                    if w <= 0 or h <= 0 or w > MAX_PAD or h > MAX_PAD:
                        continue
                    w, h = _rot_box(w, h, _f(_kid(pe, "Xform"), "rotation"))
                    bucket[sd].append(Pad(_f(loc, "x") * k, _f(loc, "y") * k, w, h, sd, shape))
        for sd in ("top", "bottom"):
            r.pads += paste_pads[sd] or _drop_via_pads(cu_pads[sd], r.holes)
        # panel: StepRepeat
        placed = [0]
        for sr in _kids(s, "StepRepeat"):
            sub = sr.get("stepRef") or ""
            if sub not in steps or sub == name or depth > 3:
                continue
            child = load_step(sub, depth + 1)
            nx, ny = int(_f(sr, "nx", 1)), int(_f(sr, "ny", 1))
            dx, dy = _f(sr, "dx") * k, _f(sr, "dy") * k
            x0, y0 = _f(sr, "x") * k, _f(sr, "y") * k
            ang = _f(sr, "angle")
            mir = (sr.get("mirror") or "false").lower() == "true"
            for j in range(ny):
                for i in range(nx):
                    suffix = "" if placed[0] == 0 else f"_P{placed[0] + 1}"
                    placed[0] += 1
                    r.extend(child.transformed(x0 + i * dx, y0 + j * dy, ang, mir, suffix=suffix))
            if depth == 0:
                r.panel = StepRepeat(nx, ny, dx, dy) if r.panel is None else \
                    StepRepeat(r.panel.nx * nx, r.panel.ny * ny, r.panel.dx, r.panel.dy)
            if not r.outline:
                r.outline = _union_outline([child.transformed(x0 + i * dx, y0 + j * dy, ang, mir).outline
                                            for j in range(ny) for i in range(nx)])
        return r

    out = load_step(want)
    out.name = path.stem
    out.fmt = "IPC-2581"
    out.thickness = res.thickness
    out.warnings = res.warnings + out.warnings
    if not out.components:
        out.warnings.append("IPC-2581 không có linh kiện trong Step " + want)
    return out


def _union_outline(polys: list[Polygon]) -> Polygon:
    b = _bbox(p for poly in polys for p in poly)
    if not b:
        return []
    return [(b[0], b[1]), (b[2], b[1]), (b[2], b[3]), (b[0], b[3])]


# ================================================================ ODB++
def _unlzw(data: bytes) -> bytes:
    """Giải nén định dạng UNIX compress (.Z, LZW) — ODB++ hay nén file features."""
    if len(data) < 3 or data[0] != 0x1F or data[1] != 0x9D:
        raise ValueError("không phải file .Z")
    flags = data[2]
    maxbits = flags & 0x1F
    block = bool(flags & 0x80)
    out = bytearray()
    dict_: list[bytes] = [bytes([i]) for i in range(256)]
    if block:
        dict_.append(b"")                       # mã 256 = CLEAR
    nbits = 9
    pos = 3
    bitbuf = 0
    bitcnt = 0
    prev: Optional[bytes] = None
    # các mã được đọc theo nhóm 8 mã (nbits byte); khi đổi độ rộng phải bỏ phần dư của nhóm
    group_start = pos
    codes_in_group = 0
    n = len(data)
    while True:
        while bitcnt < nbits and pos < n:
            bitbuf |= data[pos] << bitcnt
            pos += 1
            bitcnt += 8
        if bitcnt < nbits:
            break
        code = bitbuf & ((1 << nbits) - 1)
        bitbuf >>= nbits
        bitcnt -= nbits
        codes_in_group += 1
        if block and code == 256:
            # bỏ phần còn lại của nhóm hiện tại
            used = codes_in_group * nbits
            group_bytes = ((used + nbits * 8 - 1) // (nbits * 8)) * nbits
            pos = group_start + group_bytes
            bitbuf = bitcnt = 0
            dict_ = dict_[:257]
            nbits = 9
            group_start = pos
            codes_in_group = 0
            prev = None
            continue
        if code < len(dict_):
            entry = dict_[code]
            if prev is not None:
                dict_.append(prev + entry[:1])
        elif code == len(dict_) and prev is not None:
            entry = prev + prev[:1]
            dict_.append(entry)
        else:
            raise ValueError("dữ liệu .Z hỏng")
        out += entry
        prev = entry
        if len(dict_) >= (1 << nbits) and nbits < maxbits:
            used = codes_in_group * nbits
            group_bytes = ((used + nbits * 8 - 1) // (nbits * 8)) * nbits
            pos = group_start + group_bytes
            bitbuf = bitcnt = 0
            nbits += 1
            group_start = pos
            codes_in_group = 0
    return bytes(out)


def _odb_read(p: Path) -> Optional[str]:
    """Đọc file ODB++ (tự nhận bản nén .Z). None nếu không có."""
    for cand in (p, p.with_name(p.name + ".Z"), p.with_name(p.name + ".z")):
        if cand.is_file():
            data = cand.read_bytes()
            if data[:2] == b"\x1f\x9d":
                data = _unlzw(data)
            elif data[:2] == b"\x1f\x8b":
                import gzip
                data = gzip.decompress(data)
            return data.decode("utf-8", errors="replace")
    return None


def _odb_find(d: Path, name: str) -> Optional[Path]:
    """Tìm thư mục/file con không phân biệt hoa thường."""
    if not d.is_dir():
        return None
    low = name.lower()
    for c in d.iterdir():
        if c.name.lower() == low or c.name.lower() == low + ".z":
            return c if c.name.lower() == low else c.with_name(name)
    return None


def _odb_blocks(text: str) -> list[tuple[str, dict[str, str]]]:
    """Khối kiểu 'TÊN { KEY=VALUE ... }' (matrix, stephdr)."""
    out = []
    for m in re.finditer(r"([A-Z_\-]+)\s*\{([^}]*)\}", text):
        kv = {}
        for line in m.group(2).splitlines():
            if "=" in line:
                a, b = line.split("=", 1)
                kv[a.strip().upper()] = b.strip()
        out.append((m.group(1).upper(), kv))
    return out


def _odb_units(text: str) -> float:
    m = re.search(r"^\s*(?:UNITS\s*=|U\s+)\s*(MM|INCH)", text, re.M | re.I)
    return 1.0 if m and m.group(1).upper() == "MM" else 25.4


_NUM = r"[\d.]+"


def _odb_symbol(name: str, units_mm: bool, user_syms: Optional[dict] = None) -> tuple[float, float, str]:
    """Kích thước symbol ODB++ (mm). Đơn vị symbol: micron nếu MM, mil nếu INCH."""
    s = name.strip().lower()
    if user_syms is not None and name in user_syms:
        return user_syms[name]
    m = re.match(r"([a-z_]+?)(\d[\d.]*(?:x[\d.]+)*)(?:x?[a-z].*)?$", s)
    if not m:
        return 0.0, 0.0, "poly"
    kind = m.group(1)
    nums = [float(v) for v in m.group(2).split("x") if v]
    k = 0.001 if units_mm else 0.0254
    if not nums:
        return 0.0, 0.0, "poly"
    if kind in ("r", "bfr", "donut_r", "thr", "el", "moire", "rc_tho") or (kind == "el" and len(nums) < 2):
        d = nums[0] * k
        if kind == "el" and len(nums) > 1:
            return nums[0] * k, nums[1] * k, "obround"
        return d, d, "circle"
    if kind in ("s", "bfs", "donut_s", "ths", "s_ths", "s_tho", "sr_ths"):
        return nums[0] * k, nums[0] * k, "rect"
    w = nums[0] * k
    h = (nums[1] if len(nums) > 1 else nums[0]) * k
    if kind in ("rect", "rc_ths"):
        return w, h, "rect"
    if kind in ("oval", "oval_h"):
        return w, h, "obround"
    return w, h, "poly"


def _parse_features(text: str, user_syms: Optional[dict] = None):
    """Phân tích file features ODB++ -> (pads[(x,y,w,h,shape,attrs)], surfaces[(poly, attrs)], negative)."""
    k = _odb_units(text)
    units_mm = k == 1.0
    syms: dict[int, tuple[float, float, str]] = {}
    attr_names: dict[int, str] = {}
    pads: list[tuple[float, float, float, float, str, dict]] = []
    surfaces: list[tuple[Polygon, dict]] = []
    negative = 0
    cur: Optional[list] = None
    contour: Polygon = []
    surf_attrs: dict = {}
    surf_pos = True

    def attrs_of(line: str) -> dict:
        out = {}
        if ";" not in line:
            return out
        for part in line.split(";", 1)[1].split(","):
            if "=" in part:
                a, b = part.split("=", 1)
            else:
                a, b = part, "1"
            try:
                out[attr_names.get(int(a.strip()), a.strip())] = b.strip()
            except ValueError:
                pass
        return out

    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("$"):
            m = re.match(r"\$(\d+)\s+(\S+)(?:\s+([IM]))?", line)
            if m:
                um = units_mm if not m.group(3) else m.group(3) == "M"
                syms[int(m.group(1))] = _odb_symbol(m.group(2), um, user_syms)
            continue
        if line.startswith("@"):
            m = re.match(r"@(\d+)\s+(\S+)", line)
            if m:
                attr_names[int(m.group(1))] = m.group(2).lower()
            continue
        body = line.split(";", 1)[0].split()
        tag = body[0] if body else ""
        try:
            if tag == "P":
                x, y = float(body[1]) * k, float(body[2]) * k
                i = 3
                if body[i] == "-1":                      # symbol có hệ số co giãn
                    sym, i = int(body[i + 1]), i + 3
                else:
                    sym, i = int(body[i]), i + 1
                pol = body[i] if i < len(body) else "P"
                orient = int(body[i + 2]) if i + 2 < len(body) else 0
                ang = 0.0
                if orient in (8, 9) and i + 3 < len(body):
                    ang = float(body[i + 3])
                elif orient < 8:
                    ang = (orient % 4) * 90.0
                if pol.upper() == "N":
                    negative += 1
                    continue
                w, h, shape = syms.get(sym, (0.0, 0.0, "poly"))
                w, h = _rot_box(w, h, ang)
                pads.append((x, y, w, h, shape, attrs_of(line)))
            elif tag == "S":
                cur = []
                surf_pos = (body[1].upper() if len(body) > 1 else "P") != "N"
                surf_attrs = attrs_of(line)
            elif tag == "OB" and cur is not None:
                contour = [(float(body[1]) * k, float(body[2]) * k)]
                contour_island = (body[3].upper() if len(body) > 3 else "I") == "I"
                cur.append((contour, contour_island))
            elif tag == "OS" and cur is not None:
                contour.append((float(body[1]) * k, float(body[2]) * k))
            elif tag == "OC" and cur is not None and contour:
                x1, y1 = float(body[1]) * k, float(body[2]) * k
                xc, yc = float(body[3]) * k, float(body[4]) * k
                cw = (body[5].upper() if len(body) > 5 else "Y") == "Y"
                contour.extend(_arc(contour[-1][0], contour[-1][1], x1, y1, xc, yc, cw))
            elif tag == "SE" and cur is not None:
                if surf_pos:
                    for poly, island in cur:
                        if island and len(poly) >= 3:
                            surfaces.append((poly, surf_attrs))
                else:
                    negative += 1
                cur = None
        except (IndexError, ValueError):
            continue
    return pads, surfaces, negative


def load_odb(root: Path) -> CadResult:
    res = CadResult(name=root.name, fmt="ODB++")
    mtx = _odb_read(root / "matrix" / "matrix")
    if mtx is None:
        res.warnings.append("ODB++ thiếu file matrix/matrix")
        return res
    blocks = _odb_blocks(mtx)
    step_names = [kv.get("NAME", "") for t, kv in blocks if t == "STEP"]
    layers = [kv for t, kv in blocks if t == "LAYER"]
    for L in layers:
        try:
            L["_row"] = int(L.get("ROW", "0"))
        except ValueError:
            L["_row"] = 0
    board_layers = [L for L in layers if L.get("CONTEXT", "BOARD").upper() == "BOARD"]
    sig_rows = [L["_row"] for L in board_layers
                if L.get("TYPE", "").upper() in ("SIGNAL", "POWER_GROUND", "MIXED")]
    top_row = min(sig_rows) if sig_rows else 0
    bot_row = max(sig_rows) if sig_rows else 10 ** 6

    def side_of(L: dict) -> str:
        nm = L.get("NAME", "").lower()
        if L["_row"] <= top_row or re.search(r"top|_t$|^t_|\+_top", nm):
            return "top"
        if L["_row"] >= bot_row or re.search(r"bot|_b$|^b_", nm):
            return "bottom"
        return ""

    steps_dir = _odb_find(root, "steps")
    if steps_dir is None or not step_names:
        res.warnings.append("ODB++ không có step nào")
        return res
    sym_dir = _odb_find(root, "symbols")
    user_cache: dict[str, tuple[float, float, str]] = {}

    class _UserSyms(dict):
        def __contains__(self, name) -> bool:   # symbol tự định nghĩa trong thư mục symbols/
            if name in user_cache:
                return True
            if sym_dir is None:
                return False
            d = _odb_find(sym_dir, name)
            if d is None or not d.is_dir():
                return False
            txt = _odb_read(d / "features")
            if txt is None:
                return False
            pads, surfs, _ = _parse_features(txt)
            pts: list[Point] = []
            for x, y, w, h, *_ in pads:
                pts += [(x - w / 2, y - h / 2), (x + w / 2, y + h / 2)]
            for poly, _a in surfs:
                pts += poly
            b = _bbox(pts)
            # đơn vị symbol tự định nghĩa đã là đơn vị file (mm/inch) — đổi ở _parse_features
            user_cache[name] = (b[2] - b[0], b[3] - b[1], "poly") if b else (0.0, 0.0, "poly")
            return True

        def __getitem__(self, name):
            return user_cache[name]

    user_syms = _UserSyms()

    # thư mục step có phân biệt hoa thường trên Linux
    def step_dir(name: str) -> Optional[Path]:
        return _odb_find(steps_dir, name)

    def step_repeats(name: str) -> list[dict]:
        d = step_dir(name)
        txt = _odb_read(d / "stephdr") if d else None
        if not txt:
            return []
        return [kv for t, kv in _odb_blocks(txt) if t == "STEP-REPEAT"]

    # step chính: step có STEP-REPEAT (panel) nếu không bị step khác lồng; ngược lại step đầu tiên
    nested = {kv.get("NAME", "").lower() for n in step_names for kv in step_repeats(n)}
    tops = [n for n in step_names if n.lower() not in nested]
    panels = [n for n in tops if step_repeats(n)]
    main = panels[0] if panels else (tops[0] if tops else step_names[0])

    pkg_cache: dict[str, list[tuple[str, Optional[float], Optional[float]]]] = {}

    def packages(sd: Path) -> list[tuple[str, Optional[float], Optional[float]]]:
        key = str(sd)
        if key in pkg_cache:
            return pkg_cache[key]
        out: list[tuple[str, Optional[float], Optional[float]]] = []
        txt = _odb_read(sd / "eda" / "data")
        if txt:
            k = _odb_units(txt)
            cur_body: Optional[list[Point]] = None
            for line in txt.splitlines():
                t = line.split(";", 1)[0].split()
                if not t:
                    continue
                if t[0] == "PKG" and len(t) >= 7:
                    try:
                        x0, y0, x1, y1 = (float(v) * k for v in t[3:7])
                    except ValueError:
                        x0 = y0 = x1 = y1 = 0.0
                    out.append((t[1], round(x1 - x0, 3) or None, round(y1 - y0, 3) or None))
                    cur_body = []
                elif t[0] == "PIN":
                    if cur_body:
                        b = _bbox(cur_body)
                        if b and b[2] > b[0] and b[3] > b[1]:
                            out[-1] = (out[-1][0], round(b[2] - b[0], 3), round(b[3] - b[1], 3))
                    cur_body = None
                elif cur_body is not None:
                    try:
                        if t[0] == "RC":
                            x, y, w, h = (float(v) * k for v in t[1:5])
                            cur_body += [(x, y), (x + w, y + h)]
                        elif t[0] in ("CR", "SQ"):
                            x, y, r = (float(v) * k for v in t[1:4])
                            cur_body += [(x - r, y - r), (x + r, y + r)]
                        elif t[0] in ("OB", "OS", "OC"):
                            cur_body.append((float(t[1]) * k, float(t[2]) * k))
                    except (ValueError, IndexError):
                        pass
        pkg_cache[key] = out
        return out

    def load_step(name: str, depth: int = 0) -> CadResult:
        r = CadResult(name=name)
        sd = step_dir(name)
        if sd is None:
            r.warnings.append(f"ODB++ thiếu thư mục step {name}")
            return r
        prof = _odb_read(sd / "profile")
        if prof:
            _p, surfs, _n = _parse_features(prof)
            if surfs:
                r.outline = max((s for s, _a in surfs), key=_area)
        ldir = _odb_find(sd, "layers")
        pkgs = packages(sd)
        paste: dict[str, list[Pad]] = {"top": [], "bottom": []}
        cu: dict[str, list[Pad]] = {"top": [], "bottom": []}
        neg_layers = []
        for L in board_layers:
            typ = L.get("TYPE", "").upper()
            nm = L.get("NAME", "")
            d = _odb_find(ldir, nm) if ldir else None
            if d is None:
                continue
            side = side_of(L)
            if typ == "COMPONENT":
                txt = _odb_read(d / "components")
                if txt:
                    r.components += _odb_components(txt, pkgs, "bottom" if "bot" in nm.lower() else "top")
                continue
            if typ not in ("DRILL", "SOLDER_PASTE", "SIGNAL", "MIXED", "POWER_GROUND"):
                continue
            txt = _odb_read(d / "features")
            if not txt:
                continue
            pads, surfs, neg = _parse_features(txt, user_syms)
            if typ == "DRILL":
                npth_layer = bool(re.search(r"npth|non.?plated|unplated", nm, re.I))
                for x, y, w, h, shape, at in pads:
                    dv = str(at.get(".drill", "")).lower()
                    plated = not (npth_layer or dv in ("1", "non_plated"))
                    r.holes.append(Hole(x, y, w, plated))
                continue
            if side not in ("top", "bottom"):
                continue
            if typ in ("SIGNAL", "MIXED", "POWER_GROUND") and L["_row"] not in (top_row, bot_row):
                continue
            if neg:
                neg_layers.append(nm)
            bucket = paste if typ == "SOLDER_PASTE" else cu
            for x, y, w, h, shape, _a in pads:
                if 0 < w <= MAX_PAD and 0 < h <= MAX_PAD:
                    bucket[side].append(Pad(x, y, w, h, side, shape))
            for poly, _a in surfs:
                b = _bbox(poly)
                w, h = b[2] - b[0], b[3] - b[1]
                if 0 < w <= MAX_PAD and 0 < h <= MAX_PAD:
                    bucket[side].append(Pad((b[0] + b[2]) / 2, (b[1] + b[3]) / 2, w, h, side, "poly"))
        for s in ("top", "bottom"):
            r.pads += paste[s] or _drop_via_pads(cu[s], r.holes)
        if neg_layers:
            r.warnings.append("ODB++ có đối tượng cực âm (negative) ở lớp " + ", ".join(neg_layers[:5])
                              + " — đã bỏ qua, cần kiểm tra pad")
        # panel
        placed = [0]
        for sr in step_repeats(name):
            sub = next((n for n in step_names if n.lower() == sr.get("NAME", "").lower()), None)
            if sub is None or sub == name or depth > 3:
                continue
            child = load_step(sub, depth + 1)
            try:
                nx, ny = int(float(sr.get("NX", "1"))), int(float(sr.get("NY", "1")))
                x0, y0 = float(sr.get("X", "0")), float(sr.get("Y", "0"))
                dx, dy = float(sr.get("DX", "0")), float(sr.get("DY", "0"))
                ang = float(sr.get("ANGLE", "0"))
            except ValueError:
                continue
            ku = _odb_units(_odb_read(sd / "stephdr") or "")
            x0, y0, dx, dy = x0 * ku, y0 * ku, dx * ku, dy * ku
            mir = sr.get("MIRROR", "NO").upper() in ("YES", "Y")
            for j in range(ny):
                for i in range(nx):
                    suffix = "" if placed[0] == 0 else f"_P{placed[0] + 1}"
                    placed[0] += 1
                    # ODB++: ANGLE theo chiều kim đồng hồ
                    r.extend(child.transformed(x0 + i * dx, y0 + j * dy, -ang, mir, suffix=suffix))
            if depth == 0:
                tot = sum(int(float(s.get("NX", "1"))) * int(float(s.get("NY", "1"))) for s in step_repeats(name))
                r.panel = StepRepeat(nx, ny, dx, dy) if len(step_repeats(name)) == 1 else \
                    StepRepeat(tot, 1, dx, dy)
            r.warnings += child.warnings[:3]
        return r

    out = load_step(main)
    out.name = root.name if root.name.lower() not in ("odb", "") else main
    out.fmt = "ODB++"
    out.warnings = res.warnings + out.warnings
    if not out.components:
        out.warnings.append("ODB++ không có lớp linh kiện (comp_+_top / comp_+_bot)")
    return out


def _odb_components(text: str, pkgs: list, side: str) -> list[Component]:
    """Đọc file components (CMP pkg x y rot mirror ref part)."""
    k = _odb_units(text)
    names: dict[int, str] = {}
    texts: dict[int, str] = {}
    out: list[Component] = []
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("@"):
            m = re.match(r"@(\d+)\s+(\S+)", line)
            if m:
                names[int(m.group(1))] = m.group(2).lower()
            continue
        if line.startswith("&"):
            m = re.match(r"&(\d+)\s+(.*)", line)
            if m:
                texts[int(m.group(1))] = m.group(2).strip()
            continue
        if not line.startswith("CMP"):
            continue
        body, _, attr = line.partition(";")
        t = body.split()
        if len(t) < 7:
            continue
        try:
            pi = int(t[1])
            x, y, rot = float(t[2]) * k, float(t[3]) * k, float(t[4])
        except ValueError:
            continue
        ref = t[6]
        part = t[7] if len(t) > 7 else ""
        pkg, L, W = pkgs[pi] if 0 <= pi < len(pkgs) else ("", None, None)
        H = None
        for part_attr in attr.split(","):
            if "=" not in part_attr:
                continue
            a, v = part_attr.split("=", 1)
            try:
                an = names.get(int(a.strip()), "")
            except ValueError:
                continue
            if an in (".comp_height", "comp_height", ".comp_height_max"):
                try:
                    H = float(v) * k
                except ValueError:
                    pass
        c = Component(ref=ref, package=pkg, x=x, y=y, rotation=(-rot) % 360, side=side,
                      length=L, width=W, height=round(H, 3) if H else None, part_number=part)
        if L and W and H:
            c.dims_source, c.dims_confidence = "cad", 0.85
        out.append(c)
    return out
