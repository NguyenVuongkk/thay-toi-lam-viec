import inspect
import os
import sys
from pathlib import Path
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# Máy chủ build/CI không có màn hình: Qt chạy nền (offscreen).
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

UI_FIX_HINT = ("thiếu thư viện đồ họa cho Qt trên Linux -> chạy: bash scripts/cai_thu_vien_linux.sh "
               "(cài libegl1, libgl1, libxkbcommon0, libfontconfig1...)")


def _qt_error() -> str:
    """'' nếu nạp được PySide6.QtWidgets, ngược lại nội dung lỗi."""
    try:
        import PySide6.QtWidgets  # noqa: F401
        return ""
    except ImportError as e:
        return str(e)


QT_ERROR = _qt_error()

if QT_ERROR:
    if os.environ.get("SMTJIG_REQUIRE_UI") == "1":
        raise pytest.UsageError(f"Không chạy được test giao diện: {QT_ERROR}\n{UI_FIX_HINT}")
    # 2 file này nạp PySide6 ngay đầu file -> bỏ khỏi bước thu thập (không làm vỡ cả bộ test)
    collect_ignore_glob = ["test_ui_*.py"]


def _uses_qt(item) -> bool:
    if Path(str(item.fspath)).name.startswith("test_ui_"):
        return True
    try:
        src = inspect.getsource(item.function)
    except (OSError, TypeError, AttributeError):
        return False
    return "PySide6" in src or "smtjig.ui" in src


def pytest_report_header(config):
    if QT_ERROR:
        return [f"!! BỎ QUA test giao diện: {QT_ERROR}", f"!! {UI_FIX_HINT}"]
    return [f"Qt: {os.environ.get('QT_QPA_PLATFORM')}"]


def pytest_collection_modifyitems(config, items):
    if not QT_ERROR:
        return
    mark = pytest.mark.skip(reason=f"{QT_ERROR} — {UI_FIX_HINT}")
    for it in items:
        if _uses_qt(it):
            it.add_marker(mark)


@pytest.fixture
def db(tmp_path):
    from smtjig.db import Database
    d = Database(tmp_path / "test.db")
    yield d
    d.close()
