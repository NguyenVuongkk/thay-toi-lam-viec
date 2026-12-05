"""Gom file, nhận diện lớp và dựng BoardData từ bộ Gerber + khoan + PnP + BOM.

Quy ước kết quả (xem smtjig.models): gốc (0,0) = góc dưới-trái khung bao đường viền,
nhìn từ mặt trên; mọi lỗ / pad / linh kiện được dời cùng một phép tịnh tiến.
"""
from __future__ import annotations

import math
import re
import tarfile
import tempfile
import zipfile
from pathlib import Path
from typing import Iterable, Optional

from smtjig.models import BoardData, Component, Hole, Pad, Point, Polygon

from .excellon import looks_like_excellon, parse_excellon, plated_from_name
from .gerber import GerberLayer, looks_like_gerber, parse_gerber
from .pnp import looks_like_bom, looks_like_pnp, parse_bom, parse_pnp

ROLES = ("outline", "top_copper", "bottom_copper", "top_paste", "bottom_paste", "top_silk",
         "bottom_silk", "top_mask", "bottom_mask", "drill_pth", "drill_npth", "drill", "pnp",
         "bom", "photo", "odb", "ipc2581", "unknown")

PHOTO_EXT = {".jpg", ".jpeg", ".png", ".bmp", ".gif", ".tif", ".tiff", ".webp", ".heic"}
TABLE_EXT = {".csv", ".txt", ".tsv", ".xlsx", ".xlsm", ".xls", ".pos", ".mnt", ".mnb", ".tab", ".lst"}

EXT_ROLE: dict[str, str] = {
    ".gko": "outline", ".gm1": "outline", ".gml": "outline", ".gm": "outline", ".gmb": "outline",
    ".oln": "outline", ".dim": "outline", ".outline": "outline", ".boardoutline": "outline",
    ".gtl": "top_copper", ".gbl": "bottom_copper", ".cmp": "top_copper", ".sol": "bottom_copper",
    ".top": "top_copper", ".bot": "bottom_copper",
    ".gtp": "top_paste", ".gbp": "bottom_paste", ".crc": "top_paste", ".crs": "bottom_paste",
    ".tsp": "top_paste", ".bsp": "bottom_paste",
    ".gto": "top_silk", ".gbo": "bottom_silk", ".plc": "top_silk", ".pls": "bottom_silk",
    ".gts": "top_mask", ".gbs": "bottom_mask", ".stc": "top_mask", ".sts": "bottom_mask",
    ".drl": "drill", ".xln": "drill", ".exc": "drill", ".drd": "drill", ".nc": "drill",
    ".tap": "drill", ".dri": "drill",
    ".pos": "pnp", ".mnt": "pnp", ".mnb": "pnp",
}

KICAD_LAYER: dict[str, str] = {
    "edge_cuts": "outline", "edge.cuts": "outline",
    "f_cu": "top_copper", "f.cu": "top_copper", "b_cu": "bottom_copper", "b.cu": "bottom_copper",
    "f_paste": "top_paste", "f.paste": "top_paste", "b_paste": "bottom_paste", "b.paste": "bottom_paste",
    "f_silks": "top_silk", "f.silks": "top_silk", "f_silkscreen": "top_silk", "f.silkscreen": "top_silk",
    "b_silks": "bottom_silk", "b.silks": "bottom_silk", "b_silkscreen": "bottom_silk",
    "b.silkscreen": "bottom_silk",
    "f_mask": "top_mask", "f.mask": "top_mask", "b_mask": "bottom_mask", "b.mask": "bottom_mask",
}

GERBER_ROLES = {"outline", "top_copper", "bottom_copper", "top_paste", "bottom_paste",
                "top_silk", "bottom_silk", "top_mask", "bottom_mask"}
DRILL_ROLES = {"drill", "drill_pth", "drill_npth"}


# ---------------------------------------------------------------- gom file
def collect_files(paths: Iterable[Path | str], work_dir: Path | str) -> list[Path]:
    """Nhận file lẻ / thư mục / file .zip (giải nén vào work_dir) -> danh sách file."""
    work_dir = Path(work_dir)
    out: list[Path] = []

    def add_dir(d: Path) -> None:
        for p in sorted(d.rglob("*")):
            if p.is_file() and not any(part.startswith(".") or part == "__MACOSX" for part in p.parts[len(d.parts):]):
                add(p, depth=1)

    def add(p: Path, depth: int = 0) -> None:
        if p.is_dir():
            add_dir(p)
            return
        if not p.is_file():
            return
        low = p.name.lower()
        if low.endswith((".tgz", ".tar.gz", ".tar")) and depth < 3:
            try:
                dest = work_dir / _unique_name(work_dir, re.sub(r"\.(tgz|tar\.gz|tar)$", "", p.name, flags=re.I))
                dest.mkdir(parents=True, exist_ok=True)
                with tarfile.open(p) as t:
                    for m in t.getmembers():
                        nm = m.name
                        if not m.isfile() or nm.startswith("/") or ".." in Path(nm).parts:
                            continue
                        t.extract(m, dest, set_attrs=False)
                for q in sorted(dest.rglob("*")):
                    if q.is_file() and not q.name.startswith("."):
                        add(q, depth + 1)
            except (tarfile.TarError, OSError):
                out.append(p)
            return
        if p.suffix.lower() == ".zip" and depth < 3:
            try:
                dest = work_dir / _unique_name(work_dir, p.stem)
                dest.mkdir(parents=True, exist_ok=True)
                with zipfile.ZipFile(p) as z:
                    for info in z.infolist():
                        nm = info.filename
                        if info.is_dir() or nm.startswith("/") or ".." in Path(nm).parts:
                            continue
                        z.extract(info, dest)
                for q in sorted(dest.rglob("*")):
                    if q.is_file() and "__MACOSX" not in q.parts and not q.name.startswith("."):
                        add(q, depth + 1)
            except (zipfile.BadZipFile, OSError):
                out.append(p)
            return
        out.append(p)

    for raw in paths:
        add(Path(raw))
    seen: set[Path] = set()
    uniq = []
    for p in out:
        rp = p.resolve()
        if rp not in seen:
            seen.add(rp)
            uniq.append(p)
    return uniq


