"""Cơ sở dữ liệu SQLite + cấu hình thư mục dữ liệu.

Dùng sqlite3 thuần để dễ chuyển sang máy chủ sau này. Mọi module truy cập DB qua
`get_db()` (trả về đối tượng Database) hoặc truyền `Database` vào hàm.
"""
from __future__ import annotations

import os
import sqlite3
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Optional


def default_data_dir() -> Path:
    env = os.environ.get("SMTJIG_DATA")
    if env:
        return Path(env)
    from . import localconfig      # thư mục dữ liệu chọn riêng cho máy này (vd thư mục mạng)
    cfg = localconfig.get("data_dir", "")
    if cfg:
        return Path(cfg)
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", Path.home()))
        return base / "SMTJigManager"
    return Path.home() / ".smtjig"


SCHEMA = r"""
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS customers (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    address TEXT DEFAULT '',
    phone TEXT DEFAULT '',
    contact TEXT DEFAULT '',
    tax_code TEXT DEFAULT '',
    email TEXT DEFAULT '',
    design_params TEXT DEFAULT ''       -- JSON tham số thiết kế mặc định riêng cho khách
);

CREATE TABLE IF NOT EXISTS orders (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    customer_id INTEGER REFERENCES customers(id),
    jig_type TEXT NOT NULL,
    quantity INTEGER NOT NULL DEFAULT 1,
    board_name TEXT DEFAULT '',
    unit_price REAL DEFAULT 0,          -- giá bán 1 bộ (VND)
    est_cost REAL DEFAULT 0,            -- giá vốn ước tính cho cả đơn
    status TEXT NOT NULL DEFAULT 'quoting',
    created_at TEXT NOT NULL,
    requested_date TEXT,                -- ngày khách yêu cầu
    promised_date TEXT,                 -- ngày hứa giao (phần mềm ước tính / người duyệt)
    confirmed_at TEXT,                  -- ngày khách chốt đơn
    design_approved_at TEXT,
    delivered_at TEXT,
    board_json TEXT,                    -- BoardData đã phân tích (json)
    notes TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS order_files (
    id INTEGER PRIMARY KEY,
    order_id INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    path TEXT NOT NULL,
    original_name TEXT,
    added_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS order_history (
    id INTEGER PRIMARY KEY,
    order_id INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
    at TEXT NOT NULL,
    event TEXT NOT NULL
);

-- Thư viện linh kiện tự học
CREATE TABLE IF NOT EXISTS component_lib (
    id INTEGER PRIMARY KEY,
    package_key TEXT NOT NULL UNIQUE,   -- tên footprint/package đã chuẩn hóa
    description TEXT DEFAULT '',
    length REAL, width REAL, height REAL,
    is_tht INTEGER DEFAULT 0,
    source TEXT DEFAULT 'estimated',    -- manual / learned / estimated / builtin
    times_seen INTEGER DEFAULT 0,
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS component_alias (
    alias TEXT PRIMARY KEY,             -- tên gốc trong file PnP/BOM (chuẩn hóa)
    package_key TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS component_partno (
    part_number TEXT PRIMARY KEY,       -- mã linh kiện nhà sản xuất (MPN) từ BOM
    package_key TEXT NOT NULL,
    height REAL
);

CREATE TABLE IF NOT EXISTS designs (
    id INTEGER PRIMARY KEY,
    order_id INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
    version INTEGER NOT NULL,
    design_json TEXT NOT NULL,
    drawing_pdf TEXT,
    drawing_png TEXT,
    created_at TEXT NOT NULL,
    approved_at TEXT,
    comment TEXT DEFAULT ''
);

-- Chi tiết bóc tách sau khi duyệt
CREATE TABLE IF NOT EXISTS jig_parts (
    id INTEGER PRIMARY KEY,
    order_id INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
    design_id INTEGER REFERENCES designs(id),
    part_no TEXT NOT NULL,
    name TEXT NOT NULL,
    material TEXT,
    thickness REAL,
    stock_x REAL, stock_y REAL,
    qty INTEGER NOT NULL DEFAULT 1,     -- tổng số lượng cho cả đơn
    make TEXT DEFAULT 'cnc',
    dxf_path TEXT
);

CREATE TABLE IF NOT EXISTS cam_programs (
    id INTEGER PRIMARY KEY,
    jig_part_id INTEGER NOT NULL REFERENCES jig_parts(id) ON DELETE CASCADE,
    side TEXT NOT NULL,
    program_no INTEGER NOT NULL,
    path TEXT NOT NULL,
    tools TEXT DEFAULT '',
    cut_minutes REAL DEFAULT 0,
    setup_minutes REAL DEFAULT 0,
    warnings TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS machines (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL DEFAULT 'cnc_mill',   -- cnc_mill / lathe / manual / assembly
    controller TEXT DEFAULT 'Fanuc',
    travel_x REAL DEFAULT 800, travel_y REAL DEFAULT 500, travel_z REAL DEFAULT 400,
    max_rpm REAL DEFAULT 12000,
    tool_slots INTEGER DEFAULT 20,
    hourly_cost REAL DEFAULT 150000,
    active INTEGER DEFAULT 1,
    notes TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS tools (
    id INTEGER PRIMARY KEY,
    t_no INTEGER NOT NULL,
    name TEXT NOT NULL,
    kind TEXT NOT NULL,                 -- endmill / drill / chamfer / spot / reamer / facemill
    diameter REAL NOT NULL,
    flutes INTEGER DEFAULT 2,
    flute_length REAL DEFAULT 20,
    tool_material TEXT DEFAULT 'carbide',
    active INTEGER DEFAULT 1
);

CREATE TABLE IF NOT EXISTS materials (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    category TEXT DEFAULT 'plate',      -- plate / bar
    vc REAL DEFAULT 200,                -- tốc độ cắt m/phút (dao carbide)
    fz REAL DEFAULT 0.03,               -- lượng chạy dao mm/răng cho dao D6
    ap_factor REAL DEFAULT 0.5,         -- chiều sâu cắt mỗi lớp = ap_factor * D
    price_per_dm3 REAL DEFAULT 0,       -- giá phôi VND / dm3
    density REAL DEFAULT 1.9,           -- g/cm3
    max_temp REAL,
    notes TEXT DEFAULT ''
);

-- Lịch sản xuất
CREATE TABLE IF NOT EXISTS production_jobs (
    id INTEGER PRIMARY KEY,
    order_id INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
    jig_part_id INTEGER REFERENCES jig_parts(id) ON DELETE CASCADE,
    cam_program_id INTEGER REFERENCES cam_programs(id) ON DELETE SET NULL,
    kind TEXT NOT NULL DEFAULT 'machining',   -- machining / assembly / qc
    title TEXT NOT NULL,
    qty INTEGER NOT NULL DEFAULT 1,
    machine_id INTEGER REFERENCES machines(id),
    seq INTEGER DEFAULT 0,
    est_minutes REAL DEFAULT 0,               -- tổng cho qty
    planned_start TEXT, planned_end TEXT,
    status TEXT NOT NULL DEFAULT 'pending',   -- pending / running / done / blocked
    started_at TEXT, finished_at TEXT,
    operator TEXT DEFAULT '',
    material TEXT DEFAULT '',
    priority INTEGER DEFAULT 0
);

-- Mua hàng
CREATE TABLE IF NOT EXISTS suppliers (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    phone TEXT DEFAULT '', email TEXT DEFAULT '', address TEXT DEFAULT '',
    contact TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS items (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    category TEXT DEFAULT 'other',
    spec TEXT DEFAULT '',
    unit TEXT DEFAULT 'cái',
    supplier_id INTEGER REFERENCES suppliers(id),
    unit_price REAL DEFAULT 0,
    lead_days INTEGER DEFAULT 3,
    stock_qty REAL DEFAULT 0,
    reserved_qty REAL DEFAULT 0,
    min_stock REAL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS order_materials (
    id INTEGER PRIMARY KEY,
    order_id INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
    item_id INTEGER NOT NULL REFERENCES items(id),
    qty_needed REAL NOT NULL,
    qty_allocated REAL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS purchase_orders (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    supplier_id INTEGER REFERENCES suppliers(id),
    status TEXT NOT NULL DEFAULT 'draft',     -- draft / sent / partial / received / cancelled
    created_at TEXT NOT NULL,
    sent_at TEXT,
    expected_date TEXT,
    notes TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS po_lines (
    id INTEGER PRIMARY KEY,
    po_id INTEGER NOT NULL REFERENCES purchase_orders(id) ON DELETE CASCADE,
    item_id INTEGER NOT NULL REFERENCES items(id),
    order_id INTEGER REFERENCES orders(id),
    qty REAL NOT NULL,
    unit_price REAL DEFAULT 0,
    received_qty REAL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS receipts (
    id INTEGER PRIMARY KEY,
    po_line_id INTEGER NOT NULL REFERENCES po_lines(id) ON DELETE CASCADE,
    qty REAL NOT NULL,
    received_at TEXT NOT NULL,
    received_by TEXT DEFAULT '',
    note TEXT DEFAULT ''
);

-- Giao hàng, doanh thu, chi phí
CREATE TABLE IF NOT EXISTS deliveries (
    id INTEGER PRIMARY KEY,
    order_id INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
    code TEXT NOT NULL UNIQUE,
    qty INTEGER NOT NULL,
    delivered_at TEXT NOT NULL,
    receiver TEXT DEFAULT '',
    pdf_path TEXT,
    note TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS payments (
    id INTEGER PRIMARY KEY,
    order_id INTEGER REFERENCES orders(id) ON DELETE SET NULL,
    paid_at TEXT NOT NULL,
    amount REAL NOT NULL,
    note TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS expenses (
    id INTEGER PRIMARY KEY,
    spent_at TEXT NOT NULL,
    category TEXT NOT NULL,     -- material / purchase / labor / electricity / tooling / rent / other
    amount REAL NOT NULL,
    order_id INTEGER REFERENCES orders(id) ON DELETE SET NULL,
    po_id INTEGER REFERENCES purchase_orders(id) ON DELETE SET NULL,
    note TEXT DEFAULT ''
);

-- Nhật ký thao tác: ai sửa gì, lúc nào (ghi tự động bằng trigger tạm + ghi tay qua log_action)
CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY,
    at TEXT NOT NULL,
    user TEXT NOT NULL DEFAULT '',
    tbl TEXT NOT NULL,                  -- bảng: orders / customers / ... hoặc 'backup', 'restore'
    action TEXT NOT NULL,               -- insert / update / delete / backup / restore / ...
    row_id INTEGER,
    ref TEXT DEFAULT '',                -- mã đơn / tên khách ... để tìm nhanh
    changes TEXT DEFAULT ''             -- "cot: cu -> moi" mỗi dòng một thay đổi
);
CREATE INDEX IF NOT EXISTS ix_audit_ref ON audit_log(tbl, row_id);
CREATE INDEX IF NOT EXISTS ix_audit_at ON audit_log(at);
-- Nhật ký chạy thử chương trình trên máy thật (để chỉnh post-processor)
CREATE TABLE IF NOT EXISTS cam_trials (
    id INTEGER PRIMARY KEY,
    cam_program_id INTEGER REFERENCES cam_programs(id) ON DELETE SET NULL,
    program_no INTEGER,
    machine_id INTEGER REFERENCES machines(id),
    tried_at TEXT NOT NULL,
    operator TEXT DEFAULT '',
    result TEXT NOT NULL DEFAULT 'ok',      -- ok / adjust / fail
    alarm TEXT DEFAULT '',                  -- số alarm Fanuc nếu có
    issues TEXT DEFAULT '',
    actions TEXT DEFAULT '',
    post_version TEXT DEFAULT ''
);
-- Người dùng & phân quyền (trống = chế độ 1 người, không đăng nhập)
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
    full_name TEXT DEFAULT '',
    role TEXT NOT NULL DEFAULT 'sales',     -- admin / sales / design / cnc
    pass_hash TEXT NOT NULL DEFAULT '',
    salt TEXT NOT NULL DEFAULT '',
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT,
    last_login TEXT
);
-- Máy đang mở phần mềm (dùng chung dữ liệu qua mạng)
CREATE TABLE IF NOT EXISTS sessions (
    id INTEGER PRIMARY KEY,
    user TEXT DEFAULT '',
    host TEXT DEFAULT '',
    started_at TEXT,
    last_seen TEXT
);
"""

