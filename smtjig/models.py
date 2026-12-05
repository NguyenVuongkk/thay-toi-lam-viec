"""Mô hình dữ liệu dùng chung cho toàn bộ phần mềm.

Quy ước:
- Đơn vị chiều dài: mm. Thời gian: phút. Tiền: VND.
- Tọa độ bảng mạch: gốc (0,0) tại góc dưới-trái của khung bao (bounding box) đường viền
  bảng mạch, nhìn từ MẶT TRÊN (top). Linh kiện mặt dưới vẫn dùng tọa độ nhìn từ mặt trên.
- Tọa độ chi tiết jig: gốc (0,0) tại góc dưới-trái của phôi, Z=0 tại mặt trên phôi
  (đúng gốc phôi G54 cho thợ CNC). Mặt "top" của chi tiết là mặt gia công đầu tiên.
- Đa giác: list[(x, y)], không cần lặp lại điểm đầu ở cuối.
"""
from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass, field
from typing import Optional

Point = tuple[float, float]
Polygon = list[Point]

# ---------------------------------------------------------------- hằng số
JIG_TYPES: dict[str, str] = {
    "smt_carrier": "Carrier SMT (khay chạy suốt dây chuyền)",
    "wave_pallet": "Pallet hàn sóng",
    "reflow_carrier": "Carrier reflow",
    "print_support": "Jig đỡ in kem",
    "router_fixture": "Đồ gá phân bản / router",
    "assembly_jig": "Jig lắp ráp (bắt ốc, lắp ghép)",
}

ORDER_STATUSES: dict[str, str] = {
    "quoting": "Đang báo giá",
    "design_review": "Chờ duyệt bản vẽ",
    "machining": "Đang gia công",
    "assembly": "Đang lắp ráp",
    "waiting_delivery": "Chờ giao hàng",
    "delivered": "Đã giao hàng",
    "cancelled": "Đã hủy",
}

FILE_KINDS: dict[str, str] = {
    "gerber": "Gerber (lớp đồng/kem/silk/viền)",
    "drill": "File khoan Excellon",
    "pnp": "Pick & Place / Centroid",
    "bom": "BOM",
    "photo": "Ảnh bảng mạch",
    "other": "Khác",
}

SIDES = ("top", "bottom")


# ---------------------------------------------------------------- bảng mạch
@dataclass
class Hole:
    x: float
    y: float
    d: float
    plated: bool = True


@dataclass
class Pad:
    x: float
    y: float
    w: float
    h: float
    side: str = "top"          # top / bottom
    shape: str = "rect"        # rect / circle / obround / poly


@dataclass
class Component:
    ref: str
    package: str = ""
    value: str = ""
    x: float = 0.0
    y: float = 0.0
    rotation: float = 0.0
    side: str = "top"
    length: Optional[float] = None   # kích thước thân theo trục X khi rotation=0
    width: Optional[float] = None    # theo trục Y khi rotation=0
    height: Optional[float] = None   # chiều cao tính từ mặt bảng mạch
    is_tht: bool = False             # linh kiện cắm (xuyên lỗ)
    dims_source: str = ""            # library / estimated / manual / unknown
    part_number: str = ""            # MPN từ BOM
    dims_confidence: float = 1.0     # độ tin cậy kích thước 0..1

    def has_dims(self) -> bool:
        return None not in (self.length, self.width, self.height)

    def footprint_polygon(self, clearance: float = 0.0) -> Polygon:
        """Hình chữ nhật thân linh kiện (đã xoay) + khe hở, theo tọa độ bảng mạch."""
        L = (self.length or 1.0) / 2 + clearance
        W = (self.width or 1.0) / 2 + clearance
        a = math.radians(self.rotation)
        c, s = math.cos(a), math.sin(a)
        pts = [(-L, -W), (L, -W), (L, W), (-L, W)]
        return [(self.x + px * c - py * s, self.y + px * s + py * c) for px, py in pts]


@dataclass
class BoardData:
    name: str = ""
    outline: Polygon = field(default_factory=list)
    thickness: float = 1.6
    holes: list[Hole] = field(default_factory=list)
    components: list[Component] = field(default_factory=list)
    pads: list[Pad] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def width(self) -> float:
        return max((p[0] for p in self.outline), default=0.0) - min((p[0] for p in self.outline), default=0.0)

    @property
    def height(self) -> float:
        return max((p[1] for p in self.outline), default=0.0) - min((p[1] for p in self.outline), default=0.0)

    def mounting_holes(self, min_d: float = 2.5) -> list[Hole]:
        """Lỗ bắt vít / lỗ định vị: lỗ không mạ hoặc đường kính lớn."""
        return [h for h in self.holes if (not h.plated and h.d >= 1.5) or h.d >= min_d]

    def components_on(self, side: str) -> list[Component]:
        return [c for c in self.components if c.side == side]

    def to_dict(self) -> dict:
        return asdict(self)

    @staticmethod
    def from_dict(d: dict) -> "BoardData":
        return BoardData(
            name=d.get("name", ""),
            outline=[tuple(p) for p in d.get("outline", [])],
            thickness=d.get("thickness", 1.6),
            holes=[Hole(**h) for h in d.get("holes", [])],
            components=[Component(**c) for c in d.get("components", [])],
            pads=[Pad(**p) for p in d.get("pads", [])],
            warnings=list(d.get("warnings", [])),
        )


