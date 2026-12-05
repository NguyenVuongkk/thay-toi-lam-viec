"""Tự kiểm tra bản cập nhật.

Nguồn cập nhật (cài đặt `update_source`) nhận 3 dạng:
  * ``github:<chu>/<kho>``  — đọc bản phát hành mới nhất trên GitHub Releases (file *Setup*.exe đính kèm);
  * ``http(s)://.../latest.json`` — file JSON trên web nội bộ;
  * đường dẫn thư mục/file trên ổ mạng xưởng, ví dụ ``\\\\may-chu\\phanmem\\SMTJig\\latest.json``
    (xưởng không có Internet vẫn cập nhật được: chép bộ cài + latest.json lên ổ chung).

latest.json: ``{"version": "0.2.0", "url": "<đường dẫn bộ cài>", "notes": "nội dung thay đổi"}``.
Chỉ tải về khi người dùng đồng ý; không bao giờ tự cài ngầm.
"""
from __future__ import annotations

import json
import os
import re
import tempfile
import urllib.request
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Callable, Optional

from . import __version__

DEFAULT_SOURCE = "github:NguyenVuongkk/thay-toi-lam-viec"
USER_AGENT = f"SMTJigManager/{__version__}"


@dataclass
class UpdateInfo:
    version: str
    url: str = ""          # đường dẫn bộ cài (http hoặc file); rỗng = chỉ có trang thông tin
    notes: str = ""
    page: str = ""         # trang phát hành để mở bằng trình duyệt


def parse_version(v: str) -> tuple[int, ...]:
    """'v0.10.2' -> (0, 10, 2); phần không phải số bị bỏ qua ('1.2.0-beta' -> (1, 2, 0))."""
    nums = re.findall(r"\d+", (v or "").strip().lstrip("vV").split("-")[0].split("+")[0])
    t = tuple(int(n) for n in nums[:4])
    while len(t) > 1 and t[-1] == 0:
        t = t[:-1]
    return t or (0,)


def is_newer(candidate: str, current: str = __version__) -> bool:
    return parse_version(candidate) > parse_version(current)


