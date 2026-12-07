"""Hình học 2D cho DXF → NC: đoạn thẳng/cung, nối chuỗi, bù bán kính dao (offset giữ nguyên cung)."""
from __future__ import annotations

import math
from dataclasses import dataclass, replace
from typing import List, Optional, Sequence, Tuple

Pt = Tuple[float, float]
EPS = 1e-6
TAU = 2 * math.pi


def dist(a: Pt, b: Pt) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def _cross(a: Pt, b: Pt) -> float:
    return a[0] * b[1] - a[1] * b[0]


@dataclass
class Seg:
    """kind 'L' = đoạn thẳng p0→p1; 'A' = cung tâm c từ p0→p1, ccw=True ngược chiều kim (G3)."""
    kind: str
    p0: Pt
    p1: Pt
    c: Optional[Pt] = None
    ccw: bool = True

    @property
    def r(self) -> float:
        return dist(self.c, self.p0) if self.kind == "A" else 0.0

    @property
    def sweep(self) -> float:
        """Góc quét có dấu (+ ccw). Cung p0≈p1 coi là đủ vòng."""
        if self.kind != "A":
            return 0.0
        a0 = math.atan2(self.p0[1] - self.c[1], self.p0[0] - self.c[0])
        a1 = math.atan2(self.p1[1] - self.c[1], self.p1[0] - self.c[0])
        s = (a1 - a0) % TAU if self.ccw else -((a0 - a1) % TAU)
        if abs(s) < 1e-9:
            s = TAU if self.ccw else -TAU
        return s

    @property
    def length(self) -> float:
        return dist(self.p0, self.p1) if self.kind == "L" else abs(self.sweep) * self.r

    def reversed(self) -> "Seg":
        return replace(self, p0=self.p1, p1=self.p0, ccw=not self.ccw)

    def tan0(self) -> Pt:
        return self._tan(self.p0)

    def tan1(self) -> Pt:
        return self._tan(self.p1)

    def _tan(self, p: Pt) -> Pt:
        if self.kind == "L":
            L = dist(self.p0, self.p1) or 1.0
            return ((self.p1[0] - self.p0[0]) / L, (self.p1[1] - self.p0[1]) / L)
        r = dist(self.c, p) or 1.0
        ux, uy = (p[0] - self.c[0]) / r, (p[1] - self.c[1]) / r
        return (-uy, ux) if self.ccw else (uy, -ux)

    def point_at(self, t: float) -> Pt:
        """t ∈ [0,1] theo chiều dài."""
        if self.kind == "L":
            return (self.p0[0] + (self.p1[0] - self.p0[0]) * t, self.p0[1] + (self.p1[1] - self.p0[1]) * t)
        a0 = math.atan2(self.p0[1] - self.c[1], self.p0[0] - self.c[0])
        a = a0 + self.sweep * t
        return (self.c[0] + self.r * math.cos(a), self.c[1] + self.r * math.sin(a))

    def split(self, t: float) -> Tuple["Seg", "Seg"]:
        p = self.point_at(t)
        return replace(self, p1=p), replace(self, p0=p)

    def points(self, tol: float = 0.01) -> List[Pt]:
        """Điểm rời rạc (gồm p0, p1) — dùng vẽ xem trước / tính diện tích."""
        if self.kind == "L":
            return [self.p0, self.p1]
        r = self.r
        step = 2 * math.acos(max(-1.0, 1 - tol / r)) if r > tol else math.pi / 2
        n = max(2, int(math.ceil(abs(self.sweep) / max(step, 1e-3))))
        n = min(n, 720)
        return [self.p0] + [self.point_at(i / n) for i in range(1, n)] + [self.p1]

    def translated(self, dx: float, dy: float) -> "Seg":
        mv = lambda p: (p[0] + dx, p[1] + dy)  # noqa: E731
        return replace(self, p0=mv(self.p0), p1=mv(self.p1), c=mv(self.c) if self.c else None)


