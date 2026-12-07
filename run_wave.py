"""Điểm khởi động Wave Pallet Designer (phần mềm riêng thiết kế pallet hàn sóng).

`WavePalletDesigner.exe --selftest <file_ket_qua>`: kiểm tra bản đóng gói (nạp module, mở cửa sổ,
chạy trọn luồng Gerber mẫu → thiết kế → xuất PDF/DXF/G-code), ghi "OK" hoặc lỗi vào file kết quả.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))


def selftest(out: str) -> int:
    import os
    import tempfile
    import traceback
    try:
        tmp = Path(tempfile.mkdtemp(prefix="wavejig_selftest_"))
        os.environ["WAVEJIG_DATA"] = str(tmp / "data")
        from PySide6.QtWidgets import QApplication
        from smtjig.demo import sample_zip
        from wavejig import core
        from wavejig.app import MainWindow
        app = QApplication.instance() or QApplication(sys.argv[:1])
        db = core.open_db()
        w = MainWindow(db)
        w.show()
        for i in range(w.tabs.count()):
            w.tabs.setCurrentIndex(i)
            app.processEvents()
        pr = core.Project()
        core.import_board(db, pr, [sample_zip()])
        r = core.export_all(db, pr, tmp / "out")
        assert r["pdf"].exists() and r["dxf"] and r["nc"], r
        w.dirty = False
        w.close()
        from smtjig.documents.pdf import register_fonts
        Path(out).write_text(f"OK font={register_fonts()[0]} nc={len(r['nc'])}", encoding="utf-8")
        return 0
    except Exception:  # noqa: BLE001
        Path(out).write_text(traceback.format_exc(), encoding="utf-8")
        return 1


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "--selftest":
        sys.exit(selftest(sys.argv[2]))
    from wavejig.app import main
    sys.exit(main())
