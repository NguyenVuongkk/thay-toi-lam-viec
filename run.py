"""Điểm khởi động SMT Jig Manager.

`SMTJigManager.exe --selftest <file_ket_qua>`: kiểm tra bản đóng gói (nạp đủ module, mở cửa sổ
chính với dữ liệu tạm rồi đóng), ghi "OK" hoặc lỗi vào file kết quả.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))


def selftest(out: str) -> int:
    import os
    import tempfile
    import traceback
    try:
        os.environ["SMTJIG_DATA"] = tempfile.mkdtemp(prefix="smtjig_selftest_")
        import importlib
        import pkgutil
        import smtjig
        for m in pkgutil.walk_packages(smtjig.__path__, "smtjig."):
            importlib.import_module(m.name)
        from PySide6.QtWidgets import QApplication
        from smtjig.db import get_db
        from smtjig.ui.main_window import MainWindow
        app = QApplication.instance() or QApplication(sys.argv[:1])
        w = MainWindow(get_db())
        w.show()
        for i in range(w.nav.count()):
            w.nav.setCurrentRow(i)
            app.processEvents()
        w.close()
        from smtjig.demo import sample_zip
        sample_zip()                       # bộ Gerber mẫu được đóng gói kèm
        from smtjig.ui.main_window import quick_guide_text
        assert "loại jig" in quick_guide_text().lower()
        from smtjig.documents.pdf import register_fonts
        Path(out).write_text(f"OK font={register_fonts()[0]}", encoding="utf-8")
        return 0
    except Exception:  # noqa: BLE001
        Path(out).write_text(traceback.format_exc(), encoding="utf-8")
        return 1


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "--selftest":
        sys.exit(selftest(sys.argv[2]))
    from smtjig.ui.main_window import main
    sys.exit(main())
