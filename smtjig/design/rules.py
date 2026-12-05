"""Bộ tham số thiết kế mặc định theo từng loại jig.

Nguồn gốc giá trị: kinh nghiệm phổ biến trong các xưởng làm jig SMT (pallet hàn sóng,
carrier reflow, đồ gá router...) và khuyến nghị chung của nhà cung cấp vật liệu composite.
Đây KHÔNG phải tiêu chuẩn bắt buộc — người dùng chỉnh qua tham số `params` khi gọi
`generate_design(...)` (khóa trùng tên sẽ ghi đè giá trị mặc định).

Đơn vị: mm (chiều dài), độ (góc), phút (thời gian).
"""
from __future__ import annotations

import copy
import math
import unicodedata

# ---------------------------------------------------------------- dùng chung mọi loại jig
COMMON_RULES: dict = {
    # --- phôi & biên chi tiết
    "stock_allowance": 5.0,        # lề phôi thô mỗi cạnh (kẹp phôi + phay biên); phôi = biên chi tiết + 2*lề
    "outer_corner_radius": 4.0,    # bo góc ngoài chi tiết (R3–R5)
    "margin_x": 20.0,              # lề từ khung bao bảng mạch tới mép chi tiết theo X
    "margin_y": 20.0,              # ... theo Y
    # --- dao
    "min_tool_d": 1.0,             # dao nhỏ nhất xưởng có (D1) → bo góc trong tối thiểu R0.5
    "pocket_tool_d": 3.0,          # dao phay hốc tiêu chuẩn → bo góc trong hốc R1.5 (khoét giảm ứng suất góc)
    # --- khe hở
    "board_clearance": 0.15,       # khe hở hốc ôm bảng mạch mỗi cạnh (0.15–0.2)
    "seat_extra": 0.1,             # hốc bảng mạch sâu = dày PCB + seat_extra
    "seat_depth": None,            # None = tự tính; số = ép chiều sâu hốc bảng mạch
    "use_seat_pocket": True,       # có hốc ôm bảng mạch hay không
    "comp_clearance_xy": 0.75,     # khe hở quanh thân linh kiện theo XY (0.5–1)
    "comp_clearance_z": 0.5,       # khe hở theo chiều cao linh kiện
    "engrave": True,               # khắc mã chi tiết lên jig
    "engrave_height": 5.0,         # chiều cao chữ khắc (mm) — không nhỏ hơn 4.5
    "engrave_depth": 0.3,          # sâu khắc (mm)
    "steel_cover": False,          # jig SMT có tấm thép đè? False = chỉ tấm chính, không chi tiết phụ
    "comp_unsure_extra_z": 1.0,    # cộng thêm chiều cao cho linh kiện có kích thước ước lượng/chưa chắc
    "default_comp_height": 3.0,    # chiều cao giả định khi linh kiện thiếu kích thước
    "default_comp_size": 3.0,      # dài/rộng giả định khi thiếu kích thước
    # --- vách & đáy
    "min_wall": 1.0,               # vách < giá trị này giữa 2 hốc → gộp hốc
    "min_edge_wall": 3.0,          # khoảng cách tối thiểu từ hốc/cửa sổ tới mép ngoài chi tiết
    "min_floor": 1.5,              # chiều dày đáy tối thiểu còn lại; không đủ → khoét thủng + cảnh báo
    "allow_through_pocket": True,
    # --- lỗ trên bảng mạch
    "via_max_d": 0.6,              # lỗ mạ ≤ giá trị này coi là via (bỏ qua)
    "tooling_hole_max_d": 3.0,     # lỗ không mạ ≤ giá trị này ưu tiên làm lỗ định vị
    # --- chốt định vị (SUS304)
    "pin_clearance": 0.05,         # đường kính đầu chốt = lỗ PCB − pin_clearance
    "pin_protrusion": 2.5,         # chốt nhô khỏi mặt trên PCB
    "pin_shank_std": [3.0, 4.0, 5.0, 6.0, 8.0],   # thân chốt ép vào lỗ H7 (có mũi doa D3, D4)
    "pin_length_std": [6, 8, 10, 12, 15, 16, 20, 25, 30, 35, 40],
    "pin_max_embed": 8.0,          # chiều dài thân chốt ép vào jig tối đa
    "pins_make": None,             # None = theo cài đặt DB 'pins_make' (purchase / lathe)
    # --- linh kiện THT
    "tht_leads_present": False,    # chân THT đã hàn nhô dưới bảng → cần hốc tránh chân
    "tht_lead_protrusion": 2.0,    # chiều dài chân THT nhô dưới bảng mạch
    "tht_lead_margin": 1.0,        # khe hở quanh chân THT khi làm hốc tránh chân
    # --- hốc móc tay lấy bảng mạch
    "finger_notch": True,
    "finger_notch_d": 16.0,
    "finger_notch_extra_depth": 2.0,
    # --- chốt/bạc dẫn hướng cho tấm ép trên
    "guide_post_d": 6.0,
    "bushing_od": 10.0,
    "guide_engagement": 5.0,
    # --- ước tính lắp ráp (phút cho 1 bộ jig)
    "assembly_minutes_rules": {
        "base": 10.0,             # chuẩn bị, vệ sinh
        "per_cnc_part": 5.0,      # mài bavia, làm sạch mỗi chi tiết CNC
        "per_lathe_part": 3.0,
        "pin": 3.0, "bushing": 3.0, "screw": 1.0, "spring": 2.0, "clamp": 4.0,
        "magnet": 4.0, "handle": 4.0, "other": 2.0,
        "qc": 10.0,               # kiểm tra lắp thử với bảng mạch mẫu
    },
}