def circle_segs(c: Pt, r: float, ccw: bool = True, start_angle: float = 0.0) -> List[Seg]:
    """Đường tròn = 2 nửa cung (tránh nhập nhằng cung đủ vòng trong G-code)."""
    a = start_angle
    p0 = (c[0] + r * math.cos(a), c[1] + r * math.sin(a))
    p1 = (c[0] - r * math.cos(a), c[1] - r * math.sin(a))
    return [Seg("A", p0, p1, c, ccw), Seg("A", p1, p0, c, ccw)]


def arc_from_bulge(p0: Pt, p1: Pt, bulge: float) -> Seg:
    """Đoạn LWPOLYLINE có bulge → Seg. Bulge rác (quá lớn/NaN) coi như thẳng."""
    if not math.isfinite(bulge) or abs(bulge) < 1e-9 or abs(bulge) > 1e3 or dist(p0, p1) < EPS:
        return Seg("L", p0, p1)
    theta = 4 * math.atan(bulge)
    chord = dist(p0, p1)
    r = chord / (2 * math.sin(abs(theta) / 2))
    mx, my = (p0[0] + p1[0]) / 2, (p0[1] + p1[1]) / 2
    h = math.sqrt(max(r * r - (chord / 2) ** 2, 0.0))
    ux, uy = (p1[0] - p0[0]) / chord, (p1[1] - p0[1]) / chord
    # tâm nằm bên trái dây cung nếu |θ|<π và ccw
    side = 1 if (bulge > 0) == (abs(theta) < math.pi) else -1
    c = (mx - uy * h * side, my + ux * h * side)
    return Seg("A", p0, p1, c, bulge > 0)


# ---------------------------------------------------------------- nối chuỗi
def chain_segments(segs: Sequence[Seg], tol: float = 0.02) -> List[Tuple[List[Seg], bool]]:
    """Nối các đoạn chạm đầu nhau thành chuỗi. Trả [(các đoạn, kín?)]."""
    q = tol
    key = lambda p: (int(math.floor(p[0] / q)), int(math.floor(p[1] / q)))  # noqa: E731
    grid: dict = {}
    for i, s in enumerate(segs):
        for end, p in ((0, s.p0), (1, s.p1)):
            grid.setdefault(key(p), []).append((i, end))
    used = [False] * len(segs)

    def find(p: Pt):
        kx, ky = key(p)
        best = None
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for i, end in grid.get((kx + dx, ky + dy), ()):
                    if used[i]:
                        continue
                    pp = segs[i].p0 if end == 0 else segs[i].p1
                    d = dist(p, pp)
                    if d <= tol and (best is None or d < best[0]):
                        best = (d, i, end)
        return best

    out = []
    for i0 in range(len(segs)):
        if used[i0]:
            continue
        used[i0] = True
        chain = [segs[i0]]
        while True:  # kéo dài về phía cuối
            f = find(chain[-1].p1)
            if not f:
                break
            _, i, end = f
            used[i] = True
            s = segs[i] if end == 0 else segs[i].reversed()
            chain.append(replace(s, p0=chain[-1].p1))
        closed = dist(chain[0].p0, chain[-1].p1) <= tol and (len(chain) > 1 or chain[0].kind == "A")
        if not closed:
            while True:  # kéo dài về phía đầu
                f = find(chain[0].p0)
                if not f:
                    break
                _, i, end = f
                used[i] = True
                s = segs[i] if end == 1 else segs[i].reversed()
                chain.insert(0, replace(s, p1=chain[0].p0))
            closed = dist(chain[0].p0, chain[-1].p1) <= tol and (len(chain) > 1 or chain[0].kind == "A")
        if closed:
            chain[-1] = replace(chain[-1], p1=chain[0].p0)
        out.append((chain, closed))
    return out


# ---------------------------------------------------------------- vòng kín
def loop_area(loop: Sequence[Seg]) -> float:
    """Diện tích có dấu (+ = ngược chiều kim)."""
    a = 0.0
    for s in loop:
        a += _cross(s.p0, s.p1) / 2
        if s.kind == "A":
            th = s.sweep
            a += s.r ** 2 * (th - math.sin(th)) / 2
    return a


