"""Quy trình tổng: nối các module thành luồng nghiệp vụ hoàn chỉnh.

Luồng một đơn hàng:
 1. create_order()                         -> trạng thái 'quoting' (Đang báo giá)
 2. import_board_files()                   -> lưu file, phân tích Gerber/PnP/BOM, trả linh kiện chưa rõ kích thước
 3. set_component_dims()                   -> người dùng nhập kích thước, thư viện TỰ HỌC, cập nhật bảng mạch
 4. make_preliminary_design()              -> thiết kế sơ bộ + bản vẽ PDF/PNG (nội bộ)
 5. estimate_order()                       -> ước tính thời gian gia công (CAM thật), chi phí, NGÀY CÓ THỂ GIAO
 6. make_quotation_pdf()                   -> báo giá PDF
 7. confirm_order()                        -> khách chốt -> 'design_review' (gửi bản vẽ sơ bộ để duyệt)
 8. approve_and_release()                  -> duyệt -> bóc tách chi tiết, DXF, chương trình CNC, vật tư,
                                              đơn mua hàng tự động, lập lịch máy -> 'machining'
 9. scheduler.start_job/finish_job         -> tự chuyển 'assembly' -> 'waiting_delivery'
10. deliver()                              -> phiếu giao hàng PDF -> 'delivered'
"""
from __future__ import annotations

import math
from datetime import date, datetime
from pathlib import Path
from typing import Any, Optional

from .auth import require as _require
from .db import Database, now_str
from .models import BoardData, Component, JigDesign
from . import orders as O


# ------------------------------------------------------------------ bảng mạch
def import_board_files(db: Database, order_id: int, paths: list[Any], thickness: float = 1.6
                       ) -> tuple[BoardData, list[Component]]:
    """Lưu file vào thư mục đơn, phân tích bảng mạch, trả (board, linh kiện cần xác nhận kích thước)."""
    _require(db, "order.design")
    from .gerber.board import NC_ROLES, analyze_board, collect_files, identify_layer

    o = O.get_order(db, order_id)
    in_dir = O.order_dir(db, order_id) / "input"
    work = O.order_dir(db, order_id) / "work"
    work.mkdir(parents=True, exist_ok=True)
    files = collect_files([Path(p) for p in paths], work)
    kind_map = {"pnp": "pnp", "bom": "bom", "photo": "photo"}
    for src in paths:
        src = Path(src)
        if src.is_file():
            if src.suffix.lower() == ".zip":
                kind = "gerber"
            else:
                role = identify_layer(src)
                kind = kind_map.get(role, "drill" if role in NC_ROLES else
                                    "other" if role in ("unknown", "doc", "netlist") else "gerber")
            O.add_order_file(db, order_id, src, kind)
    # Phân tích trên các file đã gom (không gồm ảnh)
    board_files = [f for f in files if f.suffix.lower() not in (".jpg", ".jpeg", ".png", ".bmp")]
    board = analyze_board(board_files, db=db, thickness=thickness, name=o.get("board_name") or "")
    if not o.get("board_name") and board.name:
        O.update_order(db, order_id, board_name=board.name)
    save_board(db, order_id, board)
    O._log(db, order_id, f"Phân tích bảng mạch {board.width:.1f}x{board.height:.1f} mm, "
                         f"{len(board.components)} linh kiện, {len(board.holes)} lỗ")
    return board, components_to_confirm(board)


def components_to_confirm(board: BoardData, min_conf: float = 0.5) -> list[Component]:
    return [c for c in board.components
            if c.dims_source == "unknown" or not c.has_dims() or (c.dims_confidence or 0) < min_conf]


