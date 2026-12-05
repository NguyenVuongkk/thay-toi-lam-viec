"""Căn chỉnh ảnh chụp bảng mạch trùng với dữ liệu Gerber và đo chiều cao linh kiện trên ảnh.

Nguyên lý:
1. Người dùng chấm >= 4 điểm tương ứng (góc bảng mạch, lỗ định vị...) giữa ảnh và Gerber
   -> tính ma trận chiếu phẳng H (homography): tọa độ bảng mạch (mm) -> pixel ảnh.
2. Nếu ảnh chụp NGHIÊNG (khuyên 30–60°), từ H suy ra được tiêu cự và tư thế máy ảnh
   (giả thiết tâm ảnh ở giữa, điểm ảnh vuông) -> ma trận chiếu 3D P = K [r1 r2 r3 t].
3. Có P thì:
   - vẽ khối hộp 3D của từng linh kiện theo chiều cao trong dữ liệu chồng lên ảnh: mặt trên
     khối không trùng đỉnh linh kiện thật => chiều cao sai;
   - người dùng chấm vào đỉnh linh kiện trên ảnh -> giải ra chiều cao thật (mm).
Ảnh chụp thẳng góc (song song mặt bảng) chỉ căn được 2D, không đo được chiều cao.
"""
from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Optional, Sequence

import numpy as np

from smtjig.models import BoardData, Component, Point

MIN_TILT_DEG = 12.0          # góc nghiêng tối thiểu của ảnh để đo chiều cao