def reverse_loop(loop: Sequence[Seg]) -> List[Seg]:
    return [s.reversed() for s in reversed(loop)]


def loop_polygon(loop: Sequence[Seg], tol: float = 0.05) -> List[Pt]:
    pts: List[Pt] = []
    for s in loop:
        pts.extend(s.points(tol)[:-1])
    return pts


def point_in_polygon(p: Pt, poly: Sequence[Pt]) -> bool:
    x, y = p
    inside = False
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        if (y1 > y) != (y2 > y):
            xi = x1 + (y - y1) * (x2 - x1) / (y2 - y1)
            if xi > x:
                inside = not inside
    return inside


def bbox(pts: Sequence[Pt]) -> Tuple[float, float, float, float]:
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return min(xs), min(ys), max(xs), max(ys)


# ---------------------------------------------------------------- bù dao
def _offset_seg(s: Seg, d: float) -> Optional[Seg]:
    """Dời đoạn sang TRÁI chiều chạy một khoảng d. None nếu cung co về 0."""
    if s.kind == "L":
        tx, ty = s.tan0()
        nx, ny = -ty * d, tx * d
        return Seg("L", (s.p0[0] + nx, s.p0[1] + ny), (s.p1[0] + nx, s.p1[1] + ny))
    r = s.r
    r2 = r - d if s.ccw else r + d
    if r2 < 1e-4:
        return None
    k = r2 / r
    f = lambda p: (s.c[0] + (p[0] - s.c[0]) * k, s.c[1] + (p[1] - s.c[1]) * k)  # noqa: E731
    return Seg("A", f(s.p0), f(s.p1), s.c, s.ccw)


def _intersections(a: Seg, b: Seg) -> List[Pt]:
    """Giao của 2 đường mang (đường thẳng vô hạn / đường tròn)."""
    if a.kind == "L" and b.kind == "L":
        d1 = (a.p1[0] - a.p0[0], a.p1[1] - a.p0[1])
        d2 = (b.p1[0] - b.p0[0], b.p1[1] - b.p0[1])
        den = _cross(d1, d2)
        if abs(den) < 1e-12:
            return []
        t = _cross((b.p0[0] - a.p0[0], b.p0[1] - a.p0[1]), d2) / den
        return [(a.p0[0] + d1[0] * t, a.p0[1] + d1[1] * t)]
    if a.kind == "A" and b.kind == "L":
        a, b = b, a
    if a.kind == "L" and b.kind == "A":
        (x0, y0), (x1, y1) = a.p0, a.p1
        dx, dy = x1 - x0, y1 - y0
        fx, fy = x0 - b.c[0], y0 - b.c[1]
        A = dx * dx + dy * dy
        B = 2 * (fx * dx + fy * dy)
        C = fx * fx + fy * fy - b.r ** 2
        disc = B * B - 4 * A * C
        if A < 1e-12:
            return []
        if disc < 0:
            if disc > -1e-6 * A:
                disc = 0.0
            else:
                return []
        sq = math.sqrt(disc)
        return [(x0 + dx * t, y0 + dy * t) for t in ((-B - sq) / (2 * A), (-B + sq) / (2 * A))]
    # cung - cung
    (x0, y0), r0 = a.c, a.r
    (x1, y1), r1 = b.c, b.r
    d = math.hypot(x1 - x0, y1 - y0)
    if d < 1e-9 or d > r0 + r1 + 1e-6 or d < abs(r0 - r1) - 1e-6:
        return []
    aa = (r0 * r0 - r1 * r1 + d * d) / (2 * d)
    h = math.sqrt(max(r0 * r0 - aa * aa, 0.0))
    xm, ym = x0 + aa * (x1 - x0) / d, y0 + aa * (y1 - y0) / d
    return [(xm + h * (y1 - y0) / d, ym - h * (x1 - x0) / d), (xm - h * (y1 - y0) / d, ym + h * (x1 - x0) / d)]


