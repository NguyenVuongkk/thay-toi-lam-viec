"""Người dùng & phân quyền.

- Chưa tạo người dùng nào → chế độ 1 người (như cũ): không đăng nhập, đủ mọi quyền.
- Đã có người dùng → mở phần mềm phải đăng nhập; mỗi người một vai trò:
  Quản trị / Kinh doanh / Thiết kế / CNC - sản xuất.
- Kiểm tra quyền ở cả giao diện (ẩn nút, ẩn trang) và nghiệp vụ (`require`) để không lách được.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import socket
from typing import Optional

from .db import Database, now_str

ROLES: dict[str, str] = {
    "admin": "Quản trị",
    "sales": "Kinh doanh",
    "design": "Thiết kế",
    "cnc": "CNC / sản xuất",
}

# quyền -> mô tả
PERMISSIONS: dict[str, str] = {
    "page.dashboard": "Xem Bảng điều khiển",
    "page.orders": "Xem đơn hàng",
    "page.production": "Xem trang Sản xuất",
    "page.purchasing": "Mua hàng & kho",
    "page.library": "Thư viện linh kiện",
    "page.reports": "Thống kê doanh thu, lợi nhuận",
    "page.settings": "Cài đặt máy, dao, vật liệu",
    "order.create": "Tạo / sửa thông tin đơn, khách hàng",
    "order.quote": "Ước tính, báo giá, chốt đơn",
    "order.design": "Nạp Gerber, thiết kế, duyệt bản vẽ & phát lệnh",
    "order.deliver": "Giao hàng, ghi nhận thanh toán",
    "prod.run": "Bắt đầu / hoàn thành việc trên máy, lập lịch",
    "purchase": "Đặt mua, nhập kho",
    "excel.import": "Nhập dữ liệu từ Excel",
    "settings.company": "Sửa thông tin công ty, lịch làm việc, giá",
    "admin": "Quản lý người dùng, thư mục dữ liệu, khôi phục sao lưu",
}

ROLE_PERMS: dict[str, set[str]] = {
    "admin": set(PERMISSIONS),
    "sales": {"page.dashboard", "page.orders", "page.purchasing", "page.library", "page.reports",
              "order.create", "order.quote", "order.deliver", "purchase", "excel.import"},
    "design": {"page.dashboard", "page.orders", "page.production", "page.library", "page.settings",
               "order.design"},
    "cnc": {"page.dashboard", "page.orders", "page.production", "page.library", "page.settings",
            "prod.run"},
}


class PermissionDenied(PermissionError):
    pass


# ------------------------------------------------------------------ mật khẩu
def _hash(password: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), 120_000).hex()


def has_users(db: Database) -> bool:
    return db.q1("SELECT 1 FROM users WHERE active=1 LIMIT 1") is not None


def list_users(db: Database) -> list[dict]:
    return [dict(r) for r in db.q("SELECT id, username, full_name, role, active, created_at, last_login "
                                  "FROM users ORDER BY active DESC, username")]


def create_user(db: Database, username: str, password: str, role: str, full_name: str = "") -> int:
    username = (username or "").strip()
    if not username:
        raise ValueError("Tên đăng nhập không được để trống")
    if role not in ROLES:
        raise ValueError(f"Vai trò không hợp lệ: {role}")
    if len(password or "") < 4:
        raise ValueError("Mật khẩu tối thiểu 4 ký tự")
    if not has_users(db) and role != "admin":
        raise ValueError("Người dùng đầu tiên phải là Quản trị")
    if db.q1("SELECT 1 FROM users WHERE username=?", (username,)):
        raise ValueError(f"Đã có người dùng «{username}»")
    salt = secrets.token_hex(16)
    return db.insert("users", username=username, full_name=(full_name or "").strip(), role=role,
                     pass_hash=_hash(password, salt), salt=salt, active=1, created_at=now_str())


def _admins_left(db: Database, exclude_id: int) -> int:
    return db.q1("SELECT COUNT(*) n FROM users WHERE role='admin' AND active=1 AND id<>?", (exclude_id,))["n"]


def update_user(db: Database, user_id: int, *, full_name: Optional[str] = None, role: Optional[str] = None,
                active: Optional[bool] = None) -> None:
    r = db.q1("SELECT * FROM users WHERE id=?", (user_id,))
    if not r:
        raise KeyError(user_id)
    vals: dict = {}
    if full_name is not None:
        vals["full_name"] = full_name.strip()
    if role is not None:
        if role not in ROLES:
            raise ValueError(f"Vai trò không hợp lệ: {role}")
        vals["role"] = role
    if active is not None:
        vals["active"] = 1 if active else 0
    demote = r["role"] == "admin" and r["active"] and (vals.get("role", "admin") != "admin" or vals.get("active") == 0)
    if demote and _admins_left(db, user_id) == 0:
        raise ValueError("Phải còn ít nhất 1 người Quản trị đang hoạt động")
    if vals:
        db.update("users", user_id, **vals)


def set_password(db: Database, user_id: int, password: str) -> None:
    if len(password or "") < 4:
        raise ValueError("Mật khẩu tối thiểu 4 ký tự")
    salt = secrets.token_hex(16)
    db.update("users", user_id, pass_hash=_hash(password, salt), salt=salt)


def delete_user(db: Database, user_id: int) -> None:
    r = db.q1("SELECT role, active FROM users WHERE id=?", (user_id,))
    if r and r["role"] == "admin" and r["active"] and _admins_left(db, user_id) == 0:
        raise ValueError("Không xóa được người Quản trị cuối cùng")
    db.x("DELETE FROM users WHERE id=?", (user_id,))


def authenticate(db: Database, username: str, password: str) -> Optional[dict]:
    r = db.q1("SELECT * FROM users WHERE username=? AND active=1", ((username or "").strip(),))
    if not r or not r["salt"]:
        return None
    if not hmac.compare_digest(_hash(password or "", r["salt"]), r["pass_hash"]):
        return None
    return {k: r[k] for k in ("id", "username", "full_name", "role")}


def login(db: Database, username: str, password: str) -> dict:
    u = authenticate(db, username, password)
    if not u:
        raise PermissionDenied("Sai tên đăng nhập hoặc mật khẩu")
    db.current_user = u
    db.conn.execute("UPDATE users SET last_login=? WHERE id=?", (now_str(), u["id"]))
    db.conn.commit()
    db.log_action("users", "login", u["id"], u["username"])
    return u


def logout(db: Database) -> None:
    if db.current_user:
        db.log_action("users", "logout", db.current_user["id"], db.current_user["username"])
    end_session(db)
    db.current_user = None


# ------------------------------------------------------------------ kiểm tra quyền
def role_of(db: Database) -> str:
    """Vai trò người đang dùng. Chế độ 1 người (chưa có tài khoản) = admin."""
    if db.current_user:
        return db.current_user.get("role", "")
    return "admin" if not has_users(db) else ""


def can(db: Database, perm: str) -> bool:
    return perm in ROLE_PERMS.get(role_of(db), set())


def require(db: Database, perm: str) -> None:
    if not can(db, perm):
        role = ROLES.get(role_of(db), "chưa đăng nhập")
        raise PermissionDenied(f"Tài khoản ({role}) không có quyền: {PERMISSIONS.get(perm, perm)}")


# ------------------------------------------------------------------ máy đang dùng (dùng chung qua mạng)
def start_session(db: Database) -> int:
    t = now_str()
    db.session_id = db.insert("sessions", user=db.user, host=socket.gethostname(), started_at=t, last_seen=t)
    return db.session_id


def heartbeat(db: Database) -> None:
    if db.session_id:
        db.x("UPDATE sessions SET last_seen=?, user=? WHERE id=?", (now_str(), db.user, db.session_id))


def end_session(db: Database) -> None:
    if db.session_id:
        try:
            db.x("DELETE FROM sessions WHERE id=?", (db.session_id,))
        except Exception:  # noqa: BLE001
            pass
        db.session_id = None


def active_sessions(db: Database, minutes: int = 5) -> list[dict]:
    """Các máy còn hoạt động trong N phút gần nhất (xóa bản ghi cũ > 1 ngày)."""
    db.x("DELETE FROM sessions WHERE last_seen < datetime('now','localtime','-1 day')")
    return [dict(r) for r in db.q(
        "SELECT user, host, started_at, last_seen FROM sessions "
        "WHERE last_seen >= datetime('now','localtime',?) ORDER BY started_at", (f"-{int(minutes)} minutes",))]
