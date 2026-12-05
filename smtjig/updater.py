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
import shutil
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


SEGMENTS = 6                     # số luồng tải song song (như IDM) — đường quốc tế chậm thì càng có lợi
MIN_SEGMENT = 4 * 1024 * 1024    # file nhỏ hơn 2 đoạn này thì tải 1 luồng
RETRIES = 8


class _Cancelled(Exception):
    pass


def _probe(url: str, timeout: float) -> tuple[str, int, bool]:
    """(URL cuối sau chuyển hướng, kích thước, máy chủ có cho tải từng đoạn không)."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Range": "bytes=0-0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310
        final = r.geturl()
        cr = r.headers.get("Content-Range") or ""
        m = re.search(r"/(\d+)\s*$", cr)
        if r.status == 206 and m:
            return final, int(m.group(1)), True
        return final, int(r.headers.get("Content-Length") or 0), False


def _fetch_range(url: str, path: Path, start: int, end: int, counter: list, lock, stop, timeout: float) -> None:
    """Tải byte [start, end] vào `path`; đứt mạng thì tải TIẾP từ chỗ đã có (không tải lại từ đầu)."""
    import time
    last_err: Exception | None = None
    for attempt in range(RETRIES):
        have = path.stat().st_size if path.exists() else 0
        if end >= 0 and start + have > end:
            return
        hdr = {"User-Agent": USER_AGENT}
        if end >= 0 or have:
            hdr["Range"] = f"bytes={start + have}-{end if end >= 0 else ''}"
        try:
            req = urllib.request.Request(url, headers=hdr)
            with urllib.request.urlopen(req, timeout=timeout) as r, open(path, "ab") as f:  # noqa: S310
                if have and r.status != 206:      # máy chủ không cho tải tiếp -> làm lại
                    f.truncate(0)
                    with lock:
                        counter[0] -= have
                while True:
                    if stop.is_set():
                        raise _Cancelled()
                    chunk = r.read(128 * 1024)
                    if not chunk:
                        break
                    f.write(chunk)
                    with lock:
                        counter[0] += len(chunk)
            if end < 0 or start + path.stat().st_size > end:
                return
        except _Cancelled:
            raise
        except Exception as e:  # noqa: BLE001 - lỗi mạng: chờ rồi tải tiếp
            last_err = e
        if stop.is_set():
            raise _Cancelled()
        time.sleep(min(2 ** attempt, 15))
    raise IOError(f"Mạng chập chờn, tải không xong sau {RETRIES} lần thử: {last_err}")


def _http_download(url: str, part: Path, progress, timeout: float, segments: int = SEGMENTS) -> None:
    import threading
    import time
    final, total, ranges = _probe(url, timeout)
    n = max(1, min(segments, total // MIN_SEGMENT)) if ranges and total else 1
    if n == 1:
        bounds = [(0, total - 1 if ranges and total else -1)]
    else:
        step = total // n
        bounds = [(i * step, (i + 1) * step - 1 if i < n - 1 else total - 1) for i in range(n)]
    pieces = [part.with_name(f"{part.name}.{i}") for i in range(n)]
    counter = [sum(p.stat().st_size for p in pieces if p.exists())]   # phần đã tải lần trước
    lock, stop = threading.Lock(), threading.Event()
    errors: list[BaseException] = []

    def run(i):
        try:
            _fetch_range(final, pieces[i], bounds[i][0], bounds[i][1], counter, lock, stop, timeout)
        except BaseException as e:  # noqa: BLE001
            errors.append(e)
            stop.set()

    threads = [threading.Thread(target=run, args=(i,), daemon=True) for i in range(n)]
    for t in threads:
        t.start()
    try:
        while any(t.is_alive() for t in threads):
            time.sleep(0.2)
            if progress:
                progress(counter[0], total)        # gọi ở luồng chính (giao diện)
    except BaseException:
        stop.set()
        for t in threads:
            t.join(5)
        raise                                      # giữ các đoạn đã tải để lần sau tải tiếp
    real = [e for e in errors if not isinstance(e, _Cancelled)]
    if real:
        raise real[0]
    with open(part, "wb") as fo:
        for p in pieces:
            with open(p, "rb") as fi:
                shutil.copyfileobj(fi, fo, 1024 * 1024)
    if total and part.stat().st_size != total:
        part.unlink()
        for p in pieces:
            p.unlink(missing_ok=True)
        raise IOError(f"File tải về thiếu ({part.stat().st_size if part.exists() else 0}/{total} byte), hãy thử lại.")
    for p in pieces:
        p.unlink(missing_ok=True)
    if progress:
        progress(total or part.stat().st_size, total)


def download_dir(info: UpdateInfo) -> Path:
    """Thư mục cố định theo phiên bản -> bị ngắt giữa chừng thì lần sau tải tiếp phần còn lại."""
    return Path(tempfile.gettempdir()) / "smtjig_update" / re.sub(r"[^0-9A-Za-z._-]", "_", info.version)


def download(info: UpdateInfo, dest_dir: Optional[Path] = None,
             progress: Optional[Callable[[int, int], None]] = None, timeout: float = 30.0,
             segments: int = SEGMENTS) -> Path:
    """Tải bộ cài (nhiều luồng song song, tự tải tiếp khi đứt mạng) hoặc chép từ ổ mạng.
    `progress(đã_tải, tổng)` được gọi ở luồng gọi hàm; ném ngoại lệ trong đó để hủy."""
    if not info.url:
        raise ValueError("Bản phát hành không có file bộ cài.")
    dest_dir = Path(dest_dir or download_dir(info))
    dest_dir.mkdir(parents=True, exist_ok=True)
    name = re.sub(r"[^A-Za-z0-9._-]", "_", info.url.replace("\\", "/").rsplit("/", 1)[-1]) or "setup.exe"
    out = dest_dir / name
    part = out.with_suffix(out.suffix + ".part")
    if re.match(r"^https?://", info.url, re.I):
        _http_download(info.url, part, progress, timeout, segments)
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