# Bảng được ghi nhật ký tự động: bảng -> (biểu thức mã tham chiếu, cột bỏ qua khi so sánh)
AUDIT_TABLES: dict[str, tuple[str, tuple[str, ...]]] = {
    "orders": ("X.code", ("board_json",)),
    "customers": ("X.name", ()),
    "purchase_orders": ("X.code", ()),
    "payments": ("ifnull((SELECT code FROM orders WHERE id=X.order_id),'')", ()),
    "deliveries": ("X.code", ()),
    "expenses": ("X.category", ()),
    "users": ("X.username", ("pass_hash", "salt", "last_login")),
}

# Cột chứa đường dẫn file (sửa khi chuyển thư mục dữ liệu)
PATH_COLUMNS = [("order_files", "path"), ("designs", "drawing_pdf"), ("designs", "drawing_png"),
                ("jig_parts", "dxf_path"), ("cam_programs", "path"), ("deliveries", "pdf_path")]

# Tên cột tiếng Việt hiển thị trong nhật ký
AUDIT_LABELS: dict[str, str] = {
    "code": "Mã", "customer_id": "Khách hàng", "jig_type": "Loại jig", "quantity": "Số lượng",
    "board_name": "Tên bo", "unit_price": "Đơn giá", "est_cost": "Giá vốn ƯT", "status": "Trạng thái",
    "requested_date": "Ngày khách YC", "promised_date": "Ngày hứa giao", "confirmed_at": "Ngày chốt",
    "design_approved_at": "Ngày duyệt BV", "delivered_at": "Ngày giao", "notes": "Ghi chú", "note": "Ghi chú",
    "name": "Tên", "address": "Địa chỉ", "phone": "Điện thoại", "contact": "Liên hệ", "tax_code": "MST",
    "email": "Email", "amount": "Số tiền", "paid_at": "Ngày TT", "qty": "Số lượng", "receiver": "Người nhận",
    "supplier_id": "Nhà CC", "expected_date": "Ngày dự kiến", "sent_at": "Ngày gửi", "category": "Loại",
    "spent_at": "Ngày chi", "order_id": "Đơn hàng", "board_json": "Dữ liệu bảng mạch",
    "username": "Tên đăng nhập", "full_name": "Họ tên", "role": "Vai trò", "active": "Đang dùng",
}
TABLE_LABELS = {"orders": "Đơn hàng / báo giá", "customers": "Khách hàng", "purchase_orders": "Đơn mua hàng",
                "payments": "Thanh toán", "deliveries": "Giao hàng", "expenses": "Chi phí",
                "users": "Người dùng", "backup": "Sao lưu", "restore": "Khôi phục", "system": "Hệ thống"}