# ---------------------------------------------------------------- ma trận chiếu phẳng
def _normalize(pts: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    c = pts.mean(axis=0)
    d = np.sqrt(((pts - c) ** 2).sum(axis=1)).mean() or 1.0
    s = math.sqrt(2) / d
    T = np.array([[s, 0, -s * c[0]], [0, s, -s * c[1]], [0, 0, 1.0]])
    ph = np.c_[pts, np.ones(len(pts))] @ T.T
    return ph, T


def homography(src: Sequence[Point], dst: Sequence[Point]) -> np.ndarray:
    """H (3x3) sao cho dst ~ H·src. 2 điểm: đồng dạng; 3 điểm: affine; >=4: phối cảnh (DLT chuẩn hóa)."""
    s = np.asarray(src, float)
    d = np.asarray(dst, float)
    n = len(s)
    if n != len(d) or n < 2:
        raise ValueError("Cần ít nhất 2 cặp điểm tương ứng")
    if n == 2:
        a = complex(*s[0]), complex(*s[1])
        b = complex(*d[0]), complex(*d[1])
        if abs(a[1] - a[0]) < 1e-12:
            raise ValueError("Hai điểm trùng nhau")
        m = (b[1] - b[0]) / (a[1] - a[0])
        t = b[0] - m * a[0]
        return np.array([[m.real, -m.imag, t.real], [m.imag, m.real, t.imag], [0, 0, 1.0]])
    if n == 3:
        A = np.c_[s, np.ones(3)]
        if abs(np.linalg.det(A)) < 1e-9:
            raise ValueError("Ba điểm thẳng hàng")
        M = np.linalg.solve(A, d)          # 3x2
        return np.vstack([M.T, [0, 0, 1.0]])
    sn, Ts = _normalize(s)
    dn, Td = _normalize(d)
    rows = []
    for (x, y, _), (u, v, _) in zip(sn, dn):
        rows.append([-x, -y, -1, 0, 0, 0, u * x, u * y, u])
        rows.append([0, 0, 0, -x, -y, -1, v * x, v * y, v])
    _, sv, Vt = np.linalg.svd(np.asarray(rows))
    if n >= 4 and sv[-2] < 1e-10:
        raise ValueError("Các điểm suy biến (thẳng hàng / trùng nhau)")
    Hn = Vt[-1].reshape(3, 3)
    H = np.linalg.inv(Td) @ Hn @ Ts
    return H / H[2, 2]


def apply_h(H: np.ndarray, pts: Sequence[Point]) -> list[Point]:
    p = np.c_[np.asarray(pts, float), np.ones(len(pts))] @ np.asarray(H).T
    return [(float(a / c), float(b / c)) for a, b, c in p]


# ---------------------------------------------------------------- máy ảnh 3D
@dataclass
class Camera:
    """P = K [r1 r2 r3 t] : (x, y, z mm; z = chiều cao về phía máy ảnh) -> pixel."""
    P: np.ndarray
    focal_px: float
    tilt_deg: float              # góc giữa trục máy ảnh và pháp tuyến bảng mạch

    def project(self, pts3: Sequence[tuple[float, float, float]]) -> list[Point]:
        X = np.c_[np.asarray(pts3, float), np.ones(len(pts3))] @ self.P.T
        return [(float(a / c), float(b / c)) for a, b, c in X]

    def height_at(self, x: float, y: float, u: float, v: float) -> tuple[float, float]:
        """Chiều cao h (mm) sao cho điểm (x, y, h) chiếu trúng pixel (u, v).
        Trả (h, độ nhạy mm/pixel)."""
        P = self.P
        a = P[:, 0] * x + P[:, 1] * y + P[:, 3]
        b = P[:, 2]
        A = np.array([u * b[2] - b[0], v * b[2] - b[1]])
        r = np.array([a[0] - u * a[2], a[1] - v * a[2]])
        den = float(A @ A)
        if den < 1e-18:
            return float("nan"), float("inf")
        h = float(A @ r) / den
        # đạo hàm pixel theo h tại nghiệm -> mm mỗi pixel
        w = a[2] + h * b[2]
        du = (b[0] * w - (a[0] + h * b[0]) * b[2]) / (w * w)
        dv = (b[1] * w - (a[1] + h * b[1]) * b[2]) / (w * w)
        g = math.hypot(du, dv)
        return h, (1.0 / g if g > 1e-12 else float("inf"))


def camera_from_h(H: np.ndarray, image_size: tuple[int, int]) -> Optional[Camera]:
    """Suy tiêu cự + tư thế máy ảnh từ H (giả thiết tâm ảnh ở giữa, điểm ảnh vuông).
    None nếu ảnh gần như chụp thẳng góc (không xác định được tiêu cự)."""
    w, h = image_size
    cx, cy = w / 2.0, h / 2.0
    T = np.array([[1, 0, -cx], [0, 1, -cy], [0, 0, 1.0]])
    Hc = T @ np.asarray(H, float)
    h1, h2 = Hc[:, 0], Hc[:, 1]
    cands = []
    den1 = h1[2] * h2[2]
    if abs(den1) > 1e-15:
        f2 = -(h1[0] * h2[0] + h1[1] * h2[1]) / den1
        if f2 > 0:
            cands.append((abs(den1), f2))
    den2 = h1[2] ** 2 - h2[2] ** 2
    if abs(den2) > 1e-15:
        f2 = -(h1[0] ** 2 + h1[1] ** 2 - h2[0] ** 2 - h2[1] ** 2) / den2
        if f2 > 0:
            cands.append((abs(den2), f2))
    if not cands:
        return None
    f2 = sum(wt * v for wt, v in cands) / sum(wt for wt, _ in cands)
    f = math.sqrt(f2)
    if not (0.2 * max(w, h) <= f <= 20 * max(w, h)):
        return None
    K = np.array([[f, 0, cx], [0, f, cy], [0, 0, 1.0]])
    B = np.linalg.inv(K) @ np.asarray(H, float)
    lam = 2.0 / (np.linalg.norm(B[:, 0]) + np.linalg.norm(B[:, 1]))
    if B[2, 2] * lam < 0:                 # bảng mạch phải nằm trước máy ảnh (t_z > 0)
        lam = -lam
    r1, r2, t = lam * B[:, 0], lam * B[:, 1], lam * B[:, 2]
    # trực chuẩn hóa r1, r2 (giữ hướng, cho phép ảnh lật gương)
    U, _, Vt = np.linalg.svd(np.c_[r1, r2], full_matrices=False)
    R2 = U @ Vt
    r1, r2 = R2[:, 0], R2[:, 1]
    r3 = np.cross(r1, r2)
    # chiều cao dương hướng về phía máy ảnh
    Rm = np.c_[r1, r2, r3]
    C = -Rm.T @ t
    if C[2] < 0:
        r3 = -r3
    tilt = math.degrees(math.acos(min(1.0, abs(float(r3[2])))))
    P = K @ np.c_[r1, r2, r3, t]
    if tilt < MIN_TILT_DEG:
        return None
    return Camera(P=P, focal_px=f, tilt_deg=tilt)


# ---------------------------------------------------------------- dữ liệu căn chỉnh
@dataclass
class PhotoAlignment:
    photo: str = ""
    image_size: tuple[int, int] = (0, 0)
    board_pts: list[Point] = field(default_factory=list)      # mm (tọa độ bảng mạch)
    photo_pts: list[Point] = field(default_factory=list)      # pixel
    labels: list[str] = field(default_factory=list)
    measured: dict[str, float] = field(default_factory=dict)  # ref -> chiều cao đo (mm)

    def ready(self) -> bool:
        return len(self.board_pts) >= 4 and len(self.board_pts) == len(self.photo_pts)

    def H(self) -> np.ndarray:
        return homography(self.board_pts, self.photo_pts)

    def rms_px(self) -> float:
        if len(self.board_pts) < 4:
            return 0.0
        H = self.H()
        pr = apply_h(H, self.board_pts)
        return math.sqrt(sum((a - c) ** 2 + (b - d) ** 2 for (a, b), (c, d) in zip(pr, self.photo_pts))
                         / len(pr))

    def camera(self) -> Optional[Camera]:
        if not self.ready():
            return None
        try:
            return camera_from_h(self.H(), self.image_size)
        except (ValueError, np.linalg.LinAlgError):
            return None

    # ------------------------------------------------ lưu / đọc (file .align.json cạnh ảnh)
    @staticmethod
    def path_for(photo: Path | str) -> Path:
        p = Path(photo)
        return p.with_name(p.name + ".align.json")

    def save(self) -> Path:
        out = self.path_for(self.photo)
        d = asdict(self)
        out.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
        return out

    @staticmethod
    def load(photo: Path | str) -> Optional["PhotoAlignment"]:
        f = PhotoAlignment.path_for(photo)
        if not f.is_file():
            return None
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return PhotoAlignment(photo=str(photo), image_size=tuple(d.get("image_size", (0, 0))),
                              board_pts=[tuple(p) for p in d.get("board_pts", [])],
                              photo_pts=[tuple(p) for p in d.get("photo_pts", [])],
                              labels=list(d.get("labels", [])),
                              measured={k: float(v) for k, v in d.get("measured", {}).items()})


# ---------------------------------------------------------------- điểm tham chiếu gợi ý
def reference_points(board: BoardData) -> list[tuple[str, Point]]:
    """Điểm dễ nhận trên ảnh: 4 góc khung bảng mạch + lỗ định vị/bắt vít."""
    out: list[tuple[str, Point]] = []
    if board.outline:
        xs = [p[0] for p in board.outline]
        ys = [p[1] for p in board.outline]
        x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
        out += [("Góc dưới-trái", (x0, y0)), ("Góc dưới-phải", (x1, y0)),
                ("Góc trên-phải", (x1, y1)), ("Góc trên-trái", (x0, y1))]
    for i, h in enumerate(sorted(board.mounting_holes(), key=lambda h: (h.y, h.x)), 1):
        out.append((f"Lỗ Ø{h.d:g} ({h.x:.1f}; {h.y:.1f})", (h.x, h.y)))
    return out


def component_box(c: Component, height: Optional[float] = None) -> list[tuple[float, float, float]]:
    """8 đỉnh khối hộp thân linh kiện (4 đáy rồi 4 nắp)."""
    h = c.height if height is None else height
    base = c.footprint_polygon()
    return [(x, y, 0.0) for x, y in base] + [(x, y, float(h or 0.0)) for x, y in base]


def height_report(board: BoardData, al: PhotoAlignment, tol: float = 0.5,
                  rel: float = 0.2) -> list[dict]:
    """So sánh chiều cao đo trên ảnh với dữ liệu: [{ref, data, photo, diff, ok}]."""
    rows = []
    by_ref = {c.ref: c for c in board.components}
    for ref, hm in al.measured.items():
        c = by_ref.get(ref)
        if c is None:
            continue
        hd = c.height
        diff = None if hd is None else hm - hd
        ok = diff is not None and abs(diff) <= max(tol, rel * (hd or 0))
        rows.append({"ref": ref, "package": c.package, "data": hd, "photo": round(hm, 2),
                     "diff": None if diff is None else round(diff, 2), "ok": ok})
    return rows


def visible_side(H: np.ndarray, at: Point) -> str:
    """Ảnh chụp mặt nào: 'top' hoặc 'bottom' (theo hướng lật của phép chiếu tại điểm `at`).
    Trục Y ảnh hướng xuống, trục Y bảng mạch hướng lên -> ảnh mặt trên có định thức âm."""
    x, y = at
    e = 0.5
    (u0, v0), (ux, vx), (uy, vy) = apply_h(H, [(x, y), (x + e, y), (x, y + e)])
    det = (ux - u0) * (vy - v0) - (uy - u0) * (vx - v0)
    return "top" if det < 0 else "bottom"