def apply_photo_heights(db: Database, order_id: int, heights: dict[str, float],
                        learn: bool = True) -> list[str]:
    """Ghi chiều cao đo trên ảnh vào bảng mạch của đơn (và học vào thư viện linh kiện).
    Trả danh sách ref đã cập nhật."""
    board = load_board(db, order_id)
    if board is None:
        raise ValueError("Đơn hàng chưa có dữ liệu bảng mạch")
    lib = None
    if learn:
        from .library.components import ComponentLibrary
        lib = ComponentLibrary(db)
    done = []
    for c in board.components:
        h = heights.get(c.ref)
        if h is None or not (0 < h < 200):
            continue
        c.height = round(float(h), 2)
        c.dims_source = "photo"
        c.dims_confidence = 0.9
        done.append(c.ref)
        if lib is not None and c.has_dims() and not c.ref.startswith("?"):
            try:
                lib.learn_component(c)
            except Exception:  # noqa: BLE001
                pass
    if done:
        save_board(db, order_id, board)
        O._log(db, order_id, "Đo chiều cao trên ảnh: " + ", ".join(f"{r}" for r in done[:20]))
    return done


def save_board(db: Database, order_id: int, board: BoardData) -> None:
    import json
    db.update("orders", order_id, board_json=json.dumps(board.to_dict(), ensure_ascii=False))


def load_board(db: Database, order_id: int) -> Optional[BoardData]:
    import json
    r = db.q1("SELECT board_json FROM orders WHERE id=?", (order_id,))
    if not r or not r["board_json"]:
        return None
    return BoardData.from_dict(json.loads(r["board_json"]))


def set_component_dims(db: Database, order_id: int, package: str, length: float, width: float,
                       height: float, is_tht: bool = False, part_number: str = "", sure: bool = True,
                       lib_dims: Optional[tuple[float, float, float]] = None) -> int:
    """Người dùng xác nhận kích thước 1 loại package -> học vào thư viện + cập nhật mọi linh kiện cùng
    package trên bảng mạch của đơn. Trả số linh kiện được cập nhật.

    sure=False ("chưa chắc"): thư viện nhớ giá trị làm gợi ý nhưng lần sau VẪN hỏi lại (tô vàng),
    và khi thiết kế hốc tránh được khoét sâu thêm `comp_unsure_extra_z` cho an toàn.
    lib_dims: (L, W, H) ghi vào thư viện nếu khác giá trị trên bảng mạch (VD bao lớn nhất khi nhiều
    tên package như R_0805/C_0805 dùng chung một mục thư viện)."""
    board = load_board(db, order_id)
    n = apply_component_dims(db, board, package, length, width, height, is_tht, part_number, sure, lib_dims)
    if board is not None:
        save_board(db, order_id, board)
    return n


def apply_component_dims(db: Database, board: Optional[BoardData], package: str, length: float, width: float,
                         height: float, is_tht: bool = False, part_number: str = "", sure: bool = True,
                         lib_dims: Optional[tuple[float, float, float]] = None) -> int:
    """Học kích thước package vào thư viện + cập nhật linh kiện cùng package trên `board` (trong bộ nhớ,
    không cần đơn hàng — dùng chung cho phần mềm thiết kế pallet hàn sóng riêng)."""
    from .library.components import CONF_TENTATIVE, ComponentLibrary
    lib = ComponentLibrary(db)
    src = "manual" if sure else "tentative"
    lL, lW, lH = lib_dims or (length, width, height)
    lib.learn(package, lL, lW, lH, is_tht=is_tht, part_number=part_number or None, source=src)
    if board is None:
        return 0
    n = 0
    for c in board.components:
        if c.package == package:
            c.length, c.width, c.height, c.is_tht = float(length), float(width), float(height), bool(is_tht)
            c.dims_source, c.dims_confidence = src, (1.0 if sure else CONF_TENTATIVE)
            n += 1
    return n