def os_user() -> str:
    try:
        import getpass
        return getpass.getuser()
    except Exception:  # noqa: BLE001
        return os.environ.get("USERNAME") or os.environ.get("USER") or "?"

DEFAULT_SETTINGS: dict[str, str] = {
    "company_name": "CÔNG TY TNHH ...",
    "company_address": "",
    "company_phone": "",
    "company_tax_code": "",
    "work_hours_per_day": "8",          # giờ làm việc / ngày / máy
    "shifts_per_day": "1",
    "work_days": "0,1,2,3,4,5",        # 0=Thứ 2 ... 6=Chủ nhật
    "work_start_hour": "8",
    "holidays": "",                    # danh sách YYYY-MM-DD, cách nhau dấu phẩy
    "qc_buffer_days": "1",              # ngày dự phòng kiểm tra + đóng gói
    "assembly_workers": "1",
    "labor_cost_per_hour": "60000",
    "default_margin": "0.35",           # lợi nhuận mục tiêu khi báo giá (% trên giá bán)
    # phí giao hàng = giá mở cửa (cho N km đầu) + đơn giá × số km vượt; tham khảo giá xe máy giao hàng
    # (Ahamove Siêu Tốc / gói 4H, cuối 2025) — người dùng sửa theo đơn vị vận chuyển thực tế
    "ship_normal_base": "24000",        # không gấp: giao trong ngày / 4 giờ
    "ship_normal_base_km": "10",
    "ship_normal_per_km": "4000",
    "ship_express_base": "16000",       # gấp: hỏa tốc ~30-60 phút
    "ship_express_base_km": "2",
    "ship_express_per_km": "5500",
    "pins_make": "purchase",            # purchase / lathe : chốt định vị mua sẵn hay tự tiện
    "order_code_prefix": "DH",
    "po_code_prefix": "PO",
    "delivery_code_prefix": "GH",
    "fanuc_program_start": "1000",
    "currency": "VND",
    "company_email": "",
    "company_bank": "",
    "vat_rate": "0.08",
    "plate_lead_days": "3",
    "sched_same_material_setup_factor": "0.7",
    "sched_group_window_days": "2",
    "qc_minutes_base": "20",
    "qc_minutes_per_set": "10",
    "operator_name": "",               # người thao tác (trống = tên đăng nhập Windows)
    "backup_auto": "1",                 # tự sao lưu mỗi ngày
    "backup_keep": "30",                # số bản tự động giữ lại
    "backup_dir": "",                   # trống = <thư mục dữ liệu>\\backups
    "last_auto_backup": "",
    # --- cập nhật phần mềm (smtjig/updater.py)
    "update_auto": "1",                 # tự kiểm tra bản mới khi mở phần mềm (1 lần/ngày)
    "update_source": "github:NguyenVuongkk/thay-toi-lam-viec",  # hoặc http(s)://.../latest.json, hoặc \\\\may-chu\\thu-muc
    "data_root": "",                    # thư mục dữ liệu lần mở trước (tự sửa đường dẫn khi chuyển)
    # --- CAM: an toàn & kiểm tra chương trình
    "cam_clear_z": "10",                # Z an toàn chạy nhanh (tăng nếu đồ kẹp cao)
    "cam_start_z": "50",                # Z sau G43
    "cam_spoil_max": "1.5",             # sâu tối đa được phép ăn vào tấm lót dưới phôi (mm)
    "cam_clamp_w": "30",                # đồ kẹp mặc định: rộng (mm, dọc cạnh phôi)
    "cam_clamp_overlap": "8",           # phần đè lên phôi (mm)
    "cam_clamp_h": "15",                # cao hơn mặt trên phôi (mm)
    "cam_clamp_per_side": "2",          # số kẹp trên mỗi cạnh dài
    "cam_holder_d": "32",               # đường kính đầu kẹp dao khi dao chưa khai báo
    # --- post-processor Fanuc (chỉnh theo kết quả chạy thử trên máy thật)
    "post_line_numbers": "0",           # 1 = đánh số N
    "post_n_step": "10",
    "post_decimal": "point",            # point: Z50.  /  full: Z50.0
    "post_home": "G28",                 # G28 (G91 G28 Z0.) / G53 (G53 G00 Z0.)
    "post_m01": "1",                    # M01 giữa các dao
    "post_preselect": "0",              # 1 = gọi trước dao kế tiếp (T.. sau M06)
    "post_end_y_home": "1",             # 1 = cuối chương trình về Y0 để lấy phôi
    "post_end_code": "M30",
    "post_safe_line": "G21 G17 G40 G49 G80 G90",
    "post_version": "1",                # tăng khi sửa post, ghi vào header để truy vết
    "fanuc_offset_memory": "C",         # C: G10 L10/L11/L12/L13 ; A: G10 L11 P.. R..
    # Hệ số thời gian thực tế / dự kiến (tự học từ giờ máy thực tế)
    "time_factor_machining": "1",
    "time_factor_assembly": "1",
    "auto_calibrate": "1",              # 1 = tự chỉnh hệ số sau mỗi việc hoàn thành
    "calibrate_min_samples": "3",       # số việc tối thiểu trước khi tự chỉnh
    "calibrate_window": "30",           # lấy N việc gần nhất
    "late_warn_days": "2",              # cảnh báo khi dự kiến giao sát hạn <= N ngày làm việc
    "labor_cost_verified": "0",
    # --- bản vẽ (khung tên theo mẫu công ty)
    "drawing_designer": "Nguyễn Vương",
    "drawing_paper": "A4",              # khổ giấy in bản vẽ DXF: A4 (mặc định) / A3
    "drawing_template_path": "",        # trống = mẫu có sẵn resources/templates/khung_ban_ve_mau.dxf
    "surface_treatment_map": "",        # ví dụ: Nhôm=Anode đen;POM=Không
    "drawing_tech_notes": "",           # yêu cầu kỹ thuật trên bản vẽ (rỗng = mặc định)
}