# ---------------------------------------------------------------- theo loại jig
TYPE_RULES: dict[str, dict] = {
    # Carrier SMT: khay đỡ PCB chạy suốt dây chuyền (in kem → gắn chip → reflow).
    # Mặc định nhôm; khách riêng (VD Durostone, mã khắc, kích thước) đặt trong tham số khách hàng.
    "smt_carrier": {
        "material": "Nhôm 6061", "thickness": 5.0,
        "jig_w": None, "jig_h": None,  # kích thước jig khách yêu cầu (X theo chiều chạy); None = tự tính
        "jig_size_step": 5.0,          # tự tính: làm tròn lên bội số này
        "margin_x": 25.0, "margin_y": 25.0,
        "min_margin": 25.0,            # lề tối thiểu từ mép PCB tới mép jig mỗi phía (cảnh báo nếu nhỏ hơn)
        "board_rotation": "auto",      # auto / 0 / 90 / -90 / 180 (độ, ngược chiều kim đồng hồ)
        "outer_corner_radius": 3.0,
        "board_clearance": 0.2,        # hốc hạ bảng mạch rộng hơn PCB 0.2/cạnh
        "seat_extra": -0.1,            # sâu hốc hạ PCB = dày PCB − 0.1 (PCB nhô 0.1)
        "seat_tolerance": "±0.05",
        "seat_slot_fill": 3.0,         # rãnh/khe trên viền PCB hẹp hơn giá trị này → hốc phay phẳng qua
        "pocket_tool_d": 2.0,          # khoét giảm ứng suất góc hốc hạ PCB R1
        # ray mặt sau (bậc hạ ở mặt dưới 4 cạnh để ăn vào ray băng tải)
        "rail_sides": "all",           # all / x (2 cạnh song song trục X) / y / none
        "rail_width": 10.0,
        "rail_thickness": 2.0,         # chiều dày còn lại của ray → sâu bậc = dày jig − rail_thickness
        "rail_overrun": 1.0,           # dao chạy lố ra ngoài biên jig
        # khoét thủng dưới bảng mạch
        "open_through": True,          # ưu tiên mở thủng hết vùng giữa
        "through_ledge": 2.5,          # gờ đỡ mép PCB giữ lại quanh viền
        "rib_width": 2.5,              # gân đỡ PCB
        "rib_pitch_x": 70.0,           # khoảng cách gân tối đa
        "rib_pitch_y": 35.0,
        "rib_search": 8.0,             # dịch gân ±mm để tránh linh kiện mặt dưới
        "rib_avoid_comps": True,       # False = gân theo lưới đều, không khoét tránh linh kiện (pad phẳng)
        "bottom_comp_clearance": 1.0,  # khe hở quanh linh kiện mặt dưới khi khoét tránh gân/gờ
        "window_corner_r": 2.0,        # bo góc cửa sổ thủng (dao D4)
        # hốc móc tay (chữ nhật) giữa 2 cạnh dài PCB
        "finger_notch": True,
        "finger_rect_len": 48.0,
        "finger_in": 4.5,              # ăn vào trong PCB
        "finger_out": 12.5,            # ra ngoài mép PCB (tự rút ngắn để cách ray ≥ 3mm)
        "finger_min_out": 10.0,        # tối thiểu để thò ngón tay móc PCB; nhỏ hơn → cảnh báo
        "finger_floor": 1.5,           # đáy còn lại → sâu = dày jig − finger_floor
        "finger_corner_r": 3.0,
        "handles": False,
        "handle_slot": [30.0, 10.0],
        # khắc chữ mặt trên
        "engrave": True,
        "jig_name": "",                # tên jig khách yêu cầu; rỗng = "<tên bảng mạch> SMT Carrier"
        "engrave_code": "",            # mã khắc của khách, VD "IM19855"
        "engrave_h": 5.0,
        "engrave_arrow": True,         # mũi tên chiều chạy băng tải
        "flow_dir": "+x",              # +x / -x
        "locating_pins": False,
        "drawing_note": "",            # ghi chú đỏ trên bản vẽ, VD "làm trước 1 pcs gửi khách làm mẫu"
    },
    "wave_pallet": {
        "material": "Durostone", "thickness": 8.0,
        "margin_x": 25.0,              # đầu/đuôi pallet theo chiều chạy: đủ chỗ tay cầm
        "margin_y": 20.0,              # 2 cạnh kẹp ray
        "conveyor_dir": "x",           # chiều chạy băng tải: 'x' → ray kẹp 2 cạnh song song trục X
        "rail_keepout": 6.0,           # vùng kẹp ray ≥5mm: không khoét
        "min_floor": 1.5,
        "window_margin": 2.0,          # cửa sổ hàn rộng ra quanh chân THT (≥1.5–2)
        "window_merge": 3.0,           # gộp các cửa sổ cách nhau < giá trị này
        "window_tool_d": 3.0,
        "window_ledge": 1.5,           # gờ đỡ mép bảng mạch không được khoét
        "window_smd_wall": 1.5,        # vách tối thiểu giữa cửa sổ hàn và hốc che SMD
        "window_chamfer": 2.5,         # vát 45° mặt dưới cửa sổ (giảm bóng thiếc)
        "chamfer_angle": 45.0,
        "smd_tht_warn_dist": 3.0,      # SMD mặt dưới cách chân THT < 3mm → cảnh báo
        "holddown": "clip",
        "clip_count": 4,
        "clip_offset": 6.0,            # tâm lỗ bắt kẹp cách mép bảng mạch
        "handles": True,
        "handle_slot": [30.0, 10.0],
    },
    "reflow_carrier": {
        "material": "Durostone", "thickness": 5.0,
        "margin_x": 15.0, "margin_y": 15.0,
        "conveyor_dir": "x",
        "rail_keepout": 5.0,
        "min_floor": 1.5,
        "heat_holes": True,
        "heat_hole_d": 5.5,
        "heat_hole_pitch": 10.0,
        "heat_hole_wall": 2.0,
        "holddown": "magnet",          # magnet / clip
        "magnet_count": 4,
        "magnet_d": 6.0, "magnet_h": 2.0,
        "clip_count": 4, "clip_offset": 6.0,
    },
    "print_support": {
        "material": "Nhôm 6061", "thickness": None,    # None = tự tính
        "alt_material": "POM",
        "base_thickness": 5.0,         # đế dưới đáy hốc sâu nhất
        "thickness_std": [6, 8, 10, 12, 15, 20, 25, 30, 35, 40, 50],
        "support_height": None,        # nếu máy in yêu cầu chiều cao đỡ cố định
        "margin_x": 0.0,
        "support_inset_y": 3.0,        # chừa mép bảng cho ray/kẹp của máy in
        "outer_corner_radius": 2.0,
        "use_seat_pocket": False,
        "finger_notch": False,
        "comp_clearance_xy": 1.0,
        "min_edge_wall": 0.0,          # hốc được phép hở ra mép (hốc hở cạnh)
        "min_floor": 3.0,
        "pin_protrusion_under_top": 0.3,   # đầu chốt thấp hơn mặt trên PCB (không chạm stencil)
        "vacuum_holes": False,
        "vacuum_hole_d": 2.0,
        "vacuum_pitch": 15.0,
    },
    "router_fixture": {
        "material": "POM", "thickness": 10.0,
        "margin_x": 35.0, "margin_y": 20.0,
        "use_seat_pocket": False,      # đế phẳng (đỡ cả panel); định vị bằng chốt
        "finger_notch": False,
        "tht_leads_present": True,
        "router_tool_d": 2.0,
        "slot_extra": 1.0,             # rãnh = dao router + 1
        "slot_depth": 4.0,             # 3–5
        "top_plate": True,
        "top_plate_material": "Bakelite", "top_plate_thickness": 8.0,
        "top_plate_margin_x": 15.0,
        "top_window_clearance": 1.0,
        "top_window_merge": 3.0,
        "route_access_extra": 3.0,     # cửa sổ chạy dao trên tấm ép = dao + 3
        "bridge_w": 8.0,               # cầu nối giữ phần giữa tấm ép (ở 4 góc)
        "toggle_clamps": 2,
    },
    "assembly_jig": {
        "material": "POM", "thickness": 15.0,
        "alt_material": "Bakelite",
        "margin_x": 20.0, "margin_y": 20.0,
        "seat_depth": 1.0,             # PCB nhô 0.6mm khỏi mặt jig để dễ lấy
        "tht_leads_present": True,
        "screw_clearance_add": 1.0,
        "nut_cbore_extra_h": 0.6,
        "top_plate": False,
        "top_plate_material": "POM", "top_plate_thickness": 10.0,
        "top_plate_margin_x": 0.0,
        "top_window_clearance": 1.0,
        "top_window_merge": 3.0,
        "driver_hole_d": 8.0,          # lỗ cho tua vít xuyên tấm ép
        "rubber_feet": 4,
    },
}