# ------------------------------------------------------------------ thiết kế sơ bộ
def make_preliminary_design(db: Database, order_id: int, params: Optional[dict] = None,
                            advance_status: bool = False) -> tuple[int, JigDesign, Path, Path]:
    """Sinh thiết kế + bản vẽ sơ bộ. Trả (design_id, design, pdf, png)."""
    _require(db, "order.design")
    from .design.generator import generate_design
    from .design.drawing import render_preview

    o = O.get_order(db, order_id)
    board = load_board(db, order_id)
    if board is None:
        raise ValueError("Đơn hàng chưa có dữ liệu bảng mạch (Gerber). Hãy nạp file trước.")
    # tham số: mặc định loại jig < mặc định của khách hàng < tham số nhập cho đơn này
    merged = {**O.customer_design_params(db, o.get("customer_id")), **(params or {})}
    design = generate_design(board, o["jig_type"], o["code"], quantity=int(o["quantity"]), db=db,
                             params=merged or None)
    r = db.q1("SELECT COALESCE(MAX(version),0) v FROM designs WHERE order_id=?", (order_id,))
    ver = int(r["v"]) + 1
    ddir = O.order_dir(db, order_id) / "design"
    ddir.mkdir(parents=True, exist_ok=True)
    pdf = ddir / f"{o['code']}_SoBo_v{ver}.pdf"
    png = ddir / f"{o['code']}_SoBo_v{ver}.png"
    render_preview(design, board, pdf, png, db=db)
    did = O.save_design(db, order_id, design, pdf, png, advance_status=advance_status)
    return did, design, pdf, png


# ------------------------------------------------------------------ ước tính
def _cam_estimate(db: Database, design: JigDesign, sets: int) -> tuple[list[dict], list[str]]:
    """Chạy CAM thật (không ghi file) để có thời gian gia công từng mặt gá."""
    from .cam.fanuc import generate_programs
    machining: list[dict] = []
    warns: list[str] = []
    for p in design.parts:
        if p.make != "cnc":
            continue
        try:
            progs = generate_programs(p, db, program_no_start=9000)
        except Exception as e:  # noqa: BLE001
            warns.append(f"Không lập trình được {p.part_no}: {e}")
            continue
        n = int(p.qty) * sets
        for pg in progs:
            machining.append({
                "title": f"{p.part_no} {p.name} - {'MẶT TRÊN' if pg.side == 'top' else 'MẶT DƯỚI'}",
                "minutes": pg.setup_minutes + pg.cut_minutes * n,
                "setup_minutes": pg.setup_minutes, "cut_minutes": pg.cut_minutes, "qty": n,
                "material": f"{p.material} {p.thickness:g}mm", "stock_x": p.stock_x, "stock_y": p.stock_y,
                "side": pg.side, "part": p.part_no,
            })
            warns += [f"{p.part_no}: {w}" for w in pg.warnings]
    return machining, warns