def _valid(new: Seg, orig: Seg) -> bool:
    if new.kind == "L":
        v = (new.p1[0] - new.p0[0], new.p1[1] - new.p0[1])
        t = orig.tan0()
        return math.hypot(*v) > 1e-5 and v[0] * t[0] + v[1] * t[1] > 0
    if dist(new.p0, new.p1) < 1e-5:
        return False
    return abs(new.sweep) <= abs(orig.sweep) + 1e-6


def offset_loop(loop: Sequence[Seg], d: float) -> Tuple[List[Seg], List[str]]:
    """Bù dao sang TRÁI chiều chạy (vòng ngoài chạy CW → dao ra ngoài; vòng trong chạy CCW → dao vào trong).
    Góc lồi: thêm cung bán kính d quanh đỉnh. Góc lõm: cắt nhau. Đoạn bị nuốt mất thì bỏ và làm lại."""
    warns: List[str] = []
    origs = list(loop)
    for _ in range(len(origs) + 2):
        pairs = []
        for s in origs:
            o = _offset_seg(s, d)
            if o is None:
                warns.append(f"cung R{s.r:.2f} nhỏ hơn bán kính dao {d:.2f} -> góc sẽ to hơn bản vẽ")
            else:
                pairs.append((s, o))
        if not pairs:
            return [], warns + ["vòng biên quá nhỏ so với dao"]
        n = len(pairs)
        offs = [o for _, o in pairs]
        inserts: List[Optional[Seg]] = [None] * n
        for i in range(n):
            a_orig, a = pairs[i]
            b_orig, _ = pairs[(i + 1) % n]
            b = offs[(i + 1) % n]
            a = offs[i]
            if dist(a.p1, b.p0) < 1e-6:
                continue
            cr = _cross(a_orig.tan1(), b_orig.tan0())
            if cr < -1e-9 and dist(a_orig.p1, b_orig.p0) < 1e-3:
                inserts[i] = Seg("A", a.p1, b.p0, a_orig.p1, False)
            elif cr > 1e-9 or dist(a_orig.p1, b_orig.p0) >= 1e-3:
                ref = ((a.p1[0] + b.p0[0]) / 2, (a.p1[1] + b.p0[1]) / 2)
                cand = _intersections(a, b)
                if cand:
                    p = min(cand, key=lambda q: dist(q, ref))
                    offs[i] = replace(a, p1=p)
                    offs[(i + 1) % n] = replace(b, p0=p)
                else:
                    inserts[i] = Seg("L", a.p1, b.p0)
            else:
                inserts[i] = Seg("L", a.p1, b.p0)
        bad = [i for i in range(n) if not _valid(offs[i], pairs[i][0])]
        if bad and len(bad) < n:
            badset = {id(pairs[i][0]) for i in bad}
            origs = [s for s in origs if id(s) not in badset]
            warns.append("có đoạn biên ngắn hơn bán kính dao (khe hẹp) -> đã bỏ qua, kiểm tra lại")
            continue
        out: List[Seg] = []
        for i in range(n):
            out.append(offs[i])
            if inserts[i] is not None and dist(inserts[i].p0, inserts[i].p1) > 1e-6:
                out.append(inserts[i])
        # khép kín tuyệt đối
        for i in range(len(out)):
            nxt = out[(i + 1) % len(out)]
            out[i] = replace(out[i], p1=nxt.p0)
        return out, sorted(set(warns))
    return [], warns + ["không bù dao được vòng biên này"]


def rotate_loop_start(loop: List[Seg]) -> List[Seg]:
    """Bắt đầu chạy từ đầu đoạn thẳng dài nhất (giống cách lập trình mẫu)."""
    best = max(range(len(loop)), key=lambda i: (loop[i].kind == "L", loop[i].length))
    return loop[best:] + loop[:best]