def _unique_name(base: Path, stem: str) -> str:
    name = re.sub(r"[^\w.-]", "_", stem) or "zip"
    i, cand = 1, name
    while (base / cand).exists():
        i += 1
        cand = f"{name}_{i}"
    return cand


# ---------------------------------------------------------------- nhận diện lớp
def _read_head(p: Path, n: int = 65536) -> str:
    try:
        with open(p, "rb") as f:
            data = f.read(n)
    except OSError:
        return ""
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="replace")
    return data.decode("utf-8", errors="replace")


def _role_from_x2(text: str) -> Optional[str]:
    m = re.search(r"TF\.FileFunction,([^*\r\n%]*)", text)
    if not m:
        return None
    f = [x.strip().lower() for x in m.group(1).split(",")]
    kind = f[0] if f else ""
    side = ""
    for x in f[1:]:
        if x in ("top", "bot", "bottom"):
            side = "top" if x == "top" else "bottom"
    if kind == "profile":
        return "outline"
    if kind == "copper":
        if not side:
            return "unknown"
        return f"{side}_copper"
    if kind == "paste" and side:
        return f"{side}_paste"
    if kind == "legend" and side:
        return f"{side}_silk"
    if kind == "soldermask" and side:
        return f"{side}_mask"
    if kind == "nonplated":
        return "drill_npth"
    if kind == "plated":
        return "drill_pth"
    if kind in ("mixedplating",):
        return "drill"
    return None


def _role_from_name(p: Path) -> Optional[str]:
    stem = p.stem.lower()
    name = p.name.lower()
    m = re.search(r"(edge[._]cuts|[fb][._](?:cu|paste|silks|silkscreen|mask))$", stem)
    if m:
        return KICAD_LAYER.get(m.group(1).replace(".", "_"), KICAD_LAYER.get(m.group(1)))
    n = re.sub(r"[^a-z0-9]", "", name)
    side = "top" if re.search(r"(top|front|(^|[^a-z])f[._])", name) else \
        "bottom" if re.search(r"(bot|bottom|back|(^|[^a-z])b[._])", name) else ""
    if any(k in n for k in ("edgecut", "outline", "boardoutline", "profile", "keepout", "dimension")):
        return "outline"
    if "paste" in n or "cream" in n:
        return f"{side}_paste" if side else None
    if "silk" in n or "legend" in n or "overlay" in n:
        return f"{side}_silk" if side else None
    if "mask" in n or "resist" in n or "solderstop" in n:
        return f"{side}_mask" if side else None
    if ("copper" in n or "layer" in n or n.endswith("cu")) and side:
        return f"{side}_copper"
    return None


def _drill_role(p: Path, text: str) -> str:
    x2 = _role_from_x2(text)
    if x2 in DRILL_ROLES:
        return x2
    pl = plated_from_name(p.name)
    if pl is False:
        return "drill_npth"
    if pl is True:
        return "drill_pth"
    up = text.upper().replace(" ", "")
    if "TYPE=NON_PLATED" in up and "TYPE=PLATED" not in up:
        return "drill_npth"
    if "TYPE=PLATED" in up and "NON_PLATED" not in up:
        return "drill_pth"
    return "drill"


def identify_layer(p: Path) -> str:
    """Vai trò của một file (xem ROLES)."""
    p = Path(p)
    ext = p.suffix.lower()
    if ext in PHOTO_EXT:
        return "photo"
    if p.name.lower().endswith((".tgz", ".tar.gz")):
        return "odb"
    from .cad import is_ipc2581, is_odb_file
    if is_odb_file(p):
        return "odb"
    if ext in (".xml", ".cvg", ".ipc") and is_ipc2581(p):
        return "ipc2581"
    if ext in (".xlsx", ".xlsm", ".xls"):
        if looks_like_pnp(p) and not re.search(r"bom", p.name, re.I):
            return "pnp"
        return "bom"
    text = _read_head(p)
    if not text.strip():
        return "unknown"
    if looks_like_gerber(text):
        x2 = _role_from_x2(text)
        if x2 in DRILL_ROLES:
            return x2                     # file khoan dạng Gerber X2
        if x2:
            return x2
        r = _role_from_name(p)
        if r:
            return r
        r = EXT_ROLE.get(ext)
        if r in GERBER_ROLES:
            return r
        return "unknown"
    if looks_like_excellon(text):
        return _drill_role(p, text)
    if ext in TABLE_EXT or ext == "":
        try:
            if ext in (".pos", ".mnt", ".mnb") or looks_like_pnp(p):
                return "pnp"
            if looks_like_bom(p):
                return "bom"
        except Exception:  # noqa: BLE001
            pass
    r = EXT_ROLE.get(ext)
    if r in DRILL_ROLES:
        return "drill"
    return "unknown"