def estimate_order(db: Database, order_id: int, design: Optional[JigDesign] = None) -> dict:
    """Ước tính thời gian gia công, chi phí, giá đề xuất và NGÀY CÓ THỂ GIAO (so với tiến độ hiện tại)."""
    from .planning.scheduler import estimate_delivery
    from .purchasing.service import estimate_material_cost, purchase_lead_days

    o = O.get_order(db, order_id)
    if design is None:
        ld = O.latest_design(db, order_id)
        if not ld:
            raise ValueError("Chưa có thiết kế sơ bộ")
        design = ld[1]
    sets = int(o["quantity"])
    machining, warns = _cam_estimate(db, design, sets)
    asm_min = float(design.assembly_minutes or 0) * sets
    lead = purchase_lead_days(db, design, sets)
    est = estimate_delivery(db, machining, asm_min, lead)

    from .costdata import assumed_items
    from .planning.actuals import time_factor
    f_mach, f_asm = time_factor(db, "machining"), time_factor(db, "assembly")
    assumptions = assumed_items(db, {p.material for p in design.parts})
    raw_mach_min = sum(m["minutes"] for m in machining)
    mach_min = raw_mach_min * f_mach          # đã hiệu chỉnh theo giờ máy thực tế
    rate = db.q1("SELECT AVG(hourly_cost) r FROM machines WHERE kind='cnc_mill' AND active=1")["r"] or 150000
    labor = float(db.get_setting("labor_cost_per_hour", "60000"))
    material_cost = estimate_material_cost(db, design, sets)
    machining_cost = mach_min / 60 * float(rate)
    assembly_cost = asm_min * f_asm / 60 * labor
    design_cost = 2 * labor  # 2 giờ kỹ sư kiểm tra/hoàn thiện bản vẽ
    o_row = O.get_order(db, order_id)
    urgent = bool(o_row.get("urgent_delivery"))
    km = order_delivery_km(db, order_id)
    ship_cost = shipping_cost(db, km, urgent)
    total_cost = material_cost + machining_cost + assembly_cost + design_cost + ship_cost
    margin = float(db.get_setting("default_margin", "0.35"))
    unit_price = price_from_margin(total_cost, margin, sets)

    req = o.get("requested_date")
    dd: date = est["delivery_date"]
    meets = None
    if req:
        try:
            meets = dd <= datetime.strptime(str(req)[:10], "%Y-%m-%d").date()
        except ValueError:
            meets = None
    db.update("orders", order_id, est_cost=round(total_cost))
    result = {
        "sets": sets,
        "machining": machining,
        "machining_minutes": round(mach_min, 1),
        "machining_minutes_raw": round(raw_mach_min, 1),
        "time_factor_machining": f_mach,
        "time_factor_assembly": f_asm,
        "assumptions": assumptions,
        "assembly_minutes": round(asm_min, 1),
        "purchase_lead_days": lead,
        "material_cost": round(material_cost),
        "machining_cost": round(machining_cost),
        "assembly_cost": round(assembly_cost),
        "design_cost": round(design_cost),
        "shipping_cost": round(ship_cost),
        "delivery_km": km,
        "urgent_delivery": urgent,
        "total_cost": round(total_cost),
        "suggested_unit_price": unit_price,
        "delivery_date": dd,
        "machining_end": est["machining_end"],
        "materials_ready": est["materials_ready"],
        "assembly_end": est["assembly_end"],
        "queue_minutes_before": est["queue_minutes_before"],
        "backlog_minutes": est["backlog_minutes"],
        "work_days": est["work_days"],
        "requested_date": req,
        "meets_requested": meets,
        "details": est["details"],
        "warnings": warns + list(est.get("warnings", []))
        + [f"Số giả định — {a}" for a in assumptions],
    }
    O._log(db, order_id, f"Ước tính: gia công {mach_min / 60:.1f} giờ, có thể giao {dd:%d/%m/%Y}")
    return result


# ------------------------------------------------------------------ giao hàng & giá/lãi
def shipping_cost(db: Database, km: float, urgent: bool = False) -> float:
    """Phí giao hàng 1 chuyến: giá mở cửa cho N km đầu + đơn giá × km vượt, làm tròn lên 1.000 đ."""
    km = max(0.0, float(km or 0))
    if km <= 0:
        return 0.0
    k = "ship_express" if urgent else "ship_normal"
    base = float(db.get_setting(f"{k}_base", "0") or 0)
    base_km = float(db.get_setting(f"{k}_base_km", "0") or 0)
    per_km = float(db.get_setting(f"{k}_per_km", "0") or 0)
    return float(math.ceil((base + max(0.0, km - base_km) * per_km) / 1000) * 1000)


def order_delivery_km(db: Database, order_id: int) -> float:
    """Km giao của đơn: lấy theo đơn nếu đã nhập, không thì theo khách hàng."""
    r = db.q1("SELECT o.delivery_km, c.distance_km FROM orders o LEFT JOIN customers c ON c.id=o.customer_id "
              "WHERE o.id=?", (order_id,))
    if not r:
        return 0.0
    v = r["delivery_km"] if r["delivery_km"] is not None else r["distance_km"]
    return float(v or 0)


def set_delivery(db: Database, order_id: int, km: float, urgent: bool, save_to_customer: bool = True) -> None:
    """Lưu km + mức gấp cho đơn; đồng thời nhớ km cho khách hàng (lần sau tự điền)."""
    db.update("orders", order_id, delivery_km=float(km), urgent_delivery=int(bool(urgent)))
    if save_to_customer:
        r = db.q1("SELECT customer_id FROM orders WHERE id=?", (order_id,))
        if r and r["customer_id"]:
            db.update("customers", r["customer_id"], distance_km=float(km))


def price_from_margin(total_cost: float, margin: float, sets: int, round_to: int = 10000) -> float:
    """Đơn giá/bộ từ giá vốn cả đơn và lãi (% trên giá bán, 0..<1), làm tròn lên `round_to`."""
    raw = float(total_cost) / max(1e-6, 1 - float(margin)) / max(1, int(sets))
    return float(math.ceil(raw / round_to) * round_to) if round_to else raw


