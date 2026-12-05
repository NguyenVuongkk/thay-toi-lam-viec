"""Kiểm tra bản cập nhật: so phiên bản, nguồn GitHub / latest.json (ổ mạng), tải bộ cài, giao diện."""
import json
from datetime import date
from pathlib import Path

import pytest

from smtjig import __version__, updater as U


def test_parse_and_compare_versions():
    assert U.parse_version("v0.10.2") == (0, 10, 2)
    assert U.parse_version("1.2.0-beta") == (1, 2)
    assert U.parse_version("1.2") == U.parse_version("1.2.0")
    assert U.is_newer("0.10.0", "0.9.9") and not U.is_newer("0.2.0", "0.2")
    assert not U.is_newer("0.1.9", "0.2.0")
    assert U.is_newer("99.0.0") and not U.is_newer(__version__)


def _share(tmp_path: Path, ver: str, url: str = "SMTJigManager-Setup-{v}.exe") -> Path:
    d = tmp_path / "share"
    d.mkdir()
    url = url.format(v=ver)
    (d / url).write_bytes(b"MZ" + b"x" * 5000)
    (d / "latest.json").write_text(json.dumps({"version": ver, "url": url, "notes": "Sửa lỗi DXF"}),
                                   encoding="utf-8")
    return d


def test_network_share_source_and_download(tmp_path):
    share = _share(tmp_path, "99.1.0")
    info = U.check_for_update(str(share))                 # thư mục -> tự đọc latest.json
    assert info and info.version == "99.1.0" and info.notes == "Sửa lỗi DXF"
    assert Path(info.url) == share / "SMTJigManager-Setup-99.1.0.exe"   # đường dẫn tương đối -> tuyệt đối
    seen = []
    out = U.download(info, tmp_path / "dl", progress=lambda g, t: seen.append((g, t)))
    assert out.read_bytes()[:2] == b"MZ" and seen[-1][0] == seen[-1][1] == 5002
    assert U.check_for_update(str(share / "latest.json"), current="99.1.0") is None


def test_github_source(monkeypatch):
    payload = {"tag_name": "v99.0.0", "body": "Bản mới", "html_url": "https://github.com/x/y/releases/v99",
               "assets": [{"name": "latest.json", "browser_download_url": "https://e/latest.json"},
                          {"name": "SMTJigManager-Setup-99.0.0.exe", "browser_download_url": "https://e/s.exe"}]}
    calls = []

    def fake_read(src, timeout):
        calls.append(src)
        return json.dumps(payload).encode()

    monkeypatch.setattr(U, "_read", fake_read)
    info = U.check_for_update("github:x/y")
    assert calls == ["https://api.github.com/repos/x/y/releases/latest"]
    assert info.version == "99.0.0" and info.url == "https://e/s.exe" and info.page.endswith("v99")
    # bản build tự động: tag build-YYYYMMDD-N -> phiên bản lấy từ tên bộ cài, không từ tag
    payload.update(tag_name="build-20261205-42", assets=[
        {"name": "SMTJigManager-windows.zip", "browser_download_url": "https://e/w.zip"},
        {"name": "SMTJigManager-Setup-0.2.0.exe", "browser_download_url": "https://e/s020.exe"}])
    info = U.fetch_latest("github:x/y")
    assert info.version == "0.2.0" and info.url == "https://e/s020.exe"
    assert U.check_for_update("github:x/y", current="0.2.0") is None
    payload.update(assets=[])                                        # bản cũ chưa có bộ cài
    assert U.fetch_latest("github:x/y").version == "0" and U.check_for_update("github:x/y") is None


@pytest.fixture(autouse=True)
def _local_cfg(tmp_path, monkeypatch):
    monkeypatch.setenv("SMTJIG_LOCALCONFIG", str(tmp_path / "may_nay.json"))


def test_settings_daily_and_skip(db):
    today = date(2026, 12, 5)
    assert db.get_setting("update_source").startswith("github:")
    assert U.due_for_auto_check(db, today)
    U.mark_checked(db, today)
    assert not U.due_for_auto_check(db, today) and U.due_for_auto_check(db, date(2026, 12, 6))
    info = U.UpdateInfo("9.9.9")
    assert U.should_notify(db, info) and not U.should_notify(db, None)
    U.skip_version("9.9.9")
    assert not U.should_notify(db, info) and U.should_notify(db, U.UpdateInfo("9.9.10"))
    db.set_setting("update_auto", "0")
    assert not U.due_for_auto_check(db, date(2027, 1, 1))


def test_download_errors(tmp_path):
    with pytest.raises(ValueError):
        U.download(U.UpdateInfo("1.0", url=""), tmp_path)
    (tmp_path / "empty.exe").write_bytes(b"")
    with pytest.raises(IOError):
        U.download(U.UpdateInfo("1.0", url=str(tmp_path / "empty.exe")), tmp_path / "o")


