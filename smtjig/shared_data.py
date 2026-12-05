"""Đặt dữ liệu ở thư mục mạng / máy chủ dùng chung cho nhiều máy.

Cách làm (SQLite 1 file, không cần cài máy chủ CSDL):
- Máy chủ (hoặc 1 máy luôn bật) chia sẻ thư mục, ví dụ \\\\MAYCHU\\SMTJig, quyền Đọc + Ghi.
- Máy đầu tiên: «Chuyển dữ liệu sang thư mục này» → copy CSDL + files/ sang, sửa đường dẫn file.
- Các máy khác: «Dùng dữ liệu có sẵn ở thư mục này» → chỉ trỏ tới, không copy.
- Lựa chọn lưu RIÊNG từng máy (localconfig), có hiệu lực khi mở lại phần mềm.
"""
from __future__ import annotations

import shutil
from pathlib import Path

from . import localconfig
from .auth import require
from .db import Database, default_data_dir

DB_NAME = "smtjig.db"


def folder_state(folder: Path | str) -> str:
    """'empty' (chưa có dữ liệu) / 'has_data' (đã có smtjig.db) / 'missing' (không truy cập được)."""
    p = Path(folder)
    if not p.is_dir():
        return "missing"
    return "has_data" if (p / DB_NAME).is_file() else "empty"


def check_writable(folder: Path | str) -> None:
    p = Path(folder)
    p.mkdir(parents=True, exist_ok=True)
    t = p / ".smtjig_thu_ghi.tmp"
    try:
        t.write_text("ok", encoding="utf-8")
        t.unlink()
    except OSError as e:
        raise PermissionError(f"Không ghi được vào thư mục {p}: {e}") from e


def move_data_to(db: Database, folder: Path | str) -> Path:
    """Copy CSDL + files/ hiện tại sang thư mục mới (đang trống) và chọn thư mục đó cho máy này."""
    from .datasafety import _snapshot_db
    require(db, "admin")
    dest = Path(localconfig.to_unc(str(folder)))
    if folder_state(dest) == "has_data":
        raise FileExistsError(f"Thư mục đã có dữ liệu ({dest / DB_NAME}). Chọn «Dùng dữ liệu có sẵn» "
                              "hoặc chọn thư mục trống.")
    if dest.resolve() == db.data_dir.resolve():
        raise ValueError("Đây đang là thư mục dữ liệu hiện tại")
    check_writable(dest)
    src_files = db.data_dir / "files"
    if src_files.is_dir():
        shutil.copytree(src_files, dest / "files", dirs_exist_ok=True)
    tmp = dest / (DB_NAME + ".tmp")
    _snapshot_db(db.conn, tmp)
    tmp.replace(dest / DB_NAME)
    new = Database(dest / DB_NAME)
    try:
        new.relink_paths(db.data_dir)
        new.set_setting("data_root", str(dest))
        if not new.get_setting("backup_dir", "") and db.get_setting("backup_dir", ""):
            new.set_setting("backup_dir", db.get_setting("backup_dir", ""))
        new.log_action("system", "move_data", None, str(dest), f"Chuyển dữ liệu từ {db.data_dir}")
    finally:
        new.close()
    localconfig.set_("data_dir", str(dest))
    db.log_action("system", "move_data", None, str(dest), "Đã copy dữ liệu sang thư mục dùng chung")
    return dest


def use_existing(folder: Path | str) -> Path:
    """Máy này dùng dữ liệu đã có sẵn ở thư mục chung (không copy)."""
    dest = Path(localconfig.to_unc(str(folder)))
    if folder_state(dest) != "has_data":
        raise FileNotFoundError(f"Không thấy {DB_NAME} trong {dest}")
    check_writable(dest)
    localconfig.set_("data_dir", str(dest))
    return dest


def use_local() -> Path:
    """Quay về thư mục dữ liệu riêng của máy này (%APPDATA%\\SMTJigManager)."""
    localconfig.set_("data_dir", "")
    return default_data_dir()