def margin_from_price(total_cost: float, unit_price: float, sets: int) -> float:
    """Lãi (% trên giá bán, dạng 0..1) khi bán `unit_price`/bộ. Âm = lỗ."""
    revenue = float(unit_price) * max(1, int(sets))
    return (revenue - float(total_cost)) / revenue if revenue > 0 else 0.0


def make_quotation_pdf(db: Database, order_id: int, estimate: dict, unit_price: Optional[float] = None,
                       valid_days: int = 15) -> Path:
    _require(db, "order.quote")
    from .documents.pdf import quotation_pdf
    from .models import JIG_TYPES
    o = O.get_order(db, order_id)
    price = float(unit_price if unit_price is not None else (o.get("unit_price") or estimate["suggested_unit_price"]))
    if not o.get("unit_price"):
        O.update_order(db, order_id, unit_price=price)
    name = JIG_TYPES.get(o["jig_type"], o["jig_type"]) + (f" cho bảng mạch {o['board_name']}" if o.get("board_name") else "")
    quote = {
        "items": [{"name": name, "qty": int(o["quantity"]), "unit": "bộ", "unit_price": price, "note": ""}],
        "delivery_date": estimate["delivery_date"],
        "lead_days": estimate.get("work_days"),
        "valid_days": valid_days,
    }
    path = O.order_dir(db, order_id) / "quote" / f"BG-{o['code']}.pdf"
    path.parent.mkdir(parents=True, exist_ok=True)
    return quotation_pdf(db, order_id, path, quote)


# ------------------------------------------------------------------ chốt đơn / duyệt / phát lệnh
def confirm_order(db: Database, order_id: int, unit_price: Optional[float] = None,
                  promised_date: Any = None) -> None:
    """Khách đã đặt hàng -> chờ duyệt bản vẽ sơ bộ."""
    _require(db, "order.quote")
    vals: dict[str, Any] = {"confirmed_at": now_str()}
    if unit_price is not None:
        vals["unit_price"] = float(unit_price)
    if promised_date:
        vals["promised_date"] = str(promised_date)[:10]
    db.update("orders", order_id, **vals)
    if not O.latest_design(db, order_id):
        make_preliminary_design(db, order_id)
    O.set_status(db, order_id, "design_review", "khách đã đặt hàng")


def drawing_info(db: Database, o: dict, design: JigDesign) -> dict:
    """Thông tin khung tên bản vẽ DXF."""
    from .design.drawing import dxf_info
    return dxf_info(db, design, o)