def _read(src: str, timeout: float) -> bytes:
    if re.match(r"^https?://", src, re.I):
        req = urllib.request.Request(src, headers={"User-Agent": USER_AGENT,
                                                   "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 - nguồn do người dùng cài
            return r.read()
    p = Path(src)
    if p.is_dir():
        p = p / "latest.json"
    return p.read_bytes()


SETUP_RE = re.compile(r"SMTJigManager-Setup-v?(\d+(?:\.\d+)*)\.exe$", re.I)


def _from_github(repo: str, timeout: float) -> UpdateInfo:
    """Bản phát hành mới nhất. Phiên bản lấy từ tên file SMTJigManager-Setup-<ver>.exe (bản build tự động
    có tag build-YYYYMMDD-N, không phải số phiên bản); chỉ khi không có file đó mới dùng tag v<ver>."""
    data = json.loads(_read(f"https://api.github.com/repos/{repo}/releases/latest", timeout))
    url, version = "", ""
    for a in data.get("assets") or []:
        m = SETUP_RE.search(str(a.get("name", "")))
        if m:
            url, version = a.get("browser_download_url", ""), m.group(1)
            break
    if not version:
        tag = str(data.get("tag_name") or "")
        version = tag.lstrip("vV") if re.match(r"^[vV]?\d+(\.\d+)*$", tag) else "0"
    return UpdateInfo(version=version, url=url, notes=str(data.get("body") or "").strip(),
                      page=str(data.get("html_url") or ""))


def _from_manifest(src: str, timeout: float) -> UpdateInfo:
    data = json.loads(_read(src, timeout).decode("utf-8-sig"))
    url = str(data.get("url") or "")
    if url and not re.match(r"^(https?://|[A-Za-z]:|\\\\|/)", url):
        # đường dẫn tương đối: tính theo vị trí latest.json
        base = src if not Path(src).is_dir() else str(Path(src) / "latest.json")
        if re.match(r"^https?://", base, re.I):
            url = base.rsplit("/", 1)[0] + "/" + url
        else:
            url = str(Path(base).parent / url)
    return UpdateInfo(version=str(data.get("version", "0")).lstrip("vV"), url=url,
                      notes=str(data.get("notes") or "").strip(), page=str(data.get("page") or ""))


def fetch_latest(source: str = DEFAULT_SOURCE, timeout: float = 10.0) -> UpdateInfo:
    source = (source or DEFAULT_SOURCE).strip()
    if source.lower().startswith("github:"):
        return _from_github(source.split(":", 1)[1].strip().strip("/"), timeout)
    return _from_manifest(source, timeout)


def check_for_update(source: str = DEFAULT_SOURCE, current: str = __version__,
                     timeout: float = 10.0) -> Optional[UpdateInfo]:
    """Trả về thông tin bản mới nếu có bản mới hơn `current`, ngược lại None. Lỗi mạng -> ném ngoại lệ."""
    info = fetch_latest(source, timeout)
    return info if is_newer(info.version, current) else None


# ------------------------------------------------------------------ gắn với cài đặt
# `update_auto`, `update_source`: cài đặt chung (CSDL). Ngày kiểm tra + bản "bỏ qua": RIÊNG từng máy
# (localconfig) — nhiều máy dùng chung CSDL qua mạng thì máy nào cũng phải tự kiểm tra/cài.
def due_for_auto_check(db, today: Optional[date] = None) -> bool:
    """Tự kiểm tra tối đa 1 lần/ngày trên mỗi máy, chỉ khi bật `update_auto`."""
    from . import localconfig
    if db.get_setting("update_auto", "1") != "1":
        return False
    today = today or date.today()
    return localconfig.get("update_last_check", "") != today.isoformat()


def mark_checked(db=None, today: Optional[date] = None) -> None:
    from . import localconfig
    localconfig.set_("update_last_check", (today or date.today()).isoformat())


def skip_version(version: str) -> None:
    from . import localconfig
    localconfig.set_("update_skip_version", version)


def should_notify(db, info: Optional[UpdateInfo]) -> bool:
    from . import localconfig
    return bool(info) and localconfig.get("update_skip_version", "") != info.version


def download(info: UpdateInfo, dest_dir: Optional[Path] = None,
             progress: Optional[Callable[[int, int], None]] = None, timeout: float = 30.0) -> Path:
    """Tải bộ cài về thư mục tạm (hoặc chép từ ổ mạng). Trả về đường dẫn file."""
    if not info.url:
        raise ValueError("Bản phát hành không có file bộ cài.")
    dest_dir = Path(dest_dir or tempfile.mkdtemp(prefix="smtjig_update_"))
    dest_dir.mkdir(parents=True, exist_ok=True)
    name = re.sub(r"[^A-Za-z0-9._-]", "_", info.url.replace("\\", "/").rsplit("/", 1)[-1]) or "setup.exe"
    out = dest_dir / name
    part = out.with_suffix(out.suffix + ".part")
    if re.match(r"^https?://", info.url, re.I):
        req = urllib.request.Request(info.url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=timeout) as r, open(part, "wb") as f:  # noqa: S310
            total = int(r.headers.get("Content-Length") or 0)
            got = 0
            while True:
                chunk = r.read(256 * 1024)
                if not chunk:
                    break
                f.write(chunk)
                got += len(chunk)
                if progress:
                    progress(got, total)
    else:
        src = Path(info.url)
        total = src.stat().st_size
        with open(src, "rb") as fi, open(part, "wb") as fo:
            got = 0
            while chunk := fi.read(1024 * 1024):
                fo.write(chunk)
                got += len(chunk)
                if progress:
                    progress(got, total)
    if part.stat().st_size == 0:
        part.unlink()
        raise IOError("File tải về rỗng.")
    os.replace(part, out)
    return out


def run_installer(path: Path) -> None:
    """Chạy bộ cài (Windows). Bộ cài Inno Setup tự đóng phần mềm đang mở rồi mở lại sau khi cài xong."""
    import subprocess
    subprocess.Popen([str(path), "/SILENT", "/CLOSEAPPLICATIONS", "/NORESTART"],  # noqa: S603
                     close_fds=True)