# Cột thêm sau (CSDL cũ được bổ sung khi mở) : bảng -> [(cột, kiểu)]
MIGRATIONS: dict[str, list[tuple[str, str]]] = {
    "tools": [("h_no", "INTEGER DEFAULT 0"),            # số bù H (0 = theo số T)
              ("d_no", "INTEGER DEFAULT 0"),            # số bù D (0 = theo số T)
              ("h_offset", "REAL DEFAULT 0"),           # giá trị bù chiều dài H đo trên máy (mm)
              ("d_offset", "REAL DEFAULT 0"),           # giá trị bù bán kính D trên máy (mm)
              ("stickout", "REAL DEFAULT 0"),           # chiều dài dao nhô khỏi đầu kẹp (mm)
              ("holder_d", "REAL DEFAULT 0"),           # đường kính đầu kẹp / đai ốc collet (mm)
              ("machine_id", "INTEGER"),                # máy đang lắp dao (NULL = dùng chung)
              ("synced_at", "TEXT")],                   # lần cuối đồng bộ bù dao với máy
    "machines": [("g54_x", "REAL"), ("g54_y", "REAL"), ("g54_z", "REAL"),  # tọa độ máy của gốc G54
                 ("verified", "INTEGER DEFAULT 0")],  # 1 = giờ máy đã nhập số thật
    "cam_programs": [("clamps", "TEXT DEFAULT ''")],   # JSON vị trí đồ kẹp đã kiểm tra
    "materials": [("verified", "INTEGER DEFAULT 0")],       # 1 = giá/thông số cắt đã nhập số thật
    "production_jobs": [("actual_minutes", "REAL")],        # giờ máy thực tế (phút) cho cả việc
    "customers": [("distance_km", "REAL DEFAULT 0"),        # khoảng cách giao hàng (km)
                  ("design_params", "TEXT DEFAULT ''")],     # JSON tham số thiết kế mặc định của khách
    "orders": [("urgent_delivery", "INTEGER DEFAULT 0"),    # 1 = giao gấp (hỏa tốc)
               ("delivery_km", "REAL")],                    # km giao cho đơn này (mặc định theo khách)
}
# ngưỡng kiểm tra quy tắc thiết kế (dfm_*)
from .design.dfm import DFM_DEFAULTS as _DFM  # noqa: E402
DEFAULT_SETTINGS.update(_DFM)