def approve_and_release(db: Database, order_id: int, comment: str = "") -> dict:
    """Duyệt bản vẽ -> bóc tách chi tiết, xuất DXF + chương trình CNC, lập kế hoạch vật tư,
    tạo đơn mua hàng, tạo công việc và lập lịch máy."""
    _require(db, "order.design")
    from .cam.fanuc import generate_programs, render_backplot, write_programs
    from .design.drawing import export_part_dxf
    from .planning.scheduler import create_jobs_for_order, order_progress, reschedule
    from .purchasing.service import auto_create_pos, plan_materials_for_order

    ld = O.latest_design(db, order_id)
    if not ld:
        raise ValueError("Chưa có bản vẽ để duyệt")
    drow, design = ld
    o = O.get_order(db, order_id)
    sets = int(o["quantity"])
    design.params["quantity"] = sets
    O.approve_design(db, order_id, comment)

    odir = O.order_dir(db, order_id)
    dxf_dir, nc_dir = odir / "dxf", odir / "cnc"
    dxf_dir.mkdir(parents=True, exist_ok=True)
    nc_dir.mkdir(parents=True, exist_ok=True)

    # Xóa bóc tách cũ (nếu duyệt lại)
    db.x("DELETE FROM production_jobs WHERE order_id=? AND status IN ('pending','blocked')", (order_id,))
    db.x("DELETE FROM jig_parts WHERE order_id=? AND id NOT IN "
         "(SELECT jig_part_id FROM production_jobs WHERE jig_part_id IS NOT NULL)", (order_id,))

    n_parts = n_progs = 0
    warns: list[str] = []
    dinfo = drawing_info(db, o, design)
    for p in design.parts:
        dxf = None
        if p.make == "cnc":
            try:
                dxf = str(export_part_dxf(p, dxf_dir / f"{p.part_no}.dxf", design, dinfo, db))
            except Exception as e:  # noqa: BLE001
                warns.append(f"Lỗi xuất DXF {p.part_no}: {e}")
        pid = db.insert("jig_parts", order_id=order_id, design_id=drow["id"], part_no=p.part_no, name=p.name,
                        material=p.material, thickness=p.thickness, stock_x=p.stock_x, stock_y=p.stock_y,
                        qty=int(p.qty) * sets, make=p.make, dxf_path=dxf)
        n_parts += 1
        if p.make != "cnc":
            continue
        progs = generate_programs(p, db)
        paths = write_programs(progs, nc_dir)
        for pg, path in zip(progs, paths):
            try:
                render_backplot(pg.gcode, path.with_suffix(".png"), p.stock_x, p.stock_y,
                                title=f"O{pg.program_no} {p.part_no} {pg.side.upper()}")
            except Exception:  # noqa: BLE001
                pass
            db.insert("cam_programs", jig_part_id=pid, side=pg.side, program_no=pg.program_no, path=str(path),
                      tools="\n".join(pg.tools), cut_minutes=pg.cut_minutes, setup_minutes=pg.setup_minutes,
                      warnings="\n".join(pg.warnings))
            warns += [f"{p.part_no} O{pg.program_no}: {w}" for w in pg.warnings]
            n_progs += 1

    step_dir = None
    from .design import step3d
    if step3d.available():          # phần 3D tạm gác: bản đóng gói không kèm OpenCascade -> bỏ qua im lặng
        try:
            res3d = export_step(db, order_id, design)
            step_dir = odir / "step"
            warns += res3d.collisions
        except Exception as e:  # noqa: BLE001
            warns.append(f"Chưa xuất được STEP 3D: {e}")

    plan_materials_for_order(db, order_id, design)
    po_ids = auto_create_pos(db)
    create_jobs_for_order(db, order_id)
    sched = reschedule(db)
    prog = order_progress(db, order_id)
    if not o.get("promised_date") and prog.get("est_delivery"):
        db.update("orders", order_id, promised_date=str(prog["est_delivery"]))
    O._log(db, order_id, f"Phát lệnh sản xuất: {n_parts} chi tiết, {n_progs} chương trình CNC, {len(po_ids)} PO mới")
    return {"parts": n_parts, "programs": n_progs, "po_ids": po_ids, "schedule": sched,
            "progress": prog, "warnings": warns, "dxf_dir": dxf_dir, "nc_dir": nc_dir, "step_dir": step_dir}


def export_step(db: Database, order_id: int, design: Optional[JigDesign] = None):
    """Xuất STEP 3D từng chi tiết + bản lắp ráp (kèm kiểm tra va chạm) vào <thư mục đơn>/step."""
    from .design.step3d import export_design_step
    if design is None:
        ld = O.latest_design(db, order_id)
        if not ld:
            raise ValueError("Chưa có thiết kế")
        design = ld[1]
    board = load_board(db, order_id)
    return export_design_step(design, board, O.order_dir(db, order_id) / "step")


def deliver(db: Database, order_id: int, qty: Optional[int] = None, receiver: str = "", note: str = "") -> tuple[int, Path]:
    """Giao hàng + in phiếu giao hàng PDF. Trả (delivery_id, pdf_path)."""
    _require(db, "order.deliver")
    o = O.get_order(db, order_id)
    done = db.q1("SELECT COALESCE(SUM(qty),0) s FROM deliveries WHERE order_id=?", (order_id,))["s"]
    q = int(qty) if qty else max(1, int(o["quantity"]) - int(done))
    did = O.record_delivery(db, order_id, q, receiver=receiver, note=note)
    return did, Path(db.q1("SELECT pdf_path FROM deliveries WHERE id=?", (did,))["pdf_path"])