def identify_layers(files: Iterable[Path | str]) -> dict[Path, str]:
    """Nhận diện vai trò từng file: dựa trên X2 TF.FileFunction > tên KiCad > phần mở rộng."""
    out: dict[Path, str] = {}
    for f in files:
        p = Path(f)
        try:
            out[p] = identify_layer(p)
        except Exception:  # noqa: BLE001
            out[p] = "unknown"
    return out


# ---------------------------------------------------------------- hình học
def _dist(a: Point, b: Point) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def polygon_area(poly: Polygon) -> float:
    a = 0.0
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        a += x1 * y2 - x2 * y1
    return a / 2


def chain_loops(polylines: list[list[Point]], tol: float = 0.05) -> tuple[list[Polygon], list[list[Point]]]:
    """Nối các đoạn hở thành vòng kín. Trả (danh sách vòng kín, các chuỗi còn hở)."""
    segs = [list(p) for p in polylines if len(p) >= 2]
    loops: list[Polygon] = []
    opened: list[list[Point]] = []
    used = [False] * len(segs)
    for i, s in enumerate(segs):
        if used[i]:
            continue
        used[i] = True
        chain = list(s)
        if _dist(chain[0], chain[-1]) <= tol and len(chain) > 3:
            loops.append(chain[:-1])
            continue
        progress = True
        while progress:
            progress = False
            end = chain[-1]
            best, best_d, rev = -1, tol, False
            for j, t in enumerate(segs):
                if used[j]:
                    continue
                d0 = _dist(end, t[0])
                d1 = _dist(end, t[-1])
                if d0 <= best_d:
                    best, best_d, rev = j, d0, False
                if d1 < best_d:
                    best, best_d, rev = j, d1, True
            if best >= 0:
                used[best] = True
                t = segs[best][::-1] if rev else segs[best]
                chain.extend(t[1:])
                progress = True
                if _dist(chain[0], chain[-1]) <= tol:
                    break
        if len(chain) > 3 and _dist(chain[0], chain[-1]) <= tol:
            loops.append(chain[:-1])
        else:
            opened.append(chain)
    return loops, opened


def _simplify(poly: Polygon, eps: float = 1e-6) -> Polygon:
    out: Polygon = []
    for p in poly:
        if not out or _dist(out[-1], p) > eps:
            out.append((round(p[0], 6), round(p[1], 6)))
    if len(out) > 1 and _dist(out[0], out[-1]) <= eps:
        out.pop()
    return out


def _point_in_poly(x: float, y: float, poly: Polygon) -> bool:
    inside = False
    n = len(poly)
    j = n - 1
    for i in range(n):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / ((yj - yi) or 1e-12) + xi:
            inside = not inside
        j = i
    return inside


def _rect_gap(a: Pad, b: Pad) -> float:
    dx = max(0.0, abs(a.x - b.x) - (a.w + b.w) / 2)
    dy = max(0.0, abs(a.y - b.y) - (a.h + b.h) / 2)
    return math.hypot(dx, dy)


