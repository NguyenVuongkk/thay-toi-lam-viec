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