class Database:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.current_user: Optional[dict] = None      # người đã đăng nhập (None = chế độ 1 người)
        self.session_id: Optional[int] = None
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._connect()
        self._seed()

    def _connect(self) -> None:
        # timeout: nhiều máy dùng chung file CSDL qua mạng → chờ khóa thay vì báo lỗi "database is locked"
        self.conn = sqlite3.connect(str(self.path), timeout=30)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.execute("PRAGMA busy_timeout = 30000")
        try:   # WAL không an toàn trên thư mục mạng → luôn dùng journal DELETE
            if str(self.conn.execute("PRAGMA journal_mode").fetchone()[0]).lower() == "wal":
                self.conn.execute("PRAGMA journal_mode = DELETE")
        except sqlite3.Error:
            pass
        self.conn.executescript(SCHEMA)
        self._migrate()
        if self.conn.execute("SELECT 1 FROM settings LIMIT 1").fetchone():
            # CSDL cũ: bổ sung các khóa cài đặt mới (không ghi đè giá trị người dùng đã nhập)
            self.conn.executemany("INSERT OR IGNORE INTO settings(key,value) VALUES(?,?)",
                                  DEFAULT_SETTINGS.items())
            self.conn.commit()
        self.conn.create_function("app_user", 0, lambda: self.user)
        self._install_audit_triggers()

    def reopen(self) -> None:
        """Mở lại kết nối (sau khi khôi phục sao lưu)."""
        try:
            self.conn.close()
        except sqlite3.Error:
            pass
        self._connect()

    # ------------------------------------------------------------ nhật ký thao tác
    @property
    def user(self) -> str:
        if self.current_user:
            return self.current_user.get("full_name") or self.current_user.get("username") or "?"
        try:
            r = self.conn.execute("SELECT value FROM settings WHERE key='operator_name'").fetchone()
        except sqlite3.Error:
            r = None
        return (r[0] if r and r[0] else "") or os_user()

    def _install_audit_triggers(self) -> None:
        """Trigger TEMP (chỉ tồn tại trong kết nối này) nên CSDL vẫn mở được bằng công cụ khác."""
        for table, (ref, skip) in AUDIT_TABLES.items():
            cols = [r[1] for r in self.conn.execute(f"PRAGMA table_info({table})")]
            if not cols:
                continue
            diff = " || ".join(
                f"CASE WHEN OLD.{c} IS NOT NEW.{c} THEN '{c}: ' || "
                + ("'(đã thay đổi)'" if c in skip else f"ifnull(OLD.{c},'') || ' -> ' || ifnull(NEW.{c},'')")
                + " || char(10) ELSE '' END"
                for c in cols if c != "id")
            snap = " || ".join(f"'{c}: ' || ifnull(X.{c},'') || char(10)" for c in cols
                               if c != "id" and c not in skip)
            refx = ref
            ins = ("INSERT INTO audit_log(at,user,tbl,action,row_id,ref,changes) VALUES("
                   "strftime('%Y-%m-%d %H:%M:%S','now','localtime'), app_user(), '{t}', '{a}', X.id, {r}, {c})")
            for ev, alias in (("INSERT", "NEW"), ("DELETE", "OLD")):
                self.conn.execute(f"DROP TRIGGER IF EXISTS temp.audit_{table}_{ev.lower()}")
                body = ins.format(t=table, a=ev.lower(), r=refx, c=snap).replace("X.", f"{alias}.")
                self.conn.execute(f"CREATE TEMP TRIGGER audit_{table}_{ev.lower()} AFTER {ev} ON main.{table} "
                                  f"BEGIN {body}; END")
            self.conn.execute(f"DROP TRIGGER IF EXISTS temp.audit_{table}_update")
            body = ins.format(t=table, a="update", r=refx, c=f"({diff})").replace("X.", "NEW.")
            self.conn.execute(f"CREATE TEMP TRIGGER audit_{table}_update AFTER UPDATE ON main.{table} "
                              f"WHEN ({diff}) <> '' BEGIN {body}; END")

    def log_action(self, tbl: str, action: str, row_id: Optional[int] = None, ref: str = "",
                   changes: str = "") -> None:
        """Ghi tay một dòng nhật ký (vd: xuất báo giá PDF, sao lưu, khôi phục)."""
        if not action:
            action, tbl = tbl, ("system" if tbl not in TABLE_LABELS else tbl)
        self.x("INSERT INTO audit_log(at,user,tbl,action,row_id,ref,changes) VALUES(?,?,?,?,?,?,?)",
               (now_str(), self.user, tbl, action, row_id, ref, changes))

    def audit(self, tbl: Optional[str] = None, row_id: Optional[int] = None, text: str = "",
              date_from: str = "", date_to: str = "", limit: int = 2000) -> list[dict]:
        sql, p = "SELECT * FROM audit_log WHERE 1=1", []
        if tbl:
            sql += " AND tbl=?"; p.append(tbl)  # noqa: E702
        if row_id is not None:
            sql += " AND row_id=?"; p.append(row_id)  # noqa: E702
        if text:
            sql += " AND (ref LIKE ? OR user LIKE ? OR changes LIKE ?)"
            p += [f"%{text}%"] * 3
        if date_from:
            sql += " AND at>=?"; p.append(date_from)  # noqa: E702
        if date_to:
            sql += " AND at<=?"; p.append(date_to + " 23:59:59")  # noqa: E702
        sql += " ORDER BY id DESC LIMIT ?"
        p.append(limit)
        return [dict(r) for r in self.q(sql, p)]

    @property
    def data_dir(self) -> Path:
        return self.path.parent

    def relink_paths(self, old_dir: Path | str) -> int:
        """Đổi đường dẫn file đã lưu trong CSDL từ thư mục dữ liệu cũ sang thư mục hiện tại.

        Dùng sau khi chuyển dữ liệu sang thư mục mạng / máy khác. Trả về số ô đã sửa."""
        old = str(old_dir).rstrip("\\/")
        new = str(self.data_dir).rstrip("\\/")
        if not old or old == new:
            return 0
        n = 0
        for table, col in PATH_COLUMNS:
            for r in self.conn.execute(f"SELECT id, {col} FROM {table} WHERE {col} IS NOT NULL AND {col}<>''"):
                v = str(r[1])
                if v[:len(old)].replace("/", "\\").lower() == old.replace("/", "\\").lower() \
                        and v[len(old):len(old) + 1] in ("\\", "/"):
                    self.conn.execute(f"UPDATE {table} SET {col}=? WHERE id=?", (new + v[len(old):], r[0]))
                    n += 1
        self.conn.commit()
        return n

    def auto_relink(self) -> int:
        """Nếu CSDL được mở ở thư mục khác lần trước và thư mục cũ không còn truy cập được
        (copy sang máy khác / đổi thư mục mạng) thì sửa đường dẫn file theo thư mục mới."""
        last = self.get_setting("data_root", "")
        cur = str(self.data_dir)
        n = 0
        if last and last != cur and not Path(last).is_dir():
            n = self.relink_paths(last)
        if last != cur and (not last or not Path(last).is_dir() or n):
            self.set_setting("data_root", cur)
        return n

    def files_dir(self, *parts: str) -> Path:
        p = self.data_dir.joinpath("files", *parts)
        p.mkdir(parents=True, exist_ok=True)
        return p

    # ------------------------------------------------------------ helpers
    def q(self, sql: str, params: Iterable[Any] = ()) -> list[sqlite3.Row]:
        return self.conn.execute(sql, tuple(params)).fetchall()

    def q1(self, sql: str, params: Iterable[Any] = ()) -> Optional[sqlite3.Row]:
        return self.conn.execute(sql, tuple(params)).fetchone()

    def x(self, sql: str, params: Iterable[Any] = ()) -> int:
        cur = self.conn.execute(sql, tuple(params))
        self.conn.commit()
        return cur.lastrowid

    def insert(self, table: str, **values: Any) -> int:
        cols = ",".join(values)
        qs = ",".join("?" for _ in values)
        return self.x(f"INSERT INTO {table} ({cols}) VALUES ({qs})", values.values())

    def update(self, table: str, row_id: int, **values: Any) -> None:
        sets = ",".join(f"{k}=?" for k in values)
        self.x(f"UPDATE {table} SET {sets} WHERE id=?", [*values.values(), row_id])

    def get_setting(self, key: str, default: str = "") -> str:
        r = self.q1("SELECT value FROM settings WHERE key=?", (key,))
        return r["value"] if r else DEFAULT_SETTINGS.get(key, default)

    def set_setting(self, key: str, value: Any) -> None:
        self.x("INSERT INTO settings(key,value) VALUES(?,?) "
               "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))

    def next_code(self, prefix_key: str, table: str) -> str:
        """Sinh mã dạng PREFIX-YYMM-001."""
        prefix = self.get_setting(prefix_key)
        ym = datetime.now().strftime("%y%m")
        base = f"{prefix}-{ym}-"
        r = self.q1(f"SELECT code FROM {table} WHERE code LIKE ? ORDER BY code DESC LIMIT 1", (base + "%",))
        n = int(r["code"].rsplit("-", 1)[1]) + 1 if r else 1
        return f"{base}{n:03d}"

    def close(self) -> None:
        self.conn.close()

    def _migrate(self) -> None:
        for table, cols in MIGRATIONS.items():
            have = {r["name"] for r in self.conn.execute(f"PRAGMA table_info({table})")}
            for name, decl in cols:
                if name not in have:
                    self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")
        self.conn.commit()

    # ------------------------------------------------------------ seed
    def _seed(self) -> None:
        if self.q1("SELECT 1 FROM settings LIMIT 1"):
            for k, v in DEFAULT_SETTINGS.items():   # khóa cài đặt mới của bản cập nhật
                self.conn.execute("INSERT OR IGNORE INTO settings(key,value) VALUES(?,?)", (k, v))
            self.conn.commit()
            return
        for k, v in DEFAULT_SETTINGS.items():
            self.conn.execute("INSERT INTO settings(key,value) VALUES(?,?)", (k, v))
        # Vật liệu (giá phôi là số giả định - người dùng sửa trong Cài đặt)
        mats = [
            # name, category, vc, fz, ap_factor, price_per_dm3, density, max_temp, notes
            ("Durostone", "plate", 150, 0.03, 0.5, 350000, 1.9, 260, "Composite chịu nhiệt cho pallet hàn sóng/reflow"),
            ("Nhôm 6061", "plate", 300, 0.04, 0.5, 250000, 2.7, None, ""),
            ("Nhôm 5052", "plate", 280, 0.04, 0.5, 230000, 2.68, None, ""),
            ("FR4", "plate", 150, 0.025, 0.4, 200000, 1.85, 130, ""),
            ("Bakelite", "plate", 180, 0.03, 0.5, 120000, 1.4, 120, ""),
            ("POM", "plate", 250, 0.05, 0.6, 150000, 1.41, 100, ""),
            ("Acrylic", "plate", 250, 0.04, 0.5, 100000, 1.19, 80, ""),
            ("SUS304", "bar", 80, 0.02, 0.2, 400000, 7.93, None, "Chốt định vị, bạc dẫn hướng"),
        ]
        self.conn.executemany(
            "INSERT INTO materials(name,category,vc,fz,ap_factor,price_per_dm3,density,max_temp,notes)"
            " VALUES(?,?,?,?,?,?,?,?,?)", mats)
        tools = [
            (1, "Dao phay ngón D10 2 me", "endmill", 10, 2, 30),
            (2, "Dao phay ngón D6 2 me", "endmill", 6, 2, 20),
            (3, "Dao phay ngón D3 2 me", "endmill", 3, 2, 10),
            (4, "Dao phay ngón D2 2 me", "endmill", 2, 2, 6),
            (5, "Dao phay ngón D1 2 me", "endmill", 1, 2, 3),
            (6, "Mũi khoan tâm D6 90°", "spot", 6, 2, 10),
            (7, "Dao vát mép 90° D6", "chamfer", 6, 4, 10),
            (8, "Mũi khoan D3.3", "drill", 3.3, 2, 30),
            (9, "Mũi khoan D4.2", "drill", 4.2, 2, 35),
            (10, "Mũi khoan D2.9", "drill", 2.9, 2, 25),
            (11, "Mũi khoan D3.9", "drill", 3.9, 2, 30),
            (12, "Mũi doa D3 H7", "reamer", 3.0, 4, 20),
            (13, "Mũi doa D4 H7", "reamer", 4.0, 4, 25),
            (14, "Mũi khoan D5.5", "drill", 5.5, 2, 40),
        ]
        self.conn.executemany(
            "INSERT INTO tools(t_no,name,kind,diameter,flutes,flute_length) VALUES(?,?,?,?,?,?)", tools)
        # Giả định: dao nhô = lưỡi + 10 mm, đầu kẹp ER16 (đai ốc D32). Đo thật rồi sửa trong Cài đặt > Dao cụ.
        self.conn.execute("UPDATE tools SET stickout=flute_length+10, holder_d=32")
        self.conn.executemany(
            "INSERT INTO machines(name,kind,controller,travel_x,travel_y,travel_z,max_rpm) VALUES(?,?,?,?,?,?,?)",
            [("CNC-01", "cnc_mill", "Fanuc", 800, 500, 400, 12000),
             ("CNC-02", "cnc_mill", "Fanuc", 600, 400, 400, 12000),
             ("Tổ lắp ráp", "assembly", "", 0, 0, 0, 0)])
        self.conn.commit()


_db: Optional[Database] = None


def get_db(path: Path | str | None = None) -> Database:
    global _db
    if _db is None or (path is not None and Path(path) != _db.path):
        _db = Database(path or default_data_dir() / "smtjig.db")
    return _db


def now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")