def cluster_pads(pads: list[Pad]) -> list[list[Pad]]:
    """Gom pad thành cụm linh kiện (heuristic: pad sát nhau, cặp pad đối xứng giống nhau,
    cụm nằm gọn trong cụm khác)."""
    n = len(pads)
    if n == 0:
        return []
    parent = list(range(n))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(i: int, j: int) -> None:
        ri, rj = find(i), find(j)
        if ri != rj:
            parent[rj] = ri

    # lưới không gian để tìm lân cận
    cell = 4.0
    grid: dict[tuple[int, int], list[int]] = {}
    for i, p in enumerate(pads):
        grid.setdefault((int(p.x // cell), int(p.y // cell)), []).append(i)

    def neighbors(i: int, rng: int = 2):
        p = pads[i]
        cx, cy = int(p.x // cell), int(p.y // cell)
        for gx in range(cx - rng, cx + rng + 1):
            for gy in range(cy - rng, cy + rng + 1):
                for j in grid.get((gx, gy), ()):
                    if j != i:
                        yield j

    def same_size(a: Pad, b: Pad) -> bool:
        return abs(a.w - b.w) <= 0.1 * max(a.w, b.w) + 0.01 and abs(a.h - b.h) <= 0.1 * max(a.h, b.h) + 0.01

    # 1) pad sát nhau; hàng chân IC (pad giống nhau xếp cạnh nhau theo cạnh ngắn);
    #    pad cùng cỡ gần nhau (SOT-23...)
    for i, a in enumerate(pads):
        for j in neighbors(i, 1):
            if j < i:
                continue
            b = pads[j]
            gap = _rect_gap(a, b)
            if gap <= 0.6 * min(a.w, a.h, b.w, b.h) + 0.2:
                union(i, j)
                continue
            if same_size(a, b):
                short = min(a.w, a.h)
                if a.w < a.h * 0.8 and abs(a.y - b.y) < 0.05 and gap <= 1.2 * short + 0.1:
                    union(i, j)          # pad đứng xếp hàng ngang
                    continue
                if a.h < a.w * 0.8 and abs(a.x - b.x) < 0.05 and gap <= 1.2 * short + 0.1:
                    union(i, j)          # pad nằm xếp hàng dọc
                    continue
                if gap <= 0.8 * max(a.w, a.h, b.w, b.h) and not (abs(a.x - b.x) < 0.05 or abs(a.y - b.y) < 0.05):
                    union(i, j)          # pad cùng cỡ lệch chéo (SOT-23)
    # 2) cặp pad giống nhau, thẳng hàng, đối diện nhau (chip 2 đầu, 2 hàng chân)
    partner: dict[int, tuple[int, float]] = {}
    for i, a in enumerate(pads):
        best = None
        for j in neighbors(i, 2):
            b = pads[j]
            if not same_size(a, b):
                continue
            if abs(a.y - b.y) < 0.05:
                gap = abs(a.x - b.x) - a.w
                penalty = 1000.0 if a.w < 0.8 * a.h else 0.0   # ưu tiên đối diện theo cạnh dài
            elif abs(a.x - b.x) < 0.05:
                gap = abs(a.y - b.y) - a.h
                penalty = 1000.0 if a.h < 0.8 * a.w else 0.0
            else:
                continue
            if gap <= 0 or gap > 1.6 * max(a.w, a.h):
                continue
            d = _dist((a.x, a.y), (b.x, b.y)) + penalty
            if best is None or d < best[1]:
                best = (j, d)
        if best:
            partner[i] = best
    for i, (j, _d) in partner.items():
        if partner.get(j, (None,))[0] == i:
            union(i, j)
    groups: dict[int, list[int]] = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(i)
    clusters = [[pads[i] for i in g] for g in groups.values()]
    # 3) cụm nằm trong khung bao cụm khác (pad nhiệt QFN)
    boxes = [_pads_bbox(c) for c in clusters]
    merged = [False] * len(clusters)
    order = sorted(range(len(clusters)), key=lambda k: -((boxes[k][2] - boxes[k][0]) * (boxes[k][3] - boxes[k][1])))
    for oi, k in enumerate(order):
        if merged[k]:
            continue
        bk = boxes[k]
        for k2 in order[oi + 1:]:
            if merged[k2]:
                continue
            b2 = boxes[k2]
            if b2[0] >= bk[0] - 1e-6 and b2[1] >= bk[1] - 1e-6 and b2[2] <= bk[2] + 1e-6 and b2[3] <= bk[3] + 1e-6:
                clusters[k].extend(clusters[k2])
                merged[k2] = True
    return [c for i, c in enumerate(clusters) if not merged[i]]


def _pads_bbox(pads: list[Pad]) -> tuple[float, float, float, float]:
    return (min(p.x - p.w / 2 for p in pads), min(p.y - p.h / 2 for p in pads),
            max(p.x + p.w / 2 for p in pads), max(p.y + p.h / 2 for p in pads))


def _cluster_centers(clusters: list[list[Pad]]) -> list[tuple[float, float]]:
    out = []
    for c in clusters:
        b = _pads_bbox(c)
        out.append(((b[0] + b[2]) / 2, (b[1] + b[3]) / 2))
    return out


# ---------------------------------------------------------------- dò lệch gốc PnP
def _match_score(comps: list[Component], centers: dict[str, list[tuple[float, float]]],
                 dx: float, dy: float, tol: float = 0.8) -> float:
    import numpy as np
    n_ok = n = 0
    for side in ("top", "bottom"):
        cs = [c for c in comps if c.side == side]
        pts = centers.get(side) or []
        if not cs:
            continue
        n += len(cs)
        if not pts:
            continue
        P = np.asarray(pts)
        for c in cs:
            d = np.hypot(P[:, 0] - (c.x + dx), P[:, 1] - (c.y + dy))
            if d.min() <= tol:
                n_ok += 1
    return n_ok / n if n else 0.0


def _vote_offset(comps: list[Component], centers: dict[str, list[tuple[float, float]]]) -> list[tuple[float, float]]:
    """Bỏ phiếu phép tịnh tiến (tâm cụm pad - tọa độ PnP). Trả các ứng viên tốt nhất."""
    import numpy as np
    diffs = []
    for side in ("top", "bottom"):
        cs = [c for c in comps if c.side == side][:300]
        pts = centers.get(side) or []
        if not cs or not pts:
            continue
        P = np.asarray(pts[:4000])
        C = np.asarray([(c.x, c.y) for c in cs])
        diffs.append((P[None, :, :] - C[:, None, :]).reshape(-1, 2))
    if not diffs:
        return []
    D = np.concatenate(diffs)
    keys = np.round(D / 0.5).astype(np.int64)
    uniq, counts = np.unique(keys, axis=0, return_counts=True)
    top = np.argsort(-counts)[:6]
    out = []
    for t in top:
        if counts[t] < 2:
            continue
        k = uniq[t]
        sel = np.all(np.abs(D / 0.5 - k) <= 1.0, axis=1)
        sub = D[sel]
        out.append((float(np.median(sub[:, 0])), float(np.median(sub[:, 1]))))
    return out


# ---------------------------------------------------------------- phân tích chính
def _load_gerbers(roles: dict[Path, str], role: str, warns: list[str]) -> list[GerberLayer]:
    out = []
    for p, r in roles.items():
        if r == role:
            try:
                L = parse_gerber(p)
            except Exception as e:  # noqa: BLE001
                warns.append(f"Lỗi đọc {p.name}: {e}")
                continue
            for w in L.warnings[:5]:
                warns.append(f"{p.name}: {w}")
            out.append(L)
    return out


def _bbox_pts(pts: Iterable[Point]) -> Optional[tuple[float, float, float, float]]:
    xs, ys = [], []
    for x, y in pts:
        xs.append(x)
        ys.append(y)
    if not xs:
        return None
    return min(xs), min(ys), max(xs), max(ys)


def _rect(b) -> Polygon:
    return [(b[0], b[1]), (b[2], b[1]), (b[2], b[3]), (b[0], b[3])]


def build_outline(layers: list[GerberLayer], warns: list[str]) -> Optional[Polygon]:
    """Đường viền = vòng kín diện tích lớn nhất trong lớp outline."""
    polylines: list[list[Point]] = []
    for L in layers:
        polylines.extend(L.polylines(include_regions=True))
    if not polylines:
        return None
    loops, opened = chain_loops(polylines, tol=0.05)
    if not loops:
        loops, opened = chain_loops(polylines, tol=0.3)
        if loops:
            warns.append("Đường viền có khe hở nhỏ (<0.3 mm) — đã tự nối")
    if loops:
        loops.sort(key=lambda p: -abs(polygon_area(p)))
        best = _simplify(loops[0])
        if polygon_area(best) < 0:
            best = best[::-1]
        bb = _bbox_pts(best)
        inner = [lp for lp in loops[1:] if (b := _bbox_pts(lp)) and bb and
                 b[0] >= bb[0] and b[2] <= bb[2] and b[1] >= bb[1] and b[3] <= bb[3]]
        sibling = [lp for lp in loops[1:] if (b := _bbox_pts(lp)) and bb and
                   (b[0] >= bb[2] - 1e-6 or b[2] <= bb[0] + 1e-6 or b[1] >= bb[3] - 1e-6 or b[3] <= bb[1] + 1e-6)
                   and abs(polygon_area(lp)) >= 0.5 * abs(polygon_area(best))]
        if sibling:   # panel: nhiều bảng rời nhau -> lấy khung bao cả panel
            env = _bbox_pts([p for lp in [best] + sibling for p in lp])
            warns.append(f"Lớp viền có {len(sibling) + 1} bảng rời nhau (panel) — dùng khung bao cả panel "
                         f"{env[2] - env[0]:.1f}×{env[3] - env[1]:.1f} mm")
            return _rect(env)
        if inner:
            warns.append(f"Đường viền có {len(inner)} vùng khoét bên trong — chưa đưa vào dữ liệu bảng mạch")
        if opened:
            warns.append(f"Lớp viền còn {len(opened)} đoạn hở không nối được (bỏ qua)")
        return best
    pts = [p for pl in polylines for p in pl]
    bb = _bbox_pts(pts)
    warns.append("Lớp viền không tạo được vòng kín — dùng khung bao chữ nhật")
    return _rect(bb) if bb else None


def _shift_comp(c: Component, dx: float, dy: float) -> None:
    c.x = round(c.x + dx, 4)
    c.y = round(c.y + dy, 4)


def _comp_rect_contains(c: Component, x: float, y: float, margin: float = 0.0) -> bool:
    L = (c.length or 0) / 2 + margin
    W = (c.width or 0) / 2 + margin
    a = math.radians(-c.rotation)
    px, py = x - c.x, y - c.y
    lx = px * math.cos(a) - py * math.sin(a)
    ly = px * math.sin(a) + py * math.cos(a)
    return abs(lx) <= L and abs(ly) <= W


def _tht_hole_group(c: Component, holes: list[Hole]) -> list[Hole]:
    """Cụm lỗ PTH (d >= 0.6) liên thông bắt đầu từ lỗ gần (x,y) linh kiện nhất."""
    cand = [h for h in holes if h.plated and h.d >= 0.6]
    if not cand:
        return []
    reach = max(c.length or 0, c.width or 0, 3.0) + 1.0
    near = [h for h in cand if _dist((h.x, h.y), (c.x, c.y)) <= reach]
    if not near:
        return []
    start = min(near, key=lambda h: _dist((h.x, h.y), (c.x, c.y)))
    if _dist((start.x, start.y), (c.x, c.y)) > max(reach / 2, 1.5):
        return []
    group = [start]
    rest = [h for h in near if h is not start]
    changed = True
    while changed:
        changed = False
        for h in list(rest):
            if any(_dist((h.x, h.y), (g.x, g.y)) <= 5.2 for g in group):
                group.append(h)
                rest.remove(h)
                changed = True
    return group


def analyze_board(files: list[Path], db=None, thickness: float = 1.6, name: str = "") -> BoardData:
    """Phân tích bộ file bảng mạch -> BoardData đã chuẩn hóa gốc tọa độ và điền kích thước linh kiện."""

    warns: list[str] = []
    files = [Path(f) for f in files]
    if any(f.is_dir() or f.suffix.lower() in (".zip", ".tgz", ".tar") or f.name.lower().endswith(".tar.gz")
           for f in files):
        files = collect_files(files, Path(tempfile.mkdtemp(prefix="smtjig_")))
    from .cad import find_cad_source
    cad_src = find_cad_source(files)
    if cad_src is not None:
        return _analyze_cad(cad_src, files, db, thickness, name)
    roles = identify_layers(files)
    if not name:
        stems = [p.stem for p, r in roles.items() if r in GERBER_ROLES]
        if stems:
            name = re.split(r"[-_.](?=(edge|f_|b_|f\.|b\.|top|bot))", stems[0], flags=re.I)[0] or stems[0]
    board = BoardData(name=name, thickness=thickness)
    unknown_files = [p.name for p, r in roles.items() if r == "unknown"]
    if unknown_files:
        warns.append("Không nhận diện được file: " + ", ".join(unknown_files[:10]))

    # ---- đường viền
    outline = build_outline(_load_gerbers(roles, "outline", warns), warns) \
        if any(r == "outline" for r in roles.values()) else None
    copper = {s: _load_gerbers(roles, f"{s}_copper", warns) for s in ("top", "bottom")}
    paste = {s: _load_gerbers(roles, f"{s}_paste", warns) for s in ("top", "bottom")}
    if outline is None:
        boxes = [L.bbox() for s in ("top", "bottom") for L in copper[s] + paste[s]]
        boxes = [b for b in boxes if b]
        if boxes:
            bb = (min(b[0] for b in boxes), min(b[1] for b in boxes),
                  max(b[2] for b in boxes), max(b[3] for b in boxes))
            outline = _rect(bb)
            warns.append("Không có lớp đường viền — dùng khung bao lớp đồng/kem, cần kiểm tra kích thước")
        else:
            warns.append("Không có lớp đường viền và lớp đồng — không xác định được kích thước bảng mạch")
    ox = oy = 0.0
    if outline:
        bb = _bbox_pts(outline)
        ox, oy = bb[0], bb[1]
        board.outline = [(round(x - ox, 4), round(y - oy, 4)) for x, y in outline]

    # ---- lỗ khoan
    holes: list[Hole] = []
    for p, r in roles.items():
        if r not in DRILL_ROLES:
            continue
        dp = {"drill_pth": True, "drill_npth": False}.get(r)
        head = _read_head(p, 4096)
        if looks_like_gerber(head):
            L = parse_gerber(p)
            for f in L.flashes:
                holes.append(Hole(f.x, f.y, round(f.w, 4), r != "drill_npth"))
            continue
        hw: list[str] = []
        holes.extend(parse_excellon(p, hw, default_plated=dp))
        warns.extend(hw[:5])
    uniq: dict[tuple[int, int, int], Hole] = {}
    for h in holes:
        k = (round(h.x * 100), round(h.y * 100), round(h.d * 100))
        if k not in uniq:
            uniq[k] = h
    board.holes = [Hole(round(h.x - ox, 4), round(h.y - oy, 4), round(h.d, 4), h.plated)
                   for h in uniq.values()]
    if not any(r in DRILL_ROLES for r in roles.values()):
        warns.append("Không có file khoan — chưa có thông tin lỗ")

    # ---- pad
    pads: list[Pad] = []
    for s in ("top", "bottom"):
        src = paste[s]
        if src:
            for L in src:
                pads.extend(L.to_pads(s))
        elif copper[s]:
            hole_xy = [(h.x, h.y) for h in board.holes]
            n_before = len(pads)
            for L in copper[s]:
                for pd in L.to_pads(s, include_regions=False, skip_functions=("ViaPad",)):
                    pdx, pdy = pd.x - ox, pd.y - oy
                    if any(abs(pdx - hx) < 0.05 and abs(pdy - hy) < 0.05 for hx, hy in hole_xy):
                        continue
                    pads.append(pd)
            if len(pads) > n_before:
                warns.append(f"Không có lớp kem hàn mặt {'trên' if s == 'top' else 'dưới'} — lấy pad từ lớp đồng")
    board.pads = [Pad(round(p.x - ox, 4), round(p.y - oy, 4), round(p.w, 4), round(p.h, 4), p.side, p.shape)
                  for p in pads]
    clusters = {s: cluster_pads([p for p in board.pads if p.side == s]) for s in ("top", "bottom")}
    centers = {s: _cluster_centers(clusters[s]) for s in ("top", "bottom")}

    # ---- linh kiện
    comps: list[Component] = []
    for p, r in roles.items():
        if r == "pnp":
            pw: list[str] = []
            comps.extend(parse_pnp(p, pw))
            warns.extend(pw)
    # trùng designator (file top + bottom + all): giữ bản đầu
    seen_ref: set[tuple[str, str]] = set()
    dedup = []
    for c in comps:
        k = (c.ref, c.side)
        if k in seen_ref:
            continue
        seen_ref.add(k)
        dedup.append(c)
    comps = dedup
    bom_rows: list[dict] = []
    for p, r in roles.items():
        if r == "bom":
            bw: list[str] = []
            bom_rows.extend(parse_bom(p, bw))
            warns.extend(bw)

    W = board.width
    H = board.height
    panel = _panel_of(_load_gerbers(roles, "outline", []) + copper["top"] + copper["bottom"]
                      + paste["top"] + paste["bottom"])
    if panel:
        warns.append(f"Gerber dạng panel {panel.nx}×{panel.ny} (bước {panel.dx:.2f} × {panel.dy:.2f} mm) — "
                     f"kích thước bảng là kích thước cả panel")

    def inside_frac(dx: float, dy: float) -> float:
        if not comps or not board.outline:
            return 0.0
        ok = sum(1 for c in comps if -1 <= c.x + dx <= W + 1 and -1 <= c.y + dy <= H + 1)
        return ok / len(comps)

    if comps:
        has_pads = any(centers[s] for s in ("top", "bottom"))
        cands: list[tuple[str, float, float]] = [("gerber", -ox, -oy), ("board", 0.0, 0.0)]
        if has_pads:
            s0 = _match_score(comps, centers, -ox, -oy)
            if s0 < 0.6:
                for vx, vy in _vote_offset(comps, centers):
                    cands.append(("vote", vx, vy))
            scored = [(_match_score(comps, centers, dx, dy) + 0.05 * inside_frac(dx, dy), kind, dx, dy)
                      for kind, dx, dy in cands]
        else:
            scored = [(inside_frac(dx, dy), kind, dx, dy) for kind, dx, dy in cands]
        best_i = 0
        for i, sc in enumerate(scored):
            if sc[0] > scored[best_i][0] + 0.05:
                best_i = i
        sc, kind, dx, dy = scored[best_i]
        if kind == "board":
            warns.append("Tọa độ PnP đã tính từ góc dưới-trái bảng mạch (khác gốc Gerber) — đã tự nhận ra")
        elif kind == "vote":
            dx, dy = round(dx, 3), round(dy, 3)
            warns.append(f"Gốc tọa độ file PnP lệch so với Gerber — đã tự dò offset "
                         f"({dx + ox:+.3f}, {dy + oy:+.3f}) mm theo tâm pad kem hàn, cần kiểm tra lại")
        for c in comps:
            _shift_comp(c, dx, dy)
        out = [c.ref for c in comps if not (-0.5 <= c.x <= W + 0.5 and -0.5 <= c.y <= H + 0.5)]
        if out:
            warns.append(f"{len(out)} linh kiện nằm ngoài bảng mạch sau khi dời gốc: " + ", ".join(out[:10]))
        elif has_pads and sc < 0.5:
            warns.append("Vị trí linh kiện trong PnP không khớp tốt với pad kem hàn — cần kiểm tra gốc tọa độ")
        if panel:
            comps = replicate_for_panel(comps, panel, W, H, warns)

        # ghép BOM
        if bom_rows:
            by_ref = {}
            for row in bom_rows:
                for rf in row["refs"]:
                    by_ref[rf.upper()] = row
            n_match = 0
            for c in comps:
                row = by_ref.get(c.ref.upper())
                if not row:
                    continue
                n_match += 1
                if not c.value and row["value"]:
                    c.value = row["value"]
                if not c.package and row["footprint"]:
                    c.package = row["footprint"]
                if row["part_number"]:
                    c.part_number = row["part_number"]  # thuộc tính phụ (không có trong dataclass)
            if n_match == 0:
                warns.append("BOM không khớp designator nào với file PnP")
    else:
        # ---- không có PnP: gom cụm pad thành linh kiện giả
        k = 0
        for s in ("top", "bottom"):
            for cl in clusters[s]:
                b = _pads_bbox(cl)
                L, Wd = b[2] - b[0], b[3] - b[1]
                k += 1
                comps.append(Component(ref=f"?{k}", package=f"AUTO_{L:.1f}x{Wd:.1f}",
                                       x=round((b[0] + b[2]) / 2, 4), y=round((b[1] + b[3]) / 2, 4),
                                       side=s, length=round(L, 3), width=round(Wd, 3)))
        # cụm lỗ PTH lớn -> linh kiện cắm giả
        pth = [h for h in board.holes if h.plated and h.d >= 0.6]
        used: set[int] = set()
        t = 0
        for i, h in enumerate(pth):
            if i in used:
                continue
            grp = [i]
            used.add(i)
            changed = True
            while changed:
                changed = False
                for j, h2 in enumerate(pth):
                    if j not in used and any(_dist((h2.x, h2.y), (pth[g].x, pth[g].y)) <= 5.2 for g in grp):
                        grp.append(j)
                        used.add(j)
                        changed = True
            if len(grp) < 2:
                continue
            xs = [pth[g].x for g in grp]
            ys = [pth[g].y for g in grp]
            dmax = max(pth[g].d for g in grp)
            L, Wd = max(xs) - min(xs) + dmax + 1.5, max(ys) - min(ys) + dmax + 1.5
            t += 1
            comps.append(Component(ref=f"?T{t}", package=f"AUTO_THT_{L:.1f}x{Wd:.1f}",
                                   x=round((max(xs) + min(xs)) / 2, 4), y=round((max(ys) + min(ys)) / 2, 4),
                                   side="top", length=round(L, 3), width=round(Wd, 3), is_tht=True))
        if comps:
            warns.append(f"Không có file PnP — đã tự gom {len(comps)} linh kiện từ pad/lỗ khoan "
                         f"(ref '?n'), cần người dùng xác nhận")

    board.components = comps
    return _finish_board(board, warns, db)


def _panel_of(layers: list[GerberLayer]):
    """Khối lặp bước (panel) chung của các lớp, None nếu không phải panel."""
    for L in layers:
        sr = L.panel()
        if sr is not None:
            return sr
    return None


def replicate_for_panel(comps: list[Component], panel, W: float, H: float,
                        warns: list[str]) -> list[Component]:
    """PnP chỉ có 1 bảng trong panel -> nhân linh kiện ra mọi bản (ref thêm hậu tố _P2, _P3...)."""
    import copy
    if not comps or panel.copies <= 1:
        return comps
    sx = W - (panel.nx - 1) * abs(panel.dx)
    sy = H - (panel.ny - 1) * abs(panel.dy)
    x0 = (panel.nx - 1) * abs(panel.dx) if panel.dx < 0 else 0.0
    y0 = (panel.ny - 1) * abs(panel.dy) if panel.dy < 0 else 0.0
    single = all(x0 - 1 <= c.x <= x0 + sx + 1 and y0 - 1 <= c.y <= y0 + sy + 1 for c in comps)
    if not single:
        return comps
    out = list(comps)
    for k, (dx, dy) in enumerate(panel.offsets()):
        if k == 0:
            continue
        for c in comps:
            n = copy.copy(c)
            n.ref = f"{c.ref}_P{k + 1}"
            n.x, n.y = round(c.x + dx, 4), round(c.y + dy, 4)
            out.append(n)
    warns.append(f"File PnP chỉ có 1 bảng — đã nhân {len(comps)} linh kiện ra {panel.copies} bản của panel "
                 f"(ref thêm hậu tố _P2, _P3...)")
    return out


def _analyze_cad(src: Path, files: list[Path], db, thickness: float, name: str) -> BoardData:
    """Phân tích dữ liệu ODB++ / IPC-2581 (đã có sẵn tọa độ linh kiện, pad, lỗ, viền)."""
    from .cad import load_cad
    r = load_cad(src)
    warns = list(r.warnings)
    board = BoardData(name=name or r.name, thickness=r.thickness or thickness)
    outline = r.outline
    if not outline:
        bb = _bbox_pts([(p.x, p.y) for p in r.pads] + [(h.x, h.y) for h in r.holes])
        if bb:
            outline = _rect(bb)
            warns.append("Không có đường viền bảng mạch (profile) — dùng khung bao pad/lỗ")
        else:
            warns.append("Không xác định được kích thước bảng mạch")
    ox = oy = 0.0
    if outline:
        bb = _bbox_pts(outline)
        ox, oy = bb[0], bb[1]
        board.outline = [(round(x - ox, 4), round(y - oy, 4)) for x, y in outline]
    board.holes = [Hole(round(h.x - ox, 4), round(h.y - oy, 4), round(h.d, 4), h.plated) for h in r.holes]
    board.pads = [Pad(round(p.x - ox, 4), round(p.y - oy, 4), round(p.w, 4), round(p.h, 4), p.side, p.shape)
                  for p in r.pads]
    for c in r.components:
        _shift_comp(c, -ox, -oy)
    comps = r.components
    if r.panel is not None and r.panel.copies > 1:
        warns.append(f"Dữ liệu dạng panel {r.panel.nx}×{r.panel.ny} — kích thước bảng là kích thước cả panel")
    if not comps:
        warns.append("File CAD không có danh sách linh kiện")
    # BOM đi kèm (nếu có) để bổ sung giá trị / mã linh kiện
    for p in files:
        try:
            if p.suffix.lower() in TABLE_EXT | {".xlsx", ".xlsm", ".xls"} and looks_like_bom(p):
                bw: list[str] = []
                rows = parse_bom(p, bw)
                by_ref = {rf.upper(): row for row in rows for rf in row["refs"]}
                for c in comps:
                    row = by_ref.get(c.ref.upper())
                    if row:
                        c.value = c.value or row["value"]
                        if row["part_number"]:
                            c.part_number = row["part_number"]
        except Exception:  # noqa: BLE001
            pass
    board.components = comps
    return _finish_board(board, warns, db)


def _finish_board(board: BoardData, warns: list[str], db) -> BoardData:
    """Phần chung: tra thư viện kích thước, nhận linh kiện cắm, cảnh báo."""
    from smtjig.library.components import ComponentLibrary, estimate_from_pads

    comps = board.components

    # ---- kích thước linh kiện (thư viện tự học)
    lib = ComponentLibrary(db)
    cad_dims = {id(c): (c.length, c.width, c.height, c.dims_confidence)
                for c in comps if c.dims_source == "cad"}
    try:
        lib.apply(board)
    except Exception as e:  # noqa: BLE001
        warns.append(f"Lỗi tra thư viện linh kiện: {e}")
    for c in comps:   # kích thước từ ODB++/IPC-2581 tin cậy hơn ước lượng theo tên gói
        d = cad_dims.get(id(c))
        if d and (c.dims_source in ("estimated", "unknown", "cad") or (c.dims_confidence or 0) < d[3]):
            c.length, c.width, c.height, c.dims_confidence = d
            c.dims_source = "cad"
    for c in comps:
        if c.package.upper().startswith("AUTO_") and c.length and c.width and c.height is None:
            L, Wd, Hh, _t, _c = estimate_from_pads(c.length, c.width)
            c.height = Hh
            c.dims_source = "estimated"

    # ---- linh kiện cắm: nhận theo lỗ PTH trong footprint, dời tâm về tâm cụm lỗ
    recentered = []
    for c in comps:
        if c.ref.startswith("?"):
            continue
        side_pads = [p for p in board.pads if p.side == c.side]
        if not c.is_tht:
            if not c.has_dims():
                continue
            inside = [h for h in board.holes if h.plated and h.d >= 0.6 and
                      _comp_rect_contains(c, h.x, h.y, 0.2)]
            has_paste = any(_comp_rect_contains(c, p.x, p.y, 0.0) for p in side_pads)
            if len(inside) >= 2 and not has_paste:
                c.is_tht = True
        if c.is_tht:
            grp = _tht_hole_group(c, board.holes)
            if len(grp) >= 2:
                xs = [h.x for h in grp]
                ys = [h.y for h in grp]
                cx, cy = (max(xs) + min(xs)) / 2, (max(ys) + min(ys)) / 2
                if c.length and c.width and _dist((cx, cy), (c.x, c.y)) > 0.5 and \
                        _dist((cx, cy), (c.x, c.y)) < max(c.length, c.width):
                    c.x, c.y = round(cx, 4), round(cy, 4)
                    recentered.append(c.ref)
    if recentered:
        warns.append("Đã dời tâm linh kiện cắm về tâm cụm lỗ (PnP dùng gốc chân 1): " + ", ".join(recentered[:15]))

    unknown = [c.ref for c in comps if c.dims_source == "unknown" or not c.has_dims()]
    if unknown:
        warns.append(f"{len(unknown)} linh kiện chưa rõ kích thước: " + ", ".join(unknown[:15]))
    board.warnings = warns
    return board
