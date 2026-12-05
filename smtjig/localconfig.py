"""Cấu hình RIÊNG từng máy (không nằm trong CSDL dùng chung).

Lưu ở %LOCALAPPDATA%\\SMTJigManager\\may_nay.json (Windows) hoặc ~/.smtjig_local/may_nay.json:
- data_dir: thư mục dữ liệu (máy này / thư mục mạng \\\\maychu\\SMTJig / ổ chia sẻ).
- last_user: tên đăng nhập lần trước (điền sẵn ô đăng nhập).
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any


def config_path() -> Path:
    env = os.environ.get("SMTJIG_LOCALCONFIG")
    if env:
        return Path(env)
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA") or Path.home())
        return base / "SMTJigManager" / "may_nay.json"
    return Path.home() / ".smtjig_local" / "may_nay.json"


def load() -> dict:
    try:
        return json.loads(config_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def get(key: str, default: Any = "") -> Any:
    return load().get(key, default)


def set_(key: str, value: Any) -> None:
    d = load()
    if value in (None, ""):
        d.pop(key, None)
    else:
        d[key] = value
    p = config_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")


def to_unc(path: str) -> str:
    """Windows: đổi ổ mạng ánh xạ (Z:\\SMTJig) thành đường dẫn mạng \\\\maychu\\chiase\\SMTJig.

    Mỗi máy có thể gán chữ ổ khác nhau, đường dẫn mạng thì giống nhau → đường dẫn file trong CSDL
    dùng được trên mọi máy."""
    if sys.platform != "win32" or len(path) < 2 or path[1] != ":":
        return path
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(1024)
        n = ctypes.c_ulong(1024)
        rc = ctypes.windll.mpr.WNetGetConnectionW(path[:2], buf, ctypes.byref(n))  # type: ignore[attr-defined]
        if rc == 0 and buf.value:
            return buf.value.rstrip("\\") + path[2:]
    except Exception:  # noqa: BLE001
        pass
    return path


def is_network_path(path: str | Path) -> bool:
    s = str(path)
    if s.startswith("\\\\") or s.startswith("//"):
        return True
    if sys.platform == "win32" and len(s) >= 2 and s[1] == ":":
        try:
            import ctypes
            return ctypes.windll.kernel32.GetDriveTypeW(s[:2] + "\\") == 4  # type: ignore[attr-defined]  # DRIVE_REMOTE
        except Exception:  # noqa: BLE001
            return False
    return False