# ---------------------------------------------------------------- thiết kế jig
@dataclass
class Feature:
    """Một nguyên công trên chi tiết jig.

    kind:
      - "pocket": hốc kín, đáy phẳng, sâu `depth` (polygon)
      - "through_cut": cắt thủng theo polygon (cửa sổ hàn, lỗ thoát nhiệt lớn)
      - "profile": cắt biên ngoài chi tiết theo polygon (thường = outline)
      - "hole": khoan lỗ tròn tại (x,y) đường kính d, sâu depth (depth >= thickness = thủng)
      - "counterbore": khoét bậc cho đầu vít: d = đường kính bậc, depth = sâu bậc
      - "chamfer": vát mép cạnh dưới cửa sổ hàn (polygon, depth = chiều sâu vát)
      - "slot": rãnh chạy dao router: polyline (polygon không khép kín), width, depth
      - "engrave": khắc chữ 1 nét `text`, góc dưới-trái (x,y), width = chiều cao chữ, d = góc xoay,
                   depth = sâu khắc, polygon = khung bao chữ; text rỗng = khắc theo nét polygon
                   (vd mũi tên chiều chạy băng tải)
    side: mặt gia công "top" hoặc "bottom" (bottom => phải lật phôi, gá lần 2)
    """
    kind: str
    side: str = "top"
    polygon: Polygon = field(default_factory=list)
    x: float = 0.0
    y: float = 0.0
    d: float = 0.0
    depth: float = 0.0
    width: float = 0.0
    note: str = ""
    tolerance: str = ""   # ví dụ "H7" cho lỗ chốt định vị
    role: str = ""        # vai trò để vẽ/đặt layer: seat / rail / handle / finger / window / engrave / arrow
    text: str = ""        # chuỗi khắc (kind="engrave")
    align: str = ""       # canh chữ khắc (chỉ để ghi nhớ; x,y đã là góc dưới-trái): left / center / right


@dataclass
class JigPart:
    part_no: str
    name: str
    material: str
    thickness: float
    stock_x: float
    stock_y: float
    qty: int = 1
    outline: Polygon = field(default_factory=list)
    features: list[Feature] = field(default_factory=list)
    make: str = "cnc"          # cnc / lathe / purchase
    notes: str = ""


@dataclass
class PurchasedItem:
    code: str
    name: str
    category: str              # raw_plate / pin / bushing / screw / spring / clamp / magnet / handle / other
    spec: str = ""
    qty: float = 1.0           # số lượng cho 1 bộ jig
    unit: str = "cái"
    material: str = ""


@dataclass
class JigDesign:
    order_code: str
    jig_type: str
    board_name: str = ""
    board_w: float = 0.0
    board_h: float = 0.0
    parts: list[JigPart] = field(default_factory=list)
    purchased: list[PurchasedItem] = field(default_factory=list)
    assembly_minutes: float = 0.0     # cho 1 bộ jig
    notes: list[str] = field(default_factory=list)
    params: dict = field(default_factory=dict)

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False, indent=1)

    @staticmethod
    def from_json(s: str) -> "JigDesign":
        d = json.loads(s)
        parts = []
        for p in d.get("parts", []):
            feats = [Feature(**{**f, "polygon": [tuple(q) for q in f.get("polygon", [])]})
                     for f in p.get("features", [])]
            parts.append(JigPart(**{**p, "outline": [tuple(q) for q in p.get("outline", [])],
                                    "features": feats}))
        return JigDesign(
            order_code=d["order_code"], jig_type=d["jig_type"],
            board_name=d.get("board_name", ""), board_w=d.get("board_w", 0.0),
            board_h=d.get("board_h", 0.0), parts=parts,
            purchased=[PurchasedItem(**x) for x in d.get("purchased", [])],
            assembly_minutes=d.get("assembly_minutes", 0.0),
            notes=list(d.get("notes", [])), params=dict(d.get("params", {})),
        )


# ---------------------------------------------------------------- CAM
@dataclass
class CamProgram:
    """Một chương trình CNC cho 1 lần gá (1 mặt) của 1 chi tiết."""
    part_no: str
    side: str
    program_no: int              # số O Fanuc
    filename: str
    gcode: str
    tools: list[str] = field(default_factory=list)   # mô tả dao: "T1 Dao phay D6 ..."
    cut_minutes: float = 0.0
    setup_minutes: float = 0.0
    warnings: list[str] = field(default_factory=list)

    @property
    def total_minutes(self) -> float:
        return self.cut_minutes + self.setup_minutes