# Kích thước đai ốc / đầu vít theo đường kính lỗ bắt vít trên PCB: (cỡ ren, Ø khoét bậc, cao đai ốc)
NUT_TABLE = [
    (2.4, "M2", 5.0, 1.6),
    (2.9, "M2.5", 6.0, 2.0),
    (3.7, "M3", 7.0, 2.4),
    (4.7, "M4", 8.5, 3.2),
    (99., "M5", 10.0, 4.0),
]


def get_rules(jig_type: str, params: dict | None = None) -> dict:
    """Gộp COMMON_RULES + TYPE_RULES[jig_type] + params (params ưu tiên cao nhất)."""
    if jig_type not in TYPE_RULES:
        raise ValueError(f"Loại jig không hợp lệ: {jig_type}")
    r = copy.deepcopy(COMMON_RULES)
    r.update(copy.deepcopy(TYPE_RULES[jig_type]))
    if params:
        for k, v in params.items():
            if isinstance(v, dict) and isinstance(r.get(k), dict):
                r[k] = {**r[k], **v}
            else:
                r[k] = v
    return r


def material_code(material: str) -> str:
    """'Nhôm 6061' → 'NHOM6061' (dùng trong mã vật tư PL-<VẬT LIỆU>-<dày>)."""
    s = unicodedata.normalize("NFD", material.replace("Đ", "D").replace("đ", "d"))
    s = "".join(ch for ch in s if unicodedata.category(ch) != "Mn")
    return "".join(ch for ch in s.upper() if ch.isalnum())


def round_up_std(value: float, std: list) -> float:
    for s in std:
        if s >= value - 1e-9:
            return float(s)
    return float(math.ceil(value))


def fmt(v: float) -> str:
    """Số gọn: 8.0 → '8', 1.95 → '1.95'."""
    return f"{round(v, 2):g}"