def test_ui_update_dialog(db, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from smtjig.ui import update_dialog as UD

    share = _share(tmp_path, "99.2.0")
    offered = []
    monkeypatch.setattr(UD, "offer_update", lambda p, d, info, from_menu=False: offered.append(info.version))
    dlg = UD.UpdateDialog(db)
    dlg.source.setText(str(share))
    dlg.auto.setChecked(False)
    assert dlg.check_now().version == "99.2.0" and offered == ["99.2.0"]
    dlg.save()
    assert db.get_setting("update_auto") == "0" and db.get_setting("update_source") == str(share)
    dlg.source.setText(str(tmp_path / "khong_co"))
    assert dlg.check_now() is None and "Không kiểm tra được" in dlg.status.text()


# ------------------------------------------------------------------ tải nhiều luồng + tải tiếp
class _Srv:
    """Máy chủ HTTP cục bộ: hỗ trợ Range; `flaky` = ngắt kết nối sau ~300 KB mỗi lần (mạng chập chờn)."""

    def __init__(self, data: bytes, ranges=True, flaky=False):
        import http.server
        import threading
        srv = self
        self.data, self.ranges, self.flaky, self.requests = data, ranges, flaky, []

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):  # noqa: N802
                if self.path == "/redirect":
                    self.send_response(302)
                    self.send_header("Location", "/file.exe")
                    self.end_headers()
                    return
                rng = self.headers.get("Range")
                srv.requests.append(rng)
                d, start, end = srv.data, 0, len(srv.data) - 1
                if rng and srv.ranges:
                    a, b = rng.split("=")[1].split("-")
                    start, end = int(a), int(b) if b else len(d) - 1
                    self.send_response(206)
                    self.send_header("Content-Range", f"bytes {start}-{end}/{len(d)}")
                else:
                    self.send_response(200)
                body = d[start:end + 1]
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if srv.flaky and len(body) > 300_000:
                    self.wfile.write(body[:300_000])
                    self.wfile.flush()
                    self.connection.shutdown(2)       # đứt giữa chừng
                    return
                self.wfile.write(body)

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.httpd.server_port}"

    def close(self):
        self.httpd.shutdown()


@pytest.fixture
def blob():
    import os as _os
    return _os.urandom(9 * 1024 * 1024 + 12345)


def test_parallel_download(tmp_path, blob, monkeypatch):
    monkeypatch.setattr(U, "MIN_SEGMENT", 1024 * 1024)
    s = _Srv(blob)
    try:
        seen = []
        out = U.download(U.UpdateInfo("9.0", url=s.url + "/redirect"), tmp_path,
                         progress=lambda g, t: seen.append((g, t)))
        assert out.read_bytes() == blob and seen[-1] == (len(blob), len(blob))
        assert len([r for r in s.requests if r and r != "bytes=0-0"]) == U.SEGMENTS   # 6 đoạn song song
        assert not list(tmp_path.glob("*.part*"))
    finally:
        s.close()


def test_download_resumes_on_flaky_network(tmp_path, blob, monkeypatch):
    monkeypatch.setattr(U, "MIN_SEGMENT", 1024 * 1024)
    monkeypatch.setattr("time.sleep", lambda *_: None)
    s = _Srv(blob, flaky=True)
    try:
        out = U.download(U.UpdateInfo("9.1", url=s.url + "/file.exe"), tmp_path)
        assert out.read_bytes() == blob
        assert len(s.requests) > U.SEGMENTS + 1           # có tải tiếp sau khi đứt
    finally:
        s.close()


def test_download_cancel_then_continue(tmp_path, blob, monkeypatch):
    monkeypatch.setattr(U, "MIN_SEGMENT", 1024 * 1024)
    s = _Srv(blob)
    try:
        info = U.UpdateInfo("9.2", url=s.url + "/file.exe")

        def cancel(g, t):
            if g > 1024 * 1024:
                raise InterruptedError
        with pytest.raises(InterruptedError):
            U.download(info, tmp_path, progress=cancel)
        assert list(tmp_path.glob("*.part.*"))               # giữ phần đã tải
        first = []
        out = U.download(info, tmp_path, progress=lambda g, t: first.append(g))
        assert out.read_bytes() == blob and first[0] > 0       # bắt đầu từ phần đã có
    finally:
        s.close()


def test_download_without_range_support(tmp_path, blob):
    s = _Srv(blob, ranges=False)
    try:
        out = U.download(U.UpdateInfo("9.3", url=s.url + "/file.exe"), tmp_path)
        assert out.read_bytes() == blob
    finally:
        s.close()


def test_thu_gon_removes_unused_libs(tmp_path):
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "thu_gon", Path(__file__).resolve().parents[1] / "installer" / "thu_gon.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    base = tmp_path / "SMTJigManager" / "_internal"
    keep = ["PySide6/Qt6Core.dll", "PySide6/Qt6Widgets.dll", "PySide6/plugins/platforms/qwindows.dll",
            "PIL/_imaging.pyd", "libssl-3.dll"]
    drop = ["PySide6/opengl32sw.dll", "PySide6/Qt6Quick.dll", "PySide6/Qt6QmlModels.dll",
            "PySide6/Qt6Pdf.dll", "PySide6/translations/qt_de.qm", "PIL/_avif.cp312-win_amd64.pyd"]
    for f in keep + drop:
        (base / f).parent.mkdir(parents=True, exist_ok=True)
        (base / f).write_bytes(b"x" * 1000)
    assert m.main(["x", str(tmp_path / "SMTJigManager")]) == 0
    assert all((base / f).exists() for f in keep)
    assert not any((base / f).exists() for f in drop) and not (base / "PySide6/translations").exists()
