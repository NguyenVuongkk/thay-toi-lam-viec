"""Xuất mô hình 3D STEP (AP214, đơn vị mm) cho chi tiết jig + bản lắp ráp kiểm tra lắp ghép.

Dùng OpenCascade (gói `cadquery-ocp-novtk`, import tên `OCP`) → khối đặc chính xác: lỗ là mặt trụ thật
(mate đồng tâm được trong CAD), hốc/cửa sổ là lăng trụ theo biên dạng.

Hệ tọa độ mỗi chi tiết giống chương trình CNC: gốc (0,0) = góc dưới-trái phôi, Z0 = MẶT TRÊN,
chi tiết nằm trong Z ∈ [−dày, 0]. Nguyên công mặt dưới khoét từ Z = −dày lên.

Bản lắp ráp (`<mã đơn>_LAP_RAP.step`): đế jig + tấm ép (nếu có) + bảng mạch + thân linh kiện dạng hộp
(kích thước từ thư viện), đặt đúng vị trí; kèm kiểm tra giao nhau (va chạm) linh kiện ↔ jig.

Hạn chế: vát mép cửa sổ hàn (chamfer) không dựng trong 3D; chốt/bạc mua sẵn không vẽ (chỉ có lỗ).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path

from ..models import BoardData, JigDesign, JigPart
from .rules import fmt


class Step3DUnavailable(RuntimeError):
    pass


def available() -> bool:
    try:
        import OCP  # noqa: F401
        return True
    except Exception:  # noqa: BLE001
        return False


def _ocp():
    try:
        from OCP import BRepAlgoAPI, BRepBuilderAPI, BRepPrimAPI, gp  # noqa: F401
    except Exception as e:  # noqa: BLE001
        raise Step3DUnavailable("Chưa cài thư viện 3D OpenCascade (pip install cadquery-ocp-novtk)") from e


# ================================================================ dựng hình
def _dedupe(pts, tol: float = 1e-4):
    out = []
    for p in pts:
        p = (float(p[0]), float(p[1]))
        if not out or math.dist(out[-1], p) > tol:
            out.append(p)
    if len(out) > 2 and math.dist(out[0], out[-1]) <= tol:
        out.pop()
    return out


def _prism(pts, z0: float, z1: float):
    """Lăng trụ đứng: đa giác pts (XY) từ z0 lên z1."""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakePolygon
    from OCP.BRepPrimAPI import BRepPrimAPI_MakePrism
    from OCP.gp import gp_Pnt, gp_Vec
    pts = _dedupe(pts)
    if len(pts) < 3:
        return None
    poly = BRepBuilderAPI_MakePolygon()
    for x, y in pts:
        poly.Add(gp_Pnt(x, y, z0))
    poly.Close()
    if not poly.IsDone():
        return None
    face = BRepBuilderAPI_MakeFace(poly.Wire(), True)
    if not face.IsDone():
        return None
    return BRepPrimAPI_MakePrism(face.Face(), gp_Vec(0, 0, z1 - z0)).Shape()


def _cyl(x: float, y: float, d: float, z0: float, z1: float):
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
    return BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(x, y, z0), gp_Dir(0, 0, 1)), d / 2, z1 - z0).Shape()


def _shape_list(shapes):
    try:
        from OCP.TopTools import TopTools_ListOfShape as L
    except ImportError:            # OCP ≥ 7.8: kiểu list chung
        from OCP.OCP.collections import List_TopoDS_Shape as L
    lst = L()
    for s in shapes:
        lst.Append(s)
    return lst


def _cut_all(base, tools):
    """Trừ một lượt mọi tool (danh sách tool, cho phép tool chồng nhau)."""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
    if not tools:
        return base
    op = BRepAlgoAPI_Cut()
    op.SetArguments(_shape_list([base]))
    op.SetTools(_shape_list(tools))
    op.SetRunParallel(True)
    op.Build()
    if not op.IsDone():
        raise RuntimeError("Lỗi phép trừ khối 3D")
    return op.Shape()


def _move(shape, dx: float = 0.0, dy: float = 0.0, dz: float = 0.0, rot_deg: float = 0.0,
          cx: float = 0.0, cy: float = 0.0):
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
    from OCP.gp import gp_Ax1, gp_Dir, gp_Pnt, gp_Trsf, gp_Vec
    t = gp_Trsf()
    if rot_deg:
        t.SetRotation(gp_Ax1(gp_Pnt(cx, cy, 0), gp_Dir(0, 0, 1)), math.radians(rot_deg))
        shape = BRepBuilderAPI_Transform(shape, t, True).Shape()
        t = gp_Trsf()
    t.SetTranslation(gp_Vec(dx, dy, dz))
    return BRepBuilderAPI_Transform(shape, t, True).Shape()


def volume(shape) -> float:
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    g = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, g)
    return g.Mass()


def part_solid(part: JigPart):
    """Khối đặc 1 chi tiết CNC (Z0 = mặt trên)."""
    from shapely.geometry import LineString
    _ocp()
    T = float(part.thickness)
    body = _prism(part.outline, -T, 0.0)
    if body is None:
        raise ValueError(f"{part.part_no}: biên chi tiết không hợp lệ")
    up = 1.0                                   # tool vượt khỏi mặt để phép trừ sạch
    tools = []
    for f in part.features:
        bottom = f.side == "bottom"
        if f.kind in ("profile", "chamfer"):
            continue
        thru = f.kind == "through_cut" or f.depth >= T - 1e-6
        if thru:
            z0, z1 = -T - up, up
        elif bottom:
            z0, z1 = -T - up, -T + f.depth
        else:
            z0, z1 = -f.depth, up
        if f.kind in ("hole", "counterbore"):
            if f.d > 0 and f.depth > 0:
                tools.append(_cyl(f.x, f.y, f.d, z0, z1))
        elif f.kind == "slot":
            g = LineString(f.polygon).buffer(f.width / 2, 16)
            s = _prism(list(g.exterior.coords), z0, z1)
            if s is not None:
                tools.append(s)
        elif f.kind == "through_cut" or (f.kind == "pocket" and f.depth > 0):
            s = _prism(f.polygon, z0, z1)
            if s is not None:
                tools.append(s)
    return _cut_all(body, tools)


# ================================================================ lắp ráp
@dataclass
class Body:
    name: str
    shape: object
    kind: str = "jig"          # jig / pcb / comp


@dataclass
class StepResult:
    part_files: list[Path] = field(default_factory=list)
    assembly_file: Path | None = None
    collisions: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def _pcb_z(design: JigDesign, board: BoardData) -> float:
    """Cao độ mặt dưới PCB trong hệ đế (Z0 = mặt trên đế)."""
    p = design.params or {}
    if not p.get("use_seat_pocket", True):
        return 0.0
    sd = p.get("seat_depth")
    if sd is None:
        sd = board.thickness + float(p.get("seat_extra", 0.1))
    return -float(sd)


def assembly_bodies(design: JigDesign, board: BoardData | None) -> tuple[list[Body], list[str]]:
    _ocp()
    notes: list[str] = []
    offs = (design.params or {}).get("part_board_offsets", {}) or {}
    cnc = [p for p in design.parts if p.make == "cnc"]
    if not cnc:
        return [], ["Thiết kế không có chi tiết CNC"]
    base = cnc[0]
    ob = offs.get(base.part_no, (design.params or {}).get("board_offset", [0, 0]))
    bodies = [Body(f"{base.part_no} {base.name}", part_solid(base))]
    z_pcb = _pcb_z(design, board) if board else 0.0
    tp = board.thickness if board else 1.6
    for p in cnc[1:]:
        if p.part_no not in offs:
            notes.append(f"{p.part_no}: chưa có vị trí lắp — chỉ xuất file riêng")
            continue
        ot = offs[p.part_no]
        s = _move(part_solid(p), ob[0] - ot[0], ob[1] - ot[1], z_pcb + tp + p.thickness)
        bodies.append(Body(f"{p.part_no} {p.name}", s))
    if board and len(board.outline) >= 3:
        pcb = _prism([(x + ob[0], y + ob[1]) for x, y in board.outline], z_pcb, z_pcb + tp)
        if pcb is not None:
            bodies.append(Body(f"PCB {board.name or ''}".strip(), pcb, "pcb"))
        dflt = float((design.params or {}).get("default_comp_size", 3.0))
        dflt_h = float((design.params or {}).get("default_comp_height", 3.0))
        for c in board.components:
            L, W = c.length or dflt, c.width or dflt
            H = c.height if c.height is not None else dflt_h
            if H <= 0:
                continue
            cx, cy = c.x + ob[0], c.y + ob[1]
            z0, z1 = (z_pcb + tp, z_pcb + tp + H) if c.side == "top" else (z_pcb - H, z_pcb)
            box = _prism([(cx - L / 2, cy - W / 2), (cx + L / 2, cy - W / 2), (cx + L / 2, cy + W / 2),
                          (cx - L / 2, cy + W / 2)], z0, z1)
            if box is None:
                continue
            if c.rotation:
                box = _move(box, rot_deg=c.rotation, cx=cx, cy=cy)
            bodies.append(Body(f"{c.ref} {c.package}".strip(), box, "comp"))
    return bodies, notes


def check_collisions(bodies: list[Body], min_vol: float = 0.01) -> list[str]:
    """Thể tích giao nhau giữa linh kiện/PCB và chi tiết jig (mm³)."""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
    from OCP.Bnd import Bnd_Box
    from OCP.BRepBndLib import BRepBndLib
    jig = [b for b in bodies if b.kind == "jig"]
    others = [b for b in bodies if b.kind != "jig"]

    def bbox(s):
        bb = Bnd_Box()
        BRepBndLib.Add_s(s, bb)
        return bb

    jb = [(j, bbox(j.shape)) for j in jig]
    out = []
    for o in others:
        ob = bbox(o.shape)
        for j, bb in jb:
            if ob.IsOut(bb):
                continue
            v = volume(BRepAlgoAPI_Common(o.shape, j.shape).Shape())
            if v > min_vol:
                out.append(f"VA CHẠM: {o.name} lấn vào {j.name.split(' ')[0]} {fmt(v)} mm³")
    return out


# ================================================================ ghi file
def _quiet() -> None:
    """Tắt log thống kê của OpenCascade (in ra console)."""
    try:
        from OCP.Message import Message, Message_Gravity
        ps = Message.DefaultMessenger_s().Printers()
        for i in range(1, ps.Size() + 1):
            ps.Value(i).SetTraceLevel(Message_Gravity.Message_Fail)
    except Exception:  # noqa: BLE001
        pass


def write_step(bodies: list[Body], path: Path) -> Path:
    """Ghi STEP AP214 (mm); mỗi khối 1 product mang tên riêng."""
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.Interface import Interface_Static
    from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer
    _quiet()
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    Interface_Static.SetCVal_s("write.step.schema", "AP214IS")
    Interface_Static.SetCVal_s("write.step.unit", "MM")
    w = STEPControl_Writer()
    for b in bodies:
        Interface_Static.SetCVal_s("write.step.product.name", _ascii_name(b.name))
        w.Transfer(b.shape, STEPControl_AsIs)
    if w.Write(str(path)) != IFSelect_RetDone:
        raise RuntimeError(f"Không ghi được {path}")
    return path


def _ascii_name(s: str) -> str:
    import unicodedata
    s = unicodedata.normalize("NFD", s.replace("Đ", "D").replace("đ", "d"))
    return "".join(ch for ch in s if unicodedata.category(ch) != "Mn" and ord(ch) < 128) or "PART"


def export_part_step(part: JigPart, path: Path) -> Path:
    return write_step([Body(f"{part.part_no} {part.name}", part_solid(part))], path)


def export_design_step(design: JigDesign, board: BoardData | None, out_dir: Path,
                       assembly: bool = True) -> StepResult:
    """Xuất <part_no>.step cho mọi chi tiết CNC + <mã đơn>_LAP_RAP.step (kèm kiểm tra va chạm)."""
    _ocp()
    out_dir = Path(out_dir)
    res = StepResult()
    for p in design.parts:
        if p.make == "cnc":
            res.part_files.append(export_part_step(p, out_dir / f"{p.part_no}.step"))
    if assembly:
        bodies, notes = assembly_bodies(design, board)
        res.notes += notes
        if bodies:
            res.collisions = check_collisions(bodies)
            res.assembly_file = write_step(bodies, out_dir / f"{design.order_code}_LAP_RAP.step")
    return res
